"""What every check shares: a source file with its parse tree, and the hits a check yields."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, Literal, TypeAlias

from ast_grep_py import SgNode, SgRoot

if TYPE_CHECKING:
    from ._project import Project

Guide: TypeAlias = Literal[
    "typescript",
    "react-typescript",
    "javascript",
    "python",
    "rust",
    "kotlin",
    "swift-swiftui",
    "dart-flutter",
    "godot",
    "c",
    "cpp",
]

GUIDES: Final[tuple[Guide, ...]] = (
    "typescript",
    "react-typescript",
    "javascript",
    "python",
    "rust",
    "kotlin",
    "swift-swiftui",
    "dart-flutter",
    "godot",
    "c",
    "cpp",
)

# JavaScript is read with the TSX grammar, so both share one set of node names.
GRAMMARS: Final[dict[str, str]] = {
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "tsx",
    ".mjs": "tsx",
    ".cjs": "tsx",
    ".jsx": "tsx",
    ".rs": "rust",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".dart": "dart",
    ".c": "c",
    ".h": "c",
    ".inl": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
}

NodeKey: TypeAlias = tuple[int, int, str]


@dataclass(frozen=True)
class Hit:
    """One place a check points at. A review hit names a place to read; it never fails the run."""

    rule: str
    line: int
    message: str
    is_review: bool = False


@dataclass(frozen=True)
class Finding:
    """A hit with its file, as reported."""

    path: str
    line: int
    rule: str
    message: str
    is_review: bool = False

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


def node_key(node: SgNode) -> NodeKey:
    """A value that identifies a node inside its own file."""
    return (node.range().start.index, node.range().end.index, node.kind())


def line_of(node: SgNode) -> int:
    """The 1-based line a node starts on."""
    return node.range().start.line + 1


def child_of_kind(node: SgNode, *kinds: str) -> SgNode | None:
    """The first direct child of one of these kinds."""
    for child in node.children():
        if child.kind() in kinds:
            return child
    return None


def children_of_kind(node: SgNode, *kinds: str) -> list[SgNode]:
    """Every direct child of one of these kinds."""
    return [child for child in node.children() if child.kind() in kinds]


def callee_name(call: SgNode) -> str | None:
    """The function a Kotlin or Swift call names: launch for both `launch { }` and `scope.launch { }`."""
    target: SgNode | None = child_of_kind(call, "simple_identifier", "navigation_expression")
    if target is not None and target.kind() == "navigation_expression":
        suffixes: list[SgNode] = children_of_kind(target, "navigation_suffix")
        target = child_of_kind(suffixes[-1], "simple_identifier") if suffixes else None
    return None if target is None else target.text()


def has_token(node: SgNode, token: str) -> bool:
    """Whether a keyword or symbol is a direct child of the node."""
    return any(not child.is_named() and child.text() == token for child in node.children())


def nearest(node: SgNode, *kinds: str) -> SgNode | None:
    """The closest ancestor of one of these kinds."""
    for ancestor in node.ancestors():
        if ancestor.kind() in kinds:
            return ancestor
    return None


def walk(node: SgNode) -> Iterator[SgNode]:
    """The node and everything under it, in source order."""
    pending: list[SgNode] = [node]
    while pending:
        current: SgNode = pending.pop()
        yield current
        pending.extend(reversed(current.children()))


class _TreeCache:
    """Parse trees of the files read last. A tree takes about a hundred times its text, so only so much text is kept parsed."""

    def __init__(self, limit: int) -> None:
        self._limit: int = limit
        self._held: int = 0
        self._trees: dict[tuple[str, str], Mapping[str, list[SgNode]]] = {}

    def index(self, source: Source) -> Mapping[str, list[SgNode]]:
        """Every node of a file grouped by kind, in source order."""
        key: tuple[str, str] = (source.path, source.text)
        found: Mapping[str, list[SgNode]] | None = self._trees.pop(key, None)
        if found is None:
            grouped: dict[str, list[SgNode]] = {}
            for node in walk(SgRoot(source.text, GRAMMARS[source.suffix]).root()):
                grouped.setdefault(node.kind(), []).append(node)
            found = grouped
            self._held += len(source.text)
        self._trees[key] = found
        while self._held > self._limit and len(self._trees) > 1:
            oldest: tuple[str, str] = next(iter(self._trees))
            del self._trees[oldest]
            self._held -= len(oldest[1])
        return found


_TREES: Final[_TreeCache] = _TreeCache(limit=2_000_000)


@dataclass(frozen=True)
class Source:
    """One file: its text, its lines and, on first use, its parse tree indexed by node kind."""

    path: str
    text: str

    @property
    def suffix(self) -> str:
        return PurePosixPath(self.path).suffix

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name

    @property
    def lines(self) -> list[str]:
        return self.text.split("\n")

    @property
    def is_test(self) -> bool:
        return is_test_path(self.path)

    def nodes(self, *kinds: str) -> list[SgNode]:
        """Every node of these kinds."""
        index: Mapping[str, list[SgNode]] = _TREES.index(self)
        return [node for kind in kinds for node in index.get(kind, [])]


def has_comment_beside(source: Source, line: int, skipped: str = r"@") -> bool:
    """Whether a comment explains a line: on it, or directly above it past lines that start with `skipped`."""
    lines: list[str] = source.lines
    if re.search(r"//|/\*", lines[line - 1]):
        return True
    above: int = line - 2
    while above >= 0 and re.match(rf"\s*(?:{skipped})", lines[above]) and not re.search(r"//|/\*", lines[above]):
        above -= 1
    return above >= 0 and re.search(r"^\s*(?://|/\*|\*)|\*/\s*$|\s//", lines[above]) is not None


def _opens_line(node: SgNode, lines: list[str]) -> bool:
    """Whether only spaces stand in front of a node, on a line without tabs."""
    line: str = lines[line_of(node) - 1]
    return "\t" not in line and not line[: node.range().start.column].strip()


def first_member_indent(source: Source, declarations: list[SgNode], bodies: tuple[str, ...]) -> tuple[int, int] | None:
    """The line and indentation of the first member that is not indented by four, in a type that starts at the margin."""
    lines: list[str] = source.lines
    for declaration in declarations:
        body: SgNode | None = child_of_kind(declaration, *bodies)
        if body is None or declaration.range().start.column != 0:
            continue
        members: Iterator[SgNode] = (
            child for child in body.children() if child.is_named() and "comment" not in child.kind() and _opens_line(child, lines)
        )
        member: SgNode | None = next(members, None)
        if member is None or line_of(member) == line_of(declaration):
            continue
        indent: int = member.range().start.column
        if indent != 4:
            return line_of(member), indent
    return None


_TEST_PATH: Final[re.Pattern[str]] = re.compile(
    r"(^|/)(tests?|__tests__|androidTest|testFixtures|spec|e2e|benches|integration_test|[A-Za-z]*Tests)/"
    r"|(^|/)(test_[^/]*|[^/]*(_test|_tests|\.test|\.spec|Tests?)|conftest)\.\w+$"
)


def is_test_path(path: str) -> bool:
    """Whether a path is test code by its folder or file name."""
    return _TEST_PATH.search(path) is not None


Check: TypeAlias = Callable[["Source", "Project"], Iterator[Hit]]
ProjectCheck: TypeAlias = Callable[["Project"], Iterator[Finding]]
