"""Godot: rules G001 to G025 for GDScript 4.7, its scenes and project.godot.

No grammar for GDScript exists here, so a scanner blanks comments and the inside of strings and keeps every other character
where it was. The checks then read the code with patterns that a string or a comment can no longer fool.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal, TypeAlias

from ._model import Check, Finding, Hit, ProjectCheck, Source
from ._names import UPPER, words_of
from ._project import Project

_Keyword: TypeAlias = Literal["signal", "enum", "const", "var", "func", "class_name", "extends", "class"]

_SNAKE: Final[re.Pattern[str]] = re.compile(r"^_*[a-z0-9]+(?:_[a-z0-9]+)*_*$")
_PASCAL: Final[re.Pattern[str]] = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
_ANNOTATIONS: Final[str] = r"(?P<annotations>(?:@\w+[ \t]*(?:\((?:[^()]|\([^()]*\))*\))?\s*)*)"
_DECLARATION: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<indent>[ \t]*){_ANNOTATIONS}(?P<static>static[ \t]+)?"
    r"(?P<keyword>signal|enum|const|var|func|class_name|extends|class)\b[ \t]*(?P<name>\w*)",
    re.MULTILINE,
)
_LOOP: Final[re.Pattern[str]] = re.compile(r"^[ \t]*for[ \t]+(\w+)\s*(:(?!=)|in\b|:=)", re.MULTILINE)
_FUNCTION: Final[re.Pattern[str]] = re.compile(r"\bfunc\b[ \t]*(\w*)[ \t]*\(")
_TYPED_PARAMETER: Final[re.Pattern[str]] = re.compile(r"^(?:\.\.\.\s*)?\w+\s*:\s*[A-Za-z_]")
_BASE: Final[re.Pattern[str]] = re.compile(r"^(?:class_name\s+\w+\s+)?extends[ \t]+(\w*)", re.MULTILINE)
_TYPE_PATH: Final[re.Pattern[str]] = re.compile(r"^\w+(?:\.\w+)*$")
_UNTYPED_ALIAS: Final[str] = r"^\s*:?=\s*"
_BLOCK: Final[re.Pattern[str]] = re.compile(r"^(if|elif|else|while|for)\b")
_COLLECTION_WORDS: Final[frozenset[str]] = frozenset({"return", "in", "and", "or", "not", "await", "if", "else"})

# The callbacks the engine calls on nodes, resources and main loops, with how many arguments it passes.
# Names a script could as well choose for itself are left out.
_CALLBACKS: Final[Mapping[str, int]] = {
    **dict.fromkeys("_enter_tree _ready _exit_tree _draw _get_property_list _to_string _initialize _finalize".split(), 0),
    **dict.fromkeys("_mouse_enter _mouse_exit _get_minimum_size _get_configuration_warnings _setup_local_to_scene".split(), 0),
    **dict.fromkeys(
        "_process _physics_process _input _shortcut_input _unhandled_input _unhandled_key_input _notification".split(), 1
    ),
    **dict.fromkeys("_gui_input _get _validate_property _property_can_revert _property_get_revert _integrate_forces".split(), 1),
    **dict.fromkeys("_iter_init _iter_next _iter_get _get_drag_data _has_point _get_tooltip _make_custom_tooltip".split(), 1),
    **dict.fromkeys("_set _can_drop_data _drop_data".split(), 2),
}
_RANK_NAMES: Final[tuple[str, ...]] = (
    *("class_name", "extends", "signals", "enums", "constants", "static variables", "exported variables", "variables"),
    *("@onready variables", "_static_init", "static methods", "engine callbacks", "other methods", "inner classes"),
)
_RANKS: Final[dict[_Keyword, int]] = {"class_name": 0, "extends": 1, "signal": 2, "enum": 3, "const": 4, "class": 13}
_PRIVATE_FIRST_RANKS: Final[frozenset[int]] = frozenset({2, 3, 4, 5, 6, 7, 8, 10})
_PLURAL_LOOKALIKES: Final[re.Pattern[str]] = re.compile(r"(?:ss|us|is|as|os|ics|series|species|news|lens)$", re.IGNORECASE)
_GROUP_CALL: Final[re.Pattern[str]] = re.compile(
    r"\b(?:add_to_group|remove_from_group|is_in_group|get_nodes_in_group|get_node_count_in_group"
    r"|has_group|call_group|notify_group|set_group)\(\s*&?[\"']|\b(?:call_group_flags|notify_group_flags|set_group_flags)\([^,()]*,\s*&?[\"']"
)
_CHANGING_CALL: Final[re.Pattern[str]] = re.compile(
    r"\.(erase|append|append_array|push_back|push_front|pop_back|pop_front|pop_at|insert|remove_at|resize|connect"
    r"|change_scene_to_file|change_scene_to_packed)\("
)
_SILOS: Final[tuple[str, ...]] = ("scenes", "scripts", "resources", "textures", "audio")
_HEADER: Final[re.Pattern[str]] = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|[^\s\]]+)')


@dataclass(frozen=True)
class _Literal:
    """A string in the source: where its opening quote is, where it ends, its quote and what it holds."""

    start: int
    end: int
    quote: str
    text: str


@dataclass(frozen=True)
class _Statement:
    """One logical line, joined across brackets and backslashes."""

    start: int
    end: int
    indent: int
    text: str


@dataclass(frozen=True)
class _Declaration:
    """A named declaration at any depth. `rest` is the code after its name, up to the end of its line."""

    keyword: str
    name: str
    annotations: str
    is_static: bool
    indent: int
    offset: int
    rest: str


@dataclass(frozen=True)
class _Function:
    """A function or lambda: its parameters, whether it says what it returns, and the code of its body."""

    name: str
    offset: int
    parameters: tuple[str, ...]
    has_result: bool
    body: str
    body_start: int


@dataclass(frozen=True)
class _Script:
    """One script with its comments and string contents blanked out of `code`."""

    text: str
    code: str
    comments: Mapping[int, str]
    literals: tuple[_Literal, ...]
    statements: tuple[_Statement, ...]
    declarations: tuple[_Declaration, ...]
    functions: tuple[_Function, ...]
    line_starts: tuple[int, ...]

    def line_at(self, offset: int) -> int:
        """The 1-based line of a character."""
        return bisect_right(self.line_starts, offset)

    def literal_at(self, offset: int) -> str | None:
        """The string that opens at a character, or None."""
        return next((literal.text for literal in self.literals if literal.start == offset), None)


def _line_starts(text: str) -> tuple[int, ...]:
    return (0, *(match.end() for match in re.finditer(r"\n", text)))


def _blank(text: str) -> str:
    """Spaces in place of everything but line breaks."""
    return re.sub(r"[^\n]", " ", text)


def _blanked(text: str, line_starts: tuple[int, ...]) -> tuple[str, dict[int, str], tuple[_Literal, ...]]:
    """The code without comments and string contents, the comments by line, and the strings."""
    pieces: list[str] = []
    comments: dict[int, str] = {}
    literals: list[_Literal] = []
    position: int = 0
    for match in re.finditer(
        r"#[^\n]*|\"\"\"(?:\\.|[^\\])*?\"\"\"|'''(?:\\.|[^\\])*?'''|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", text, re.DOTALL
    ):
        pieces.append(text[position : match.start()])
        position = match.end()
        token: str = match[0]
        if token.startswith("#"):
            comments[bisect_right(line_starts, match.start())] = token
            pieces.append(_blank(token))
            continue
        width: int = 3 if len(token) >= 6 and token[:3] in ('"""', "'''") else 1
        literals.append(_Literal(match.start(), match.end(), token[:width], token[width:-width]))
        pieces.append(token[:width] + _blank(token[width:-width]) + token[-width:])
    pieces.append(text[position:])
    return "".join(pieces), comments, tuple(literals)


def _statements(code: str) -> tuple[_Statement, ...]:
    found: list[_Statement] = []
    depth: int = 0
    start: int | None = None
    position: int = 0
    for line in code.split("\n"):
        if start is None and line.strip():
            start = position
        depth += sum(line.count(opener) for opener in "([{") - sum(line.count(closer) for closer in ")]}")
        end: int = position + len(line)
        if start is not None and depth <= 0 and not line.rstrip().endswith("\\"):
            text: str = code[start:end]
            indent: int = len(text) - len(text.lstrip(" \t"))
            found.append(_Statement(start + indent, end, indent, text.strip()))
            start, depth = None, 0
        position = end + 1
    return tuple(found)


def _matching(code: str, opening: int) -> int:
    """The position of the bracket that closes the one at `opening`, or the end of the code."""
    depth: int = 0
    for position in range(opening, len(code)):
        if code[position] in "([{":
            depth += 1
        elif code[position] in ")]}":
            depth -= 1
            if depth == 0:
                return position
    return len(code)


def _split(text: str) -> tuple[str, ...]:
    """The parts of a list between commas that are not inside brackets."""
    parts: list[str] = []
    depth: int = 0
    start: int = 0
    for position, character in enumerate(text):
        depth += (character in "([{") - (character in ")]}")
        if character == "," and depth == 0:
            parts.append(text[start:position])
            start = position + 1
    parts.append(text[start:])
    return tuple(part.strip() for part in parts if part.strip())


def _header_colon(text: str, start: int = 0) -> int:
    """The first colon outside brackets, or -1."""
    depth: int = 0
    for position in range(start, len(text)):
        depth += (text[position] in "([{") - (text[position] in ")]}")
        if text[position] == ":" and depth == 0:
            return position
    return -1


def _functions(code: str, statements: tuple[_Statement, ...]) -> tuple[_Function, ...]:
    found: list[_Function] = []
    starts: list[int] = [statement.start for statement in statements]
    for match in _FUNCTION.finditer(code):
        closing: int = _matching(code, match.end() - 1)
        result: re.Match[str] | None = re.compile(r"\s*->").match(code, closing + 1)
        index: int = bisect_right(starts, match.start()) - 1
        body_start: int = statements[index].end if index >= 0 else closing
        last: int = index + 1
        while index >= 0 and last < len(statements) and statements[last].indent > statements[index].indent:
            last += 1
        body: str = code[body_start : statements[last - 1].end] if index >= 0 else ""
        parameters: tuple[str, ...] = _split(code[match.end() : closing])
        found.append(_Function(match[1], match.start(), parameters, result is not None, body, body_start))
    return tuple(found)


@lru_cache(maxsize=2)
def _scan(text: str) -> _Script:
    line_starts: tuple[int, ...] = _line_starts(text)
    code, comments, literals = _blanked(text, line_starts)
    statements: tuple[_Statement, ...] = _statements(code)
    declarations: tuple[_Declaration, ...] = tuple(
        _Declaration(
            keyword=match["keyword"],
            name=match["name"],
            annotations=match["annotations"],
            is_static=match["static"] is not None,
            indent=len(match["indent"]),
            offset=match.start("keyword"),
            rest=code[match.end() :].partition("\n")[0],
        )
        for match in _DECLARATION.finditer(code)
    )
    return _Script(text, code, comments, literals, statements, declarations, _functions(code, statements), line_starts)


@lru_cache(maxsize=256)
def _godot_root(root: Path, folder: str) -> str | None:
    """The closest folder at or above this one that holds project.godot, as a path under the checked root."""
    current: str = folder
    while True:
        if (root / current / "project.godot").is_file():
            return current
        if not current:
            return None
        current = current.rpartition("/")[0]


def _is_type_alias(declaration: _Declaration, script: _Script) -> bool:
    """Whether a constant names a type. Godot only accepts it as a type while it has no annotation."""
    value: str = re.sub(_UNTYPED_ALIAS, "", declaration.rest).strip()
    if value.startswith("preload("):
        opening: int = script.code.index("preload(", declaration.offset) + len("preload(")
        return (script.literal_at(opening) or "").endswith(".gd")
    return _TYPE_PATH.match(value) is not None and _is_pascal_type(value.rsplit(".", 1)[-1])


def _is_pascal_type(name: str) -> bool:
    return _PASCAL.match(name) is not None and UPPER.match(name) is None


def _is_pattern_binding(declaration: _Declaration, script: _Script) -> bool:
    """Whether `var x` is a match pattern, which has no place for a type."""
    if declaration.keyword != "var" or declaration.indent == 0:
        return False
    around: list[str] = [
        item.text for item in script.statements if item.start < declaration.offset and item.indent < declaration.indent
    ]
    return bool(around) and re.match(r"match\b", around[-1]) is not None


def check_types(source: Source, _project: Project) -> Iterator[Hit]:
    """G001: a written type on every variable, constant, parameter, loop variable and result."""
    script: _Script = _scan(source.text)
    for declaration in script.declarations:
        if declaration.keyword == "signal" and declaration.rest.lstrip().startswith("("):
            opening: int = script.code.index("(", declaration.offset)
            yield from _untyped_parameters(
                script, _split(script.code[opening + 1 : _matching(script.code, opening)]), declaration.offset
            )
        if declaration.keyword not in ("var", "const") or re.match(r"^\s*:\s*[A-Za-z_]", declaration.rest):
            continue
        if _is_pattern_binding(declaration, script) or (declaration.keyword == "const" and _is_type_alias(declaration, script)):
            continue
        yield Hit("G001", script.line_at(declaration.offset), f"write the type: {declaration.keyword} {declaration.name}: T")
    for loop in _LOOP.finditer(script.code):
        if loop[2] != ":":
            yield Hit("G001", script.line_at(loop.start(1)), f"write the type: for {loop[1]}: T in ...")
    for function in script.functions:
        yield from _untyped_parameters(script, function.parameters, function.offset)
        if not function.has_result:
            name: str = function.name or "this lambda"
            yield Hit("G001", script.line_at(function.offset), f"write the result of {name}, -> void when there is none")


def _untyped_parameters(script: _Script, parameters: tuple[str, ...], offset: int) -> Iterator[Hit]:
    untyped: list[str] = [
        re.split(r"\W", parameter.lstrip(". "))[0] for parameter in parameters if not _TYPED_PARAMETER.match(parameter)
    ]
    if untyped:
        yield Hit("G001", script.line_at(offset), f"write the type of {', '.join(untyped)}")


def check_suppressions(source: Source, _project: Project) -> Iterator[Hit]:
    """G002: a silenced warning says why."""
    script: _Script = _scan(source.text)
    for match in re.finditer(r"@warning_ignore(?:_start)?\b", script.code):
        line: int = script.line_at(match.start())
        is_above: bool = line - 1 in script.comments and not script.code.split("\n")[line - 2].strip()
        if line not in script.comments and not is_above:
            yield Hit("G002", line, "say in a comment why this warning is silenced")


def check_names(source: Source, project: Project) -> Iterator[Hit]:
    """G003: names by kind, and a class named after its file."""
    script: _Script = _scan(source.text)
    folder, _, name = source.path.rpartition("/")
    stem: str = name.removesuffix(".gd")
    root: str | None = _godot_root(project.root, folder)
    if not all(_SNAKE.match(part) for part in stem.split(".")):
        yield Hit("G003", 1, f"name the file in snake_case, not {name}")
    if root is not None and folder != root and not _SNAKE.match(folder.rsplit("/", 1)[-1]):
        inside: list[str] = [
            item.path for item in project.sources if item.suffix == ".gd" and item.path.rpartition("/")[0] == folder
        ]
        if source.path == min(inside):
            yield Hit("G003", 1, f"name the folder in snake_case, not {folder.rsplit('/', 1)[-1]}")
    for declaration in script.declarations:
        problem: str | None = _name_problem(declaration, script)
        if problem is not None:
            yield Hit("G003", script.line_at(declaration.offset), problem)
        if declaration.keyword == "enum":
            yield from _enum_members(script, declaration)
        if declaration.keyword == "class_name" and root is not None:
            yield from _file_mismatch(script, declaration, stem)
    for function in script.functions:
        if re.search(r"[A-Z]", function.name):
            yield Hit("G003", script.line_at(function.offset), f"name {function.name} in snake_case")


def _file_mismatch(script: _Script, declaration: _Declaration, stem: str) -> Iterator[Hit]:
    """A class whose file has another name. Only a script in a Godot project has a res:// path to agree with."""
    file: str = stem.replace("_", "").lower()
    name: str = declaration.name.lower()
    line: int = script.line_at(declaration.offset)
    if name in file or file in name:
        if name != file:
            yield Hit("G003", line, f"confirm {stem}.gd is the obvious place to look for {declaration.name}", is_review=True)
        return
    yield Hit("G003", line, f"name the file after {declaration.name}: {'_'.join(words_of(declaration.name))}.gd")


def _name_problem(declaration: _Declaration, script: _Script) -> str | None:
    name: str = declaration.name
    if declaration.keyword in ("class_name", "class") and not _PASCAL.match(name):
        return f"name {name} in PascalCase"
    if declaration.keyword in ("var", "signal") and re.search(r"[A-Z]", name):
        return f"name {name} in snake_case"
    if declaration.keyword == "const" and not UPPER.match(name) and not _is_type_alias(declaration, script):
        return f"name {name} in CONSTANT_CASE"
    if declaration.keyword == "enum" and name:
        if not _is_pascal_type(name) and len(name) > 1:
            return f"name {name} in PascalCase"
        if name.endswith("s") and not _PLURAL_LOOKALIKES.search(name):
            return f"name the enum for one value, not {name}"
    return None


def _enum_members(script: _Script, declaration: _Declaration) -> Iterator[Hit]:
    opening: int = script.code.find("{", declaration.offset)
    if opening < 0:
        return
    body: str = script.code[opening + 1 : _matching(script.code, opening)]
    for match in re.finditer(r"(?:^|,)\s*(\w+)", body):
        if not UPPER.match(match[1]):
            yield Hit("G003", script.line_at(opening + 1 + match.start(1)), f"name {match[1]} in CONSTANT_CASE")


def _is_callback(declaration: _Declaration, script: _Script) -> bool:
    """Whether the engine calls a method: it has the name and the parameters of a callback, or it is the constructor."""
    if declaration.name == "_init":
        return True
    opening: int = script.code.find("(", declaration.offset)
    return _CALLBACKS.get(declaration.name) == len(_split(script.code[opening + 1 : _matching(script.code, opening)]))


def _rank(declaration: _Declaration, script: _Script) -> int:
    """The place of a top-level declaration in the guide's order, as an index into _RANK_NAMES."""
    annotations: str = re.sub(r"@export_(?:group|subgroup|category)\b", "", declaration.annotations)
    if declaration.keyword == "var":
        return 5 if declaration.is_static else 8 if "@onready" in annotations else 6 if "@export" in annotations else 7
    if declaration.keyword == "func":
        if declaration.name == "_static_init":
            return 9
        return 10 if declaration.is_static else 11 if _is_callback(declaration, script) else 12
    return next(rank for keyword, rank in _RANKS.items() if keyword == declaration.keyword)


def check_order(source: Source, project: Project) -> Iterator[Hit]:
    """G004: the first declaration that stands out of the role-first order."""
    script: _Script = _scan(source.text)
    top: list[_Declaration] = [declaration for declaration in script.declarations if declaration.indent == 0]
    header: re.Match[str] | None = re.search(r"^@(tool|icon|static_unload)\b", script.code, re.MULTILINE)
    if header is not None and top and top[0].offset < header.start():
        yield Hit("G004", script.line_at(header.start()), f"move @{header[1]} to the top of the script")
        return
    highest: int = 0
    for declaration in top:
        rank: int = _rank(declaration, script)
        if rank < highest:
            line: int = script.line_at(declaration.offset)
            message: str = f"the order is {_RANK_NAMES[rank]}, then {_RANK_NAMES[highest]}"
            yield Hit("G004", line, f"move {declaration.name or 'this enum'} up: {message}")
            return
        highest = rank
    yield from _private_before_public(script, top, project)


def _private_before_public(script: _Script, top: list[_Declaration], project: Project) -> Iterator[Hit]:
    """The first public declaration after a private one of the same kind."""
    private: dict[int, str] = {}
    extended: re.Match[str] | None = _BASE.search(script.code)
    base: str = extended[1] if extended is not None else "RefCounted"
    # A script may override methods of its own project's classes, and overrides come first whatever their name.
    may_override: bool = not base or base in _class_names(project)
    for declaration in top:
        rank: int = _rank(declaration, script)
        if rank not in _PRIVATE_FIRST_RANKS and (rank != 12 or may_override):
            continue
        if not declaration.name.startswith("_"):
            if rank in private and declaration.name:
                message: str = (
                    f"move {declaration.name} above {private[rank]}: public {_RANK_NAMES[rank].removeprefix('other ')} come first"
                )
                yield Hit("G004", script.line_at(declaration.offset), message)
                return
        # The engine never needs a script to call its virtual methods, so a private method the script calls is a helper.
        elif rank != 12 or len(re.findall(rf"\b{declaration.name}\b", script.code)) > 1:
            private.setdefault(rank, declaration.name)


def _class_names(project: Project) -> frozenset[str]:
    """Every class_name in the project, collected once per run."""
    if "godot_classes" not in project.facts:
        found: set[str] = {
            name
            for source in project.sources
            if source.suffix == ".gd"
            for name in re.findall(r"^(?:@\w+(?:\([^)]*\))?\s+)*class_name\s+(\w+)", source.text, re.MULTILINE)
        }
        project.facts["godot_classes"] = frozenset(found)
    return project.facts["godot_classes"]


def check_node_paths(source: Source, _project: Project) -> Iterator[Hit]:
    """G005: no climbing through the tree to reach a collaborator."""
    script: _Script = _scan(source.text)
    message: str = "let the owner pass this node in; do not climb two parents to find it"
    for match in re.finditer(r"\bget_parent\(\)\s*\.\s*get_parent\(\)", script.code):
        yield Hit("G005", script.line_at(match.start()), message)
    for literal in script.literals:
        before: str = script.code[: literal.start]
        if literal.text.startswith("../..") and re.search(
            r"(?:[$^]|\b(?:get_node|get_node_or_null|has_node|NodePath)\(\s*)$", before[-40:]
        ):
            yield Hit("G005", script.line_at(literal.start), message)


def check_signals(source: Source, _project: Project) -> Iterator[Hit]:
    """G007: signals are values, not strings."""
    script: _Script = _scan(source.text)
    for match in re.finditer(r"\b(connect|disconnect|emit_signal)\(\s*&?(?=[\"'])", script.code):
        name: str = script.literal_at(match.end()) or ""
        arguments: tuple[str, ...] = _split(
            script.code[match.end() : _matching(script.code, script.code.index("(", match.start()))]
        )
        # connect("name", callable) is the string API. A method of ours with one text argument is not.
        if name.isidentifier() and (match[1] == "emit_signal" or len(arguments) > 1):
            method: str = "emit" if match[1] == "emit_signal" else match[1]
            yield Hit("G007", script.line_at(match.start()), f"use the signal itself: {name}.{method}(...)")


def check_groups(source: Source, _project: Project) -> Iterator[Hit]:
    """G014: group names are constants, and a group is a set."""
    script: _Script = _scan(source.text)
    for match in _GROUP_CALL.finditer(script.code):
        name: str = script.literal_at(match.end() - 1) or ""
        # The engine names its own groups with a leading underscore.
        if not name.startswith("_"):
            yield Hit(
                "G014",
                script.line_at(match.end() - 1),
                f'name the group once: const GROUP_{name.upper()}: StringName = &"{name}"',
            )
    for match in re.finditer(r"\bget_first_node_in_group\(", script.code):
        yield Hit("G014", script.line_at(match.start()), "pass this node in; a group is a set, not a way to find one node")


def _is_in_lambda(body: str, position: int) -> bool:
    """Whether a lambda opens before a position of a body, so the code there may run later."""
    return re.search(r"\bfunc\b", body[:position]) is not None


def check_lifecycle(source: Source, _project: Project) -> Iterator[Hit]:
    """G015, G016 and G018: what each engine callback may do."""
    script: _Script = _scan(source.text)
    loops: dict[str, _Function] = {}
    for function in script.functions:
        if function.name == "_init":
            reads: re.Pattern[str] = re.compile(
                r"\$[\w\"'%]|(?:^|[=(,\[:]|\breturn|\bin|\band|\bor|\bnot)\s*%[A-Za-z_\"]|\bget_node\(", re.MULTILINE
            )
            for match in reads.finditer(function.body):
                if not _is_in_lambda(function.body, match.start()):
                    line: int = script.line_at(function.body_start + match.end() - 1)
                    yield Hit("G015", line, "read child nodes in _ready; they do not exist yet in _init")
        if function.name in ("_process", "_physics_process"):
            loops[function.name] = function
            for match in re.finditer(r"\bawait\b", function.body):
                if not _is_in_lambda(function.body, match.start()):
                    line = script.line_at(function.body_start + match.start())
                    yield Hit("G018", line, f"do not await in {function.name}, which runs every frame; use a Timer or a state")
    if len(loops) < 2:
        return
    members: set[str] = {item.name for item in script.declarations if item.keyword == "var" and item.indent == 0}
    shared: set[str] = members & _assigned(loops["_process"].body) & _assigned(loops["_physics_process"].body)
    if shared:
        later: _Function = max(loops.values(), key=lambda item: item.offset)
        message: str = f"confirm one clock owns {min(shared)}; _process and _physics_process both change it"
        yield Hit("G016", script.line_at(later.offset), message, is_review=True)


def _assigned(body: str) -> set[str]:
    """The names a body assigns to."""
    return set(re.findall(r"^[ \t]*(\w+)[ \t]*(?:[-+*/%&|^]|\*\*|<<|>>)?=(?!=)", body, re.MULTILINE))


def _names_a_type(script: _Script, offset: int) -> bool:
    """Whether a preloaded script serves as a class: created, or used as a type. Handed on as a value, it is a resource."""
    closing: int = _matching(script.code, script.code.index("(", offset))
    if script.code[closing + 1 :].startswith("."):
        return True
    line: str = script.code[script.line_starts[script.line_at(offset) - 1] : offset]
    held: re.Match[str] | None = re.search(r"\b(?:const|var)[ \t]+(\w+)[^\n]*=\s*$", line)
    if held is None:
        return False
    return re.search(rf"\b{held[1]}\.\w|(?:->|:|\[|\b(?:is|as|extends))[ \t]*{held[1]}\b", script.code) is not None


def _class_advice(source: Source, project: Project, path: str) -> str:
    """What to write in place of a preloaded script: the class it already declares, or the one it should."""
    root: str = _godot_root(project.root, source.path.rpartition("/")[0]) or ""
    target: str = f"{root}/{path.removeprefix('res://')}".lstrip("/")
    text: str = next((item.text for item in project.sources if item.path == target), "")
    declared: re.Match[str] | None = re.search(r"^class_name\s+(\w+)", text, re.MULTILINE)
    return f"use {declared[1]}" if declared is not None else f"give {target.rsplit('/', 1)[-1]} a class_name and use that name"


def check_calls(source: Source, project: Project) -> Iterator[Hit]:
    """G017, G019, G020 and G021: raw keys, script preloads, free() and assertions with effects."""
    script: _Script = _scan(source.text)
    for match in re.finditer(r"\bInput\.is_(?:physical_)?key(?:_label)?_pressed\(\s*KEY_\w+", script.code):
        yield Hit(
            "G017",
            script.line_at(match.start()),
            "confirm the key itself matters here; an action goes through InputMap",
            is_review=True,
        )
    for match in re.finditer(r"\bpreload\(\s*(?=[\"'])", script.code):
        path: str = script.literal_at(match.end()) or ""
        if path.endswith(".gd") and "/addons/" not in path and _names_a_type(script, match.start()):
            yield Hit("G019", script.line_at(match.end()), f"{_class_advice(source, project, path)} instead of preload")
    if not source.is_test:
        for match in re.finditer(r"(?:\.|^[ \t]*)free\(\)", script.code, re.MULTILINE):
            yield Hit("G020", script.line_at(match.end()), "confirm this is not a node; nodes use queue_free()", is_review=True)
    for match in re.finditer(r"\bassert\(", script.code):
        condition: str = script.code[match.end() : _matching(script.code, match.end() - 1)]
        change: re.Match[str] | None = _CHANGING_CALL.search(condition)
        if change is not None and not _is_in_lambda(condition, change.start()):
            yield Hit(
                "G021", script.line_at(match.start()), f"call {change[1]} before the assert; release builds skip the whole line"
            )


def check_form(source: Source, project: Project) -> Iterator[Hit]:
    """G024: the mechanical style."""
    script: _Script = _scan(source.text)
    if (project.root / source.path).read_bytes().startswith(b"\xef\xbb\xbf"):
        yield Hit("G024", 1, "save the file without a byte order mark")
    in_text: set[int] = {
        line
        for literal in script.literals
        for line in range(script.line_at(literal.start) + 1, script.line_at(literal.end - 1) + 1)
    }
    code_lines: list[str] = script.code.split("\n")
    for number, line in enumerate(source.lines, 1):
        if number in in_text:
            continue
        if line.startswith(" ") and line.strip():
            yield Hit("G024", number, "indent with tabs, not spaces")
        if len(line) >= 100 and code_lines[number - 1].strip() and not _holds_long_text(script, number, line):
            yield Hit("G024", number, f"the line is {len(line)} characters; keep it under 100")
    for literal in script.literals:
        if literal.quote.startswith("'") and '"' not in literal.text:
            yield Hit("G024", script.line_at(literal.start), "use double quotes")
    words: dict[str, str] = {
        "&&": "write and, not &&",
        "||": "write or, not ||",
        "!": "write not, not !",
        ";": "one statement per line, without ;",
    }
    for match in re.finditer(r"&&|\|\||!(?!=)|;", script.code):
        yield Hit("G024", script.line_at(match.start()), words[match[0]])
    for statement in script.statements:
        header: re.Match[str] | None = _BLOCK.match(statement.text)
        if header is None:
            continue
        loop: re.Match[str] | None = re.search(r"\bin\b", statement.text) if header[1] == "for" else None
        colon: int = _header_colon(statement.text, loop.end() if loop is not None else 0)
        if colon >= 0 and statement.text[colon + 1 :].strip():
            yield Hit("G024", script.line_at(statement.start), f"put the body of this {header[1]} on its own line")
    yield from _missing_commas(script)


def _holds_long_text(script: _Script, number: int, line: str) -> bool:
    """Whether a line is long because of one text that would not fit on a line of its own either."""
    indent: int = len(line) - len(line.lstrip())
    return any(
        script.line_at(literal.start) == number and indent + literal.end - literal.start >= 90 for literal in script.literals
    )


def _missing_commas(script: _Script) -> Iterator[Hit]:
    """Arrays, dictionaries and enums whose closing bracket has its own line, without a comma after the last item."""
    code: str = script.code
    for match in re.finditer(r"[\[{]", code):
        opening: int = match.start()
        before: str = code[:opening].rstrip()[-20:]
        previous: re.Match[str] | None = re.search(r"\w+$", before)
        # A bracket right after a name or a value reads an item or a type; it does not build a list.
        is_index: bool = code[opening] == "[" and (
            before.endswith((")", "]", '"', "'")) or (previous is not None and previous[0] not in _COLLECTION_WORDS)
        )
        closing: int = _matching(code, opening)
        body: str = code[opening + 1 : closing]
        if is_index or not body.strip() or closing >= len(code) or body.rpartition("\n")[2].strip() or "\n" not in body:
            continue
        # The body of a lambda ends the last item with a statement, where a comma does not belong.
        if not body.rstrip().endswith(",") and re.search(r"\bfunc\b", _split(body)[-1]) is None:
            yield Hit("G024", script.line_at(opening + len(body.rstrip())), "end the last item with a comma")


def _headers(text: str, kind: str) -> Iterator[tuple[int, dict[str, str]]]:
    """The line and the attributes of each [kind ...] section. A line inside a multi-line text is not a section."""
    is_in_text: bool = False
    for number, line in enumerate(text.split("\n"), 1):
        if not is_in_text and line.startswith(f"[{kind} "):
            yield number, {name: value.strip('"') for name, value in _HEADER.findall(line)}
        if len(re.findall(r'(?<!\\)(?:\\\\)*"', line)) % 2:
            is_in_text = not is_in_text


def check_scenes(project: Project) -> Iterator[Finding]:
    """G003 and G007: node names, scene file names and connections saved in scenes."""
    for path in project.configs("*.tscn"):
        name: str = path.rsplit("/", 1)[-1]
        if not _SNAKE.match(name.removesuffix(".tscn")):
            yield Finding(path, 1, "G003", f"name the file in snake_case, not {name}")
        text: str = project.read(path)
        for line, node in _headers(text, "node"):
            # A node with neither a type nor an instance comes from another scene, which names it.
            if ("type" in node or "instance" in node) and not _PASCAL.match(node.get("name", "")):
                yield Finding(path, line, "G003", f"name the node {node.get('name', '')} in PascalCase")
        for line, link in _headers(text, "connection"):
            message: str = f"connect {link.get('signal', 'this signal')} in the code of the scene that owns both sides"
            yield Finding(path, line, "G007", message)


def _autoloads(text: str) -> Iterator[tuple[int, str, str]]:
    """The line, name and res:// path of each autoload."""
    section: str = ""
    for number, line in enumerate(text.split("\n"), 1):
        if line.startswith("["):
            section = line.strip()
        entry: re.Match[str] | None = re.match(r'(\w+)="\*?(res://[^"]+)"', line)
        if section == "[autoload]" and entry is not None:
            yield number, entry[1], entry[2]


def check_project_settings(project: Project) -> Iterator[Finding]:
    """G013 and G022: autoloads and the top-level folders."""
    scripts: dict[str, Source] = {source.path: source for source in project.sources if source.suffix == ".gd"}
    for path in project.configs("project.godot"):
        folder: str = path.removesuffix("project.godot")
        for line, name, target in _autoloads(project.read(path)):
            if name.endswith("Manager"):
                yield Finding(
                    path, line, "G013", f"confirm {name} is one session-wide system, not a bucket of state", is_review=True
                )
            script: Source | None = scripts.get(folder + target.removeprefix("res://"))
            for declaration in _scan(script.text).declarations if script is not None else ():
                if script is not None and declaration.keyword == "class_name" and declaration.name == name:
                    declared: int = _scan(script.text).line_at(declaration.offset)
                    yield Finding(
                        script.path,
                        declared,
                        "G013",
                        f"remove this class_name; it hides the autoload {name}, which is already global",
                    )
        silos: list[str] = [name for name in _SILOS if (project.root / folder / name).is_dir()]
        if silos:
            message: str = f"confirm only shared content sits in {', '.join(f'{name}/' for name in silos)}"
            yield Finding(path, 1, "G022", message, is_review=True)


CHECKS: Final[tuple[Check, ...]] = (
    check_types,
    check_suppressions,
    check_names,
    check_order,
    check_node_paths,
    check_signals,
    check_groups,
    check_lifecycle,
    check_calls,
    check_form,
)

PROJECT_CHECKS: Final[tuple[ProjectCheck, ...]] = (check_scenes, check_project_settings)
