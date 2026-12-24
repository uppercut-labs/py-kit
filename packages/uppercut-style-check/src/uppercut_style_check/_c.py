"""C: rules C001 to C039. C++ keeps the same numbers for CPP001 to CPP039, so the checks both guides share live here."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Final

from ast_grep_py import SgNode
from uppercut_c_style import CheckResult, CStyleError, StyleConfig, check_paths, strip_literals

from ._model import (
    Check,
    Finding,
    Hit,
    ProjectCheck,
    Source,
    child_of_kind,
    children_of_kind,
    has_token,
    line_of,
    nearest,
    walk,
)
from ._names import UPPER, reads_as_predicate, upper_snake, words_of
from ._project import Project, StyleCheckError

C_SUFFIXES: Final[frozenset[str]] = frozenset({".c", ".h", ".inl"})
CPP_SUFFIXES: Final[frozenset[str]] = frozenset({".cpp", ".cc", ".cxx", ".hpp", ".hh"})
HEADER_SUFFIXES: Final[frozenset[str]] = frozenset({".h", ".hpp", ".hh"})
ALIASES: Final[frozenset[str]] = frozenset({"u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64"})
WIDE_NAMES: Final[frozenset[str]] = frozenset({"uintptr_t", "intptr_t", "uintmax_t", "intmax_t"})
RAW_INTEGERS: Final[re.Pattern[str]] = re.compile(
    r"^(?:std::)?(?:s(?:8|16|32|64)|u?int(?:8|16|32|64|ptr|max)_t|(?:(?:unsigned|signed|long|short|int)\b ?)+)$"
)
SCALARS: Final[re.Pattern[str]] = re.compile(
    r"^(?:std::)?(?:[uif](?:8|16|32|64)|s(?:8|16|32|64)|u?int(?:8|16|32|64|ptr|max)_t|size_t|ptrdiff_t|bool|float|double|(?:(?:unsigned|signed|long|short"
    r"|int|char|double)\b ?)+)$"
)
# The C runtime, Windows and libFuzzer fix these names and their signatures.
ENTRY_POINTS: Final[frozenset[str]] = frozenset(
    {"main", "wmain", "WinMain", "wWinMain", "DllMain", "LLVMFuzzerTestOneInput", "LLVMFuzzerInitialize"}
)
C_LIBRARY: Final[frozenset[str]] = frozenset(
    f"{name}.h"
    for name in (
        "assert complex ctype errno fenv float inttypes iso646 limits locale math setjmp signal stdalign stdarg stdatomic "
        "stdbit stdbool stdckdint stddef stdint stdio stdlib stdnoreturn string tgmath threads time uchar wchar wctype"
    ).split()
)
CPP_LIBRARY: Final[frozenset[str]] = frozenset(
    (
        "algorithm any array atomic barrier bit bitset cassert cctype cerrno cfenv cfloat charconv chrono cinttypes climits "
        "clocale cmath codecvt compare complex concepts condition_variable coroutine csetjmp csignal cstdarg cstddef cstdint "
        "cstdio cstdlib cstring ctime cuchar cwchar cwctype deque exception execution expected filesystem flat_map flat_set "
        "format forward_list fstream functional future generator initializer_list iomanip ios iosfwd iostream istream "
        "iterator latch limits list locale map mdspan memory memory_resource mutex new numbers numeric optional ostream "
        "print queue random ranges ratio regex scoped_allocator semaphore set shared_mutex source_location span spanstream "
        "sstream stack stacktrace stdexcept stdfloat stop_token streambuf string string_view strstream syncstream "
        "system_error thread tuple type_traits typeindex typeinfo unordered_map unordered_set utility valarray variant "
        "vector version"
    ).split()
)
# The guide names these engine headers. They hold types and helpers, never a declaration of the project's own functions.
_ENGINE_HEADERS: Final[frozenset[str]] = frozenset({"uce/types.h", "uce/math.h", "uce/native/ps2_address.h"})
_ENGINE_HELPER: Final[re.Pattern[str]] = re.compile(r"^(?:clamp|min|max|minimum|maximum|abs|absolute|lerp|sign|square|swap)$")
_ALLOCATORS: Final[frozenset[str]] = frozenset({"malloc", "calloc", "realloc", "aligned_alloc", "strdup", "strndup", "free"})
_LIBRARY_SYMBOLS: Final[frozenset[str]] = frozenset({"environ", "errno", "optarg", "optind", "opterr", "optopt"})
_LIBRARY_SIZES: Final[re.Pattern[str]] = re.compile(
    r"^(?:mem|str|wcs|fread|fwrite|malloc|calloc|realloc|aligned_alloc|qsort|bsearch|s?n?printf|v?sn)"
)

SNAKE: Final[re.Pattern[str]] = re.compile(r"^_*[a-z][a-z0-9_]*$|^_+$")
_PASCAL: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Za-z0-9]*$")
_QUESTIONS: Final[frozenset[str]] = frozenset({"is", "has", "can", "should", "was", "were", "did", "does"})
_NOT_PARTICIPLES: Final[frozenset[str]] = frozenset(
    "speed seed feed need bleed breed embed shred hundred elapsed used unused reserved padded signed unsigned".split()
)
# Participles and verbs that do not end in -ed, which also read as a statement.
_IRREGULAR: Final[frozenset[str]] = frozenset(
    "held hit won lost shown sent found down up set seen known begun broken hidden drawn built bound unbound "
    "kept left right exists".split()
)
_TEXT_NAMES: Final[frozenset[str]] = frozenset(
    "c ch chr char character letter glyph symbol digit separator delimiter quote terminator key first last next "
    "current value".split()
)
_BINARY_GAP: Final[tuple[str, ...]] = ("binary_expression", "assignment_expression", "init_declarator", "enumerator")
_NAMES: Final[tuple[str, ...]] = (
    "identifier",
    "field_identifier",
    "type_identifier",
    "qualified_identifier",
    "destructor_name",
    "operator_name",
    "structured_binding_declarator",
    "template_function",
)
_TOOL_PATH: Final[re.Pattern[str]] = re.compile(r"(^|/)(?:tools?|scripts?)/")
_TEST_FOLDER: Final[re.Pattern[str]] = re.compile(r"(^|/)tests?/")
_CPP_SYNTAX: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(?:class\s+\w+[^;()]*\{|namespace\b[\w\s:]*\{|template\s*<|using\s+(?:namespace\s+)?\w+[\w:]*\s*[=;]"
    r"|(?:public|private|protected)\s*:)"
    r"|\b[A-Za-z_]\w*::[A-Za-z_~]",
    re.MULTILINE,
)
_NUMBER: Final[str] = r"(?:0[xX][\da-fA-F]+|\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[fFuUlL]*"
_NUMERIC_VALUE: Final[re.Pattern[str]] = re.compile(rf"^[-~(\s]*{_NUMBER}[)\s]*(?:(?:[-+*/%|&^]|<<|>>)[-~(\s]*{_NUMBER}[)\s]*)*$")
_REPLACED: Final[frozenset[str]] = frozenset(
    "inline restrict bool true false static_assert alignas alignof thread_local snprintf vsnprintf strcasecmp strncasecmp "
    "strtok_r fseeko ftello main printf fprintf sprintf puts".split()
)
RAW_OR_ALIAS: Final[re.Pattern[str]] = re.compile(rf"^(?:{'|'.join(sorted(ALIASES))})$|{RAW_INTEGERS.pattern}")
STAR_MESSAGE: Final[str] = "put the pointer star on the type: u8* bytes"
LOOP_MESSAGE: Final[str] = "count this byte-range loop in u8"
WRAP_MESSAGE: Final[str] = "leave the loop before its u8 index wraps"


def is_cpp(source: Source) -> bool:
    """Whether the C++ guide's numbers apply to a file."""
    return source.suffix in CPP_SUFFIXES


def rule(source: Source, number: int) -> str:
    """A shared rule's id in the guide the file follows."""
    return f"{'CPP' if is_cpp(source) else 'C'}{number:03d}"


def is_platform(source: Source, project: Project) -> bool:
    """Whether the settings mark a file as console or native code."""
    return any(fnmatchcase(source.path, pattern) for pattern in project.settings.c_platform)


def is_tool(source: Source) -> bool:
    """Whether a file is test or tool code, which never runs inside a game's step."""
    return is_test(source) or _TOOL_PATH.search(source.path) is not None


def is_test(source: Source) -> bool:
    """Whether a file is a test, by the shared rule or by the guide's test_<module> name."""
    return source.is_test or source.name.startswith("test_") or _TEST_FOLDER.search(source.path) is not None


def bare(node: SgNode | None) -> SgNode | None:
    """An expression without the parentheses around it."""
    while node is not None and node.kind() in ("parenthesized_expression", "condition_clause"):
        node = next((child for child in node.children() if child.is_named() and child.kind() != "comment"), None)
    return node


@dataclass(frozen=True)
class Declared:
    """One name a declaration introduces, with its type as written."""

    name: str
    node: SgNode
    statement: SgNode
    type: str
    words: frozenset[str]
    stars: int = 0
    is_reference: bool = False
    is_array: bool = False
    is_callback: bool = False
    function: SgNode | None = None
    value: SgNode | None = None

    @property
    def is_plain(self) -> bool:
        """Whether the name holds one value of its type."""
        return self.stars == 0 and not (self.is_reference or self.is_array or self.is_callback or self.function)

    @property
    def is_parameter(self) -> bool:
        return self.statement.kind() in ("parameter_declaration", "optional_parameter_declaration")

    @property
    def is_field(self) -> bool:
        return self.statement.kind() == "field_declaration"


def type_text(node: SgNode | None) -> str:
    """A type as written, without the body of a structure declared in place."""
    if node is None:
        return ""
    if node.kind() in ("struct_specifier", "union_specifier", "enum_specifier", "class_specifier"):
        name: SgNode | None = node.field("name")
        return f"{node.kind().split('_')[0]} {name.text() if name is not None else ''}".strip()
    return re.sub(r"\s+", " ", node.text())


def _read_declarator(
    node: SgNode, statement: SgNode, type_name: str, words: frozenset[str], default: SgNode | None
) -> Declared | None:
    """Follow pointers, arrays and parentheses down to the declared name."""
    current: SgNode | None = node
    seen: list[str] = []
    value: SgNode | None = default
    function: SgNode | None = None
    is_callback: bool = False
    while current is not None:
        kind: str = current.kind()
        if kind in _NAMES:
            return Declared(
                name=current.text(),
                node=current,
                statement=statement,
                type=type_name,
                words=words,
                stars=seen.count("pointer_declarator"),
                is_reference="reference_declarator" in seen,
                is_array="array_declarator" in seen,
                is_callback=is_callback,
                function=function,
                value=value,
            )
        seen.append(kind)
        inner: SgNode | None = current.field("declarator")
        if kind == "init_declarator":
            value = current.field("value")
        elif kind == "function_declarator":
            if inner is not None and inner.kind() == "parenthesized_declarator":
                is_callback = True
            else:
                function = current
        elif kind in ("reference_declarator", "parenthesized_declarator"):
            inner = next(
                (child for child in current.children() if child.kind() in _NAMES or child.kind().endswith("_declarator")), None
            )
        elif kind not in ("pointer_declarator", "array_declarator"):
            return None
        current = inner
    return None


_WORDS: Final[frozenset[str]] = frozenset(
    {"storage_class_specifier", "type_qualifier", "virtual", "explicit_function_specifier", "inline"}
)


def declared_in(statement: SgNode) -> Iterator[Declared]:
    """Every name one declaration, field, parameter or function definition introduces."""
    declarators: list[SgNode] = statement.field_children("declarator")
    if not declarators:
        return
    words: frozenset[str] = frozenset(child.text() for child in statement.children() if child.kind() in _WORDS)
    type_name: str = type_text(statement.field("type"))
    default: SgNode | None = statement.field("default_value")
    for declarator in declarators:
        read: Declared | None = _read_declarator(declarator, statement, type_name, words, default)
        if read is not None:
            yield read


def variables(source: Source) -> list[Declared]:
    """Every variable, field and parameter of a file."""
    statements: list[SgNode] = source.nodes(
        "declaration", "field_declaration", "parameter_declaration", "optional_parameter_declaration"
    )
    found: list[Declared] = [
        item for statement in statements for item in declared_in(statement) if item.function is None and item.type
    ]
    # A macro the parser cannot see through can leave a type standing where the name belongs.
    return [item for item in found if item.name != "void" and not SCALARS.match(item.name)]


def is_file_scope(node: SgNode) -> bool:
    """Whether a declaration sits outside every function, class and parameter list."""
    return nearest(node, "compound_statement", "field_declaration_list", "parameter_list", "ERROR") is None


def functions(source: Source) -> list[Declared]:
    """Every function defined in a file, and every prototype at file scope."""
    found: list[Declared] = []
    for statement in source.nodes("function_definition", "declaration"):
        if statement.kind() == "declaration" and not is_file_scope(statement):
            continue
        found.extend(item for item in declared_in(statement) if item.function is not None)
    return found


def parameters(function: Declared) -> list[Declared]:
    """A function's named parameters."""
    listed: SgNode | None = function.function.field("parameters") if function.function is not None else None
    if listed is None:
        return []
    return [
        item
        for child in children_of_kind(listed, "parameter_declaration", "optional_parameter_declaration")
        for item in declared_in(child)
    ]


def has_fixed_signature(source: Source, project: Project, function: Declared) -> bool:
    """Whether the runtime, an SDK or the settings fix a function's name and types."""
    return (
        function.name in ENTRY_POINTS
        or function.name.startswith(("__", "Java_"))
        or function.name in project.settings.c_abi.get(source.path, ())
        or _is_marked_for_host(source, function)
        or _answers_unseen_header(source, project, function)
    )


def _is_marked_for_host(source: Source, function: Declared) -> bool:
    """Whether a macro such as WINAPI, CALLBACK or JNIEXPORT stands before the name, which a host then calls."""
    start: int = source.text.rfind("\n", 0, function.node.range().start.index) + 1
    before: str = source.text[start : function.node.range().start.index].replace(function.type, "")
    return re.search(r"\b[A-Z][A-Z0-9_]{3,}\b", before) is not None


def _answers_unseen_header(source: Source, project: Project, function: Declared) -> bool:
    """Whether a public function in another style may implement an SDK's own, declared in a header that was not checked."""
    return "static" not in function.words and not SNAKE.match(function.name) and _has_unseen_header(source, project)


def _has_unseen_header(source: Source, project: Project) -> bool:
    headers: frozenset[str] = project.fact("c_header_paths")
    return any(include.target not in headers | C_LIBRARY | CPP_LIBRARY for include in includes(source))


@dataclass(frozen=True)
class Include:
    """One #include line."""

    target: str
    is_angle: bool
    line: int
    is_conditional: bool


def includes(source: Source) -> list[Include]:
    """Every #include of a file, in order."""
    found: list[Include] = []
    for node in source.nodes("preproc_include"):
        path: SgNode | None = node.field("path")
        if path is None or path.kind() not in ("system_lib_string", "string_literal"):
            continue
        parent: SgNode | None = node.parent()
        is_conditional: bool = parent is not None and parent.kind() != "translation_unit"
        found.append(Include(path.text().strip('<>"'), path.kind() == "system_lib_string", line_of(node), is_conditional))
    return found


def is_excerpt(source: Source) -> bool:
    """Whether a file cannot stand alone: it includes nothing and uses the width aliases, or holds no directive at all.

    What such a file leaves out, such as a size assertion, may sit beside the line that includes it.
    """
    if source.nodes("preproc_include"):
        return False
    has_directive: bool = any(line.lstrip().startswith("#") for line in source.lines)
    return not has_directive or any(node.text() in ALIASES for node in source.nodes("type_identifier"))


def is_cpp_header(source: Source) -> bool:
    """Whether a .h file holds C++, which the C checks cannot read."""
    # C23 writes attributes such as [[gnu::packed]], so those colons prove nothing.
    code: str = re.sub(r"\[\[[^\]]*\]\]", "", strip_literals(source.text))
    return _CPP_SYNTAX.search(code) is not None


@lru_cache(maxsize=1024)
def _read_as_cpp(path: str, text: str) -> Source:
    return Source(f"{path}pp", text)


def cpp_view(source: Source) -> Source:
    """The same file, read with the C++ grammar when it is a .h that holds C++."""
    return _read_as_cpp(source.path, source.text) if source.suffix == ".h" and is_cpp_header(source) else source


def _is_resource_header(source: Source) -> bool:
    """Whether a header is written for Windows' resource compiler, whose tools fix its name and its macros."""
    return source.name in ("resource.h", "targetver.h")


# Names learned from every source.


def _all(sources: list[Source], suffixes: frozenset[str] = C_SUFFIXES | CPP_SUFFIXES) -> list[Source]:
    return [cpp_view(source) for source in sources if source.suffix in suffixes and not _is_resource_header(source)]


def collect_suffixes(sources: list[Source]) -> frozenset[str]:
    """Which kinds of C and C++ file the project holds."""
    return frozenset(source.suffix for source in sources if source.suffix in C_SUFFIXES | CPP_SUFFIXES)


def collect_unread_macros(sources: list[Source]) -> frozenset[str]:
    """Macros a header defines and no checked source reads. A framework or a resource script may."""
    known: list[Source] = _all(sources)
    names: set[str] = {
        name.text() for source in known for define in source.nodes("preproc_def") if (name := define.field("name")) is not None
    }
    read: set[str] = set()
    for source in known:
        code: str = re.sub(r"^[ \t]*#[ \t]*define[ \t]+\w+", "", source.text, flags=re.MULTILINE)
        read.update(names.intersection(re.findall(r"[A-Za-z_]\w*", code)))
    return frozenset(names - read)


_GAME_LOOP: Final[frozenset[str]] = frozenset({"step", "tick", "update"})
_GAME_THINGS: Final[frozenset[str]] = frozenset(
    {"game", "match", "player", "enemy", "world", "level", "simulation", "sim", "fighter"}
)


def collect_game_code(sources: list[Source]) -> frozenset[str]:
    """Signs of a game: a function that steps something in it, such as game_step or PlayerUpdate, or an engine header."""
    signs: set[str] = set()
    for source in _all(sources):
        signs.update(include.target for include in includes(source) if include.target.startswith("uce/"))
        for function in functions(source):
            words: list[str] = words_of(function.name.rsplit("::", 1)[-1])
            if len(words) == 2 and _GAME_LOOP.intersection(words) and _GAME_THINGS.intersection(words):
                signs.add(function.name)
    return frozenset(signs)


def _read_integer(text: str) -> int | None:
    match: re.Match[str] | None = re.match(r"^\(?\s*(0[xX][\da-fA-F]+|\d+)[uUlL]*\s*\)?$", text.strip())
    if match is None:
        return None
    return int(match[1], 16) if match[1][:2] in ("0x", "0X") else int(match[1])


def collect_constants(sources: list[Source]) -> frozenset[str]:
    """Whole-number constants as NAME=value, and every constant's bare name. One with two values keeps only its name."""
    values: dict[str, set[int]] = {}
    for source in _all(sources):
        for enumeration in enums(source):
            following: int | None = 0
            for enumerator in enumeration.enumerators:
                name: SgNode | None = enumerator.field("name")
                value: SgNode | None = enumerator.field("value")
                following = _read_integer(value.text()) if value is not None else following
                if name is not None:
                    values.setdefault(name.text(), set()).update(() if following is None else (following,))
                following = None if following is None else following + 1
        for define in source.nodes("preproc_def"):
            defined: SgNode | None = define.field("name")
            text: SgNode | None = define.field("value")
            number: int | None = _read_integer(text.text()) if text is not None else None
            if defined is not None:
                values.setdefault(defined.text(), set()).update(() if number is None else (number,))
        for item in variables(source) if is_cpp(source) else []:
            if "constexpr" in item.words and item.value is not None:
                constant: int | None = _read_integer(item.value.text().strip("{} "))
                values.setdefault(item.name, set()).update(() if constant is None else (constant,))
    known: set[str] = {f"{name}={min(numbers)}" for name, numbers in values.items() if len(numbers) == 1}
    return frozenset(known | set(values))


def collect_conditionals(sources: list[Source]) -> frozenset[str]:
    """Every name a preprocessor condition reads, so its #define is a build flag."""
    names: set[str] = set()
    for source in _all(sources):
        for match in re.finditer(
            r"^[ \t]*#[ \t]*(?:if|ifdef|ifndef|elif|elifdef|elifndef)\b(.*(?:\\\n.*)*)", source.text, re.MULTILINE
        ):
            names.update(re.findall(r"[A-Za-z_]\w*", match[1]))
    return frozenset(names)


def collect_header_names(sources: list[Source]) -> frozenset[str]:
    """Functions and variables a header declares."""
    names: set[str] = set()
    for source in _all(sources, HEADER_SUFFIXES):
        names.update(function.name for function in functions(source))
        names.update(item.name for item in variables(source) if "extern" in item.words)
    return frozenset(names)


def collect_header_paths(sources: list[Source]) -> frozenset[str]:
    """Every way a checked header can be included: its name, and its path from each folder above it."""
    paths: set[str] = set()
    for source in sources:
        if source.suffix not in HEADER_SUFFIXES:
            continue
        parts: list[str] = source.path.split("/")
        paths.update("/".join(parts[index:]) for index in range(len(parts)))
    return frozenset(paths)


def collect_project_headers(sources: list[Source]) -> frozenset[str]:
    """The same for headers outside the tests, where a stand-in for an SDK header carries the SDK's name."""
    return collect_header_paths([source for source in sources if not is_test(source)])


def collect_structures(sources: list[Source]) -> frozenset[str]:
    """Typedef names that are a structure or a union, or rename one."""
    structures: set[str] = set()
    renames: dict[str, str] = {}
    for source in _all(sources, C_SUFFIXES):
        for definition in source.nodes("type_definition"):
            target: SgNode | None = definition.field("type")
            for name in definition.field_children("declarator"):
                if target is None or name.kind() != "type_identifier":
                    continue
                if target.kind() in ("struct_specifier", "union_specifier"):
                    structures.add(name.text())
                elif target.kind() == "type_identifier":
                    renames[name.text()] = target.text()
    for renamed, target_name in renames.items():
        seen: set[str] = {renamed}
        while target_name not in structures and target_name in renames and target_name not in seen:
            seen.add(target_name)
            target_name = renames[target_name]
        if target_name in structures:
            structures.add(renamed)
    return frozenset(structures)


def collect_size_asserts(sources: list[Source]) -> frozenset[str]:
    """Types whose size some static assert states."""
    names: set[str] = set()
    for source in _all(sources):
        for match in re.finditer(
            r"\b(?:static_assert|_Static_assert|\w*(?:STATIC|COMPILE)\w*ASSERT\w*)\s*\(([^;]*)", source.text
        ):
            names.update(re.findall(r"\bsizeof\s*\(\s*(?:enum\s+)?(?:\w+::)*(\w+)\s*\)", match[1]))
    return frozenset(names)


# C001, C003 and C006 through the published kit, and what it leaves out.


def _signature_lines(source: Source) -> set[int]:
    """The lines of signatures the runtime fixes and of the width aliases' own definitions."""
    lines: set[int] = set()
    for function in functions(source):
        if function.name in ENTRY_POINTS and function.function is not None:
            lines.update(range(line_of(function.statement), function.function.range().end.line + 2))
    for definition in source.nodes("type_definition"):
        if any(name.text() in ALIASES for name in definition.field_children("declarator")):
            lines.update(range(line_of(definition), definition.range().end.line + 2))
    return lines


def _run_kit(project: Project, sources: list[Source]) -> CheckResult:
    config: StyleConfig = StyleConfig(abi=project.settings.c_abi)
    names: list[str] = [source.path for source in sources]
    try:
        return check_paths(project.root, names, config)
    except UnicodeDecodeError:
        # The kit reads strict UTF-8. Older sources hold Shift-JIS comments, so it gets the text already decoded.
        with TemporaryDirectory() as folder:
            for source in sources:
                target: Path = Path(folder) / source.path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(source.text, encoding="utf-8", newline="\n")
            return check_paths(folder, names, config)


def check_kit(project: Project) -> Iterator[Finding]:
    """C001, C003 and C006: integer spellings, pointer stars and byte loops, as the published C style kit reads them."""
    sources: list[Source] = [source for source in _all(project.sources, C_SUFFIXES) if not is_cpp(source)]
    if not sources:
        return
    try:
        result: CheckResult = _run_kit(project, sources)
    except CStyleError as error:
        raise StyleCheckError(str(error)) from error
    fixed: dict[str, set[int]] = {source.path: _signature_lines(source) for source in sources}
    wide: dict[str, set[int]] = {
        source.path: {line_of(loop) for loop in source.nodes("for_statement") if _needs_width(loop)} for source in sources
    }
    for found in result.findings:
        if "pointer" in found.message:
            yield Finding(found.path, found.line, "C003", STAR_MESSAGE)
        elif "loop" in found.message or "explicit exit" in found.message:
            if found.line not in wide[found.path]:
                yield Finding(found.path, found.line, "C006", WRAP_MESSAGE if "explicit exit" in found.message else LOOP_MESSAGE)
        elif found.line not in fixed[found.path]:
            yield Finding(
                found.path,
                found.line,
                "C001",
                f"use an exact-width type, u8 to u64 or i8 to i64, for {found.message.rsplit(' ', 1)[-1]}",
            )


def check_pointer_integers(source: Source, _project: Project) -> Iterator[Hit]:
    """C001: the pointer-sized names the kit does not list."""
    for node in source.nodes("primitive_type", "type_identifier"):
        if node.text() in WIDE_NAMES:
            yield Hit("C001", line_of(node), f"use an exact-width type, u8 to u64 or i8 to i64, for {node.text()}")


def check_stars(source: Source, _project: Project) -> Iterator[Hit]:
    """C003: no space between a type and its star, whatever the type is called."""
    text: str = source.text
    for node in source.nodes(
        "pointer_declarator", "abstract_pointer_declarator", "reference_declarator", "abstract_reference_declarator"
    ):
        start: int = node.range().start.index
        if start == 0 or text[start - 1] not in " \t" or text[text.rfind("\n", 0, start) + 1 : start].strip() == "":
            continue
        symbol: str = text[start]
        yield Hit(rule(source, 3), line_of(node), STAR_MESSAGE if symbol == "*" else "put the & on the type, not the name")


def _needs_width(loop: SgNode) -> bool:
    """Whether a byte index would not do: the step is not one, or the body moves the index or takes its address."""
    initializer: SgNode | None = loop.field("initializer")
    names: list[str] = [item.name for item in declared_in(initializer)] if initializer is not None else []
    update: SgNode | None = loop.field("update")
    body: SgNode | None = loop.field("body")
    if not names or update is None or update.kind() != "update_expression":
        return update is not None and update.kind() != "update_expression"
    for node in walk(body) if body is not None else ():
        if (
            node.kind() in ("update_expression", "pointer_expression")
            and node.text().strip("+-&") == names[0]
            and not node.text().startswith("*")
        ):
            return True
        if node.kind() == "assignment_expression" and (left := node.field("left")) is not None and left.text() == names[0]:
            return True
    return False


def _bound(node: SgNode, project: Project) -> int | None:
    """A loop bound's value when it is a literal or a constant with one value below 257."""
    number: int | None = _read_integer(node.text())
    if number is not None:
        return number
    name: str = node.text().rsplit("::", 1)[-1]
    if not UPPER.match(name):
        return None
    constants: frozenset[str] = project.fact("c_constants")
    if name == "PLAYER_COUNT" and name not in constants:
        # The guide's own example: a match never has 256 players, wherever the constant lives.
        return 1
    return next((value for value in range(257) if f"{name}={value}" in constants), None)


def check_loops(source: Source, project: Project) -> Iterator[Hit]:
    """C006: a loop bounded by an enum constant or a literal below 257 counts in u8 and stops before 256."""
    for loop in source.nodes("for_statement"):
        initializer: SgNode | None = loop.field("initializer")
        condition: SgNode | None = bare(loop.field("condition"))
        if condition is not None and condition.kind() == "binary_expression" and has_token(condition, "&&"):
            condition = bare(condition.field("left"))
        if initializer is None or condition is None or condition.kind() != "binary_expression" or _needs_width(loop):
            continue
        index: Declared | None = next(declared_in(initializer), None)
        left: SgNode | None = condition.field("left")
        right: SgNode | None = condition.field("right")
        operator: SgNode | None = condition.field("operator")
        if index is None or left is None or right is None or operator is None or left.text() != index.name or not index.is_plain:
            continue
        start: int | None = _read_integer(index.value.text().strip("{} ")) if index.value is not None else None
        end: int | None = _bound(right, project)
        if start is None or end is None or operator.text() not in ("<", "<="):
            continue
        limit: int = end - (operator.text() == "<")
        if not 0 <= limit <= 255:
            continue
        if index.type == "u8":
            if limit == 255:
                yield Hit(rule(source, 6), line_of(loop), WRAP_MESSAGE)
        elif index.type in ALIASES or index.type == "size_t" or RAW_INTEGERS.match(index.type):
            yield Hit(rule(source, 6), line_of(loop), LOOP_MESSAGE)


# C002, C004, C005 and C010: what a name and its type say together.


def leaf_name(node: SgNode | None) -> str | None:
    """The variable or field an expression ends in, such as page in menu->page."""
    node = bare(node)
    if node is None:
        return None
    if node.kind() == "identifier":
        return node.text()
    if node.kind() == "field_expression":
        field: SgNode | None = node.field("field")
        return None if field is None else field.text()
    if node.kind() in ("subscript_expression", "pointer_expression"):
        return leaf_name(node.field("argument"))
    return None


@dataclass(frozen=True)
class Use:
    """One place a name is given a value, compared or counted."""

    operator: str
    value: SgNode | None


def uses_of(source: Source) -> dict[str, list[Use]]:
    """What a file does with each variable and field, by name."""
    uses: dict[str, list[Use]] = {}

    def add(name: str | None, operator: str, value: SgNode | None) -> None:
        if name is not None:
            uses.setdefault(name, []).append(Use(operator, value))

    for node in source.nodes("assignment_expression", "binary_expression"):
        operator: SgNode | None = node.field("operator")
        add(leaf_name(node.field("left")), operator.text() if operator is not None else "", node.field("right"))
        if node.kind() == "binary_expression" and operator is not None and operator.text() in ("==", "!=", "<", ">", "<=", ">="):
            add(leaf_name(node.field("right")), operator.text(), node.field("left"))
    for node in source.nodes("update_expression"):
        add(leaf_name(node.field("argument")), "++", None)
    for node in source.nodes("switch_statement"):
        add(leaf_name(node.field("condition")), "switch", None)
    for node in source.nodes("initializer_pair"):
        designator: SgNode | None = child_of_kind(node, "field_designator")
        add(designator.text().lstrip(".") if designator is not None else None, "=", node.field("value"))
    for item in variables(source):
        if item.value is not None:
            inner: list[SgNode] = (
                [child for child in item.value.children() if child.is_named()] if item.value.kind() == "initializer_list" else []
            )
            add(item.name, "=", inner[0] if len(inner) == 1 else item.value)
    return uses


def _is_yes_or_no(value: SgNode | None) -> bool:
    value = bare(value)
    if value is not None and value.kind() == "cast_expression":
        value = bare(value.field("value"))
    if value is None:
        return False
    if value.kind() == "number_literal":
        return _read_integer(value.text()) in (0, 1)
    operator: SgNode | None = value.field("operator") if value.kind() in ("unary_expression", "binary_expression") else None
    if operator is not None:
        return operator.text() in ("!", "==", "!=", "<", ">", "<=", ">=", "&&", "||")
    return value.kind() in ("true", "false") or value.text() in ("TRUE", "FALSE")


def _states(uses: list[Use]) -> str:
    """Whether every value a name is given is a yes or no ("two"), one is not ("more"), or the file does not say."""
    is_two: bool = False
    is_unknown: bool = False
    for use in uses:
        value: SgNode | None = bare(use.value)
        if value is not None and value.kind() == "cast_expression":
            value = bare(value.field("value"))
        if use.operator in ("&&", "||", ","):
            continue
        if use.operator not in ("=", "==", "!=") or value is None:
            return "more"
        text: str = value.text()
        number: int | None = _read_integer(text)
        is_constant: bool = (
            value.kind() in ("identifier", "qualified_identifier")
            and len(text) > 1
            and UPPER.match(text.rsplit("::")[-1]) is not None
        )
        if (is_constant and text not in ("TRUE", "FALSE")) or (number is not None and number > 1) or re.match(r"^-\d", text):
            return "more"
        if use.operator == "=":
            is_two = is_two or _is_yes_or_no(use.value)
            is_unknown = is_unknown or not _is_yes_or_no(use.value)
    return "two" if is_two and not is_unknown else "unknown"


def _asks_question(name: str) -> bool:
    words: list[str] = words_of(name)
    return bool(_QUESTIONS.intersection(words[:1])) or bool(
        {"is", "has", "can", "should", "was", "did"}.intersection(words[1:-1])
    )


def _reads_as_flag(name: str) -> bool:
    last: str = name.rsplit("_", 1)[-1]
    return _asks_question(name) or (len(last) >= 5 and last.endswith("ed") and last not in _NOT_PARTICIPLES)


def bool_name_problem(item: Declared) -> str | None:
    """What to do about a bool whose name does not read as a statement or question, or None."""
    if item.type not in ("bool", "_Bool") or item.stars or item.is_callback or not SNAKE.match(item.name):
        return None
    if reads_as_predicate(item.name) or words_of(item.name)[-1:] and words_of(item.name)[-1] in _IRREGULAR:
        return None
    return f"name the bool {item.name} as a statement or question, such as is_{re.sub(r'^[gms]_', '', item.name)}"


def check_two_states(source: Source, project: Project) -> Iterator[Hit]:
    """C002: a value with two states is a bool."""
    uses: dict[str, list[Use]] | None = None
    for item in variables(source):
        is_small: bool = item.type in ("u8", "i8")
        if not item.is_plain or not (
            is_small and _reads_as_flag(item.name) or RAW_OR_ALIAS.match(item.type) and _asks_question(item.name)
        ):
            continue
        uses = uses_of(source) if uses is None else uses
        states: str = _states(uses.get(item.name, []))
        is_shared: bool = (
            item.is_parameter
            or source.suffix in HEADER_SUFFIXES
            or (is_file_scope(item.statement) and "static" not in item.words)
        )
        if states == "more" or (item.is_parameter and _belongs_to_fixed(source, project, item)):
            continue
        if _asks_question(item.name) or (states == "two" and not is_shared):
            yield Hit(rule(source, 2), line_of(item.node), f"{item.name} is a yes or no; make it bool")
        else:
            yield Hit(rule(source, 2), line_of(item.node), f"make {item.name} a bool if it only has two states", is_review=True)
    for function in functions(source):
        name: str = function.name.rsplit("::", 1)[-1]
        if (
            function.stars == 0
            and RAW_OR_ALIAS.match(function.type)
            and _asks_question(name)
            and not has_fixed_signature(source, project, function)
        ):
            yield Hit(rule(source, 2), line_of(function.node), f"{name} answers a question; return bool")


def _belongs_to_fixed(source: Source, project: Project, item: Declared) -> bool:
    for ancestor in item.statement.ancestors():
        if ancestor.kind() in ("function_definition", "declaration", "field_declaration"):
            return any(has_fixed_signature(source, project, function) for function in declared_in(ancestor))
    return False


def _is_text(item: Declared, uses: list[Use]) -> bool:
    """Whether a char's name or any value it meets shows a character, or its values cannot be read here."""
    if item.name.rsplit("_", 1)[-1] in _TEXT_NAMES:
        return True
    values: list[SgNode] = [value for use in uses if (value := bare(use.value)) is not None]
    return any(value.kind() not in ("number_literal", "unary_expression") for value in values)


def check_chars(source: Source, project: Project) -> Iterator[Hit]:
    """C004: char is for text."""
    for node in source.nodes("sized_type_specifier"):
        if re.match(r"^(?:un)?signed\s+char$|^char\s+(?:un)?signed$", node.text()):
            yield Hit(rule(source, 4), line_of(node), "use u8 or i8 for numbers and bytes; char is for text")
    uses: dict[str, list[Use]] | None = None
    for item in variables(source):
        if item.type != "char" or not item.is_plain:
            continue
        uses = uses_of(source) if uses is None else uses
        known: list[Use] = uses.get(item.name, [])
        if _is_text(item, known) or (item.is_parameter and _belongs_to_fixed(source, project, item)):
            continue
        # Nothing here says what a parameter or field holds when this file never compares or sets it.
        is_unknown: bool = not known and (item.is_parameter or item.is_field)
        yield Hit(rule(source, 4), line_of(item.node), f"make {item.name} a u8 or i8 unless it is text", is_review=is_unknown)


def _holds_host_size(source: Source, item: Declared, uses: list[Use], sizes: set[str]) -> bool:
    """Whether a size_t meets a library result, another size_t, sizeof or a library call that takes a size."""
    for use in uses:
        for node in walk(use.value) if use.value is not None else ():
            if node.kind() in ("call_expression", "sizeof_expression") or (
                node.kind() in ("identifier", "field_identifier") and node.text() in sizes
            ):
                return True
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        arguments: SgNode | None = call.field("arguments")
        if function is None or arguments is None or not _LIBRARY_SIZES.match(function.text().removeprefix("std::")):
            continue
        if any(node.kind() in ("identifier", "field_identifier") and node.text() == item.name for node in walk(arguments)):
            return True
    return False


def check_sizes(source: Source, project: Project) -> Iterator[Hit]:
    """C005: size_t stays at the host's and the SDK's edge."""
    items: list[Declared] = [item for item in variables(source) if item.type.removeprefix("std::") == "size_t" and item.is_plain]
    uses: dict[str, list[Use]] = uses_of(source) if items else {}
    for item in items:
        # A bare count or index beside a buffer is a size; only a name that says what it counts shows a game value.
        if not re.search(r"[a-z0-9]_(?:count|index|total|number|slot|id|level|score)$", item.name) or re.match(
            r"(?:byte|char|element|item)s?_", item.name
        ):
            continue
        others: set[str] = {other.name for other in items if other.name != item.name}
        if _holds_host_size(source, item, uses.get(item.name, []), others) or (
            item.is_parameter and _belongs_to_fixed(source, project, item)
        ):
            continue
        yield Hit(
            rule(source, 5),
            line_of(item.node),
            f"give {item.name} a width chosen from its range; size_t is for host and SDK sizes",
        )


def check_names(source: Source, project: Project) -> Iterator[Hit]:
    """C010: snake_case values and PascalCase types."""
    for definition in source.nodes("type_definition"):
        for declarator in definition.field_children("declarator"):
            name: SgNode | None = next((node for node in walk(declarator) if node.kind() == "type_identifier"), None)
            if name is not None and name.text() not in ALIASES and not _PASCAL.match(name.text()):
                yield Hit("C010", line_of(name), f"name the type {name.text()} in PascalCase with no _t")
    for function in functions(source):
        if not SNAKE.match(function.name) and not has_fixed_signature(source, project, function):
            yield Hit("C010", line_of(function.node), f"name the function {function.name} in snake_case")
    has_unseen: bool = _has_unseen_header(source, project)
    for item in variables(source):
        is_constant: bool = "const" in item.words or "constexpr" in item.words
        if has_unseen and not (item.is_field or item.is_parameter or "static" in item.words) and is_file_scope(item.statement):
            continue
        if not SNAKE.match(item.name) and not (is_constant and UPPER.match(item.name)) and "extern" not in item.words:
            if nearest(item.statement, "ERROR") is None and not (item.is_parameter and _belongs_to_fixed(source, project, item)):
                yield Hit("C010", line_of(item.node), f"name the variable {item.name} in snake_case")


def check_constant_names(source: Source, _project: Project) -> Iterator[Hit]:
    """C010: macros and enumerators in UPPER_SNAKE, and bools that read as statements."""
    guards: set[str] = {guard for guard in (_guard_of(source),) if guard is not None}
    for define in source.nodes("preproc_def", "preproc_function_def"):
        macro: SgNode | None = define.field("name")
        if macro is None or macro.text() in guards or UPPER.match(macro.text()) or macro.text().startswith("__"):
            continue
        # A lowercase macro over a keyword or a library function has the name it replaces.
        if macro.text() in ALIASES or macro.text() in _REPLACED or macro.text() in _ALLOCATORS:
            continue
        yield Hit(rule(source, 10), line_of(macro), f"name the macro {macro.text()} in UPPER_SNAKE")
    for enumerator in source.nodes("enumerator"):
        value: SgNode | None = enumerator.field("name")
        if value is not None and not UPPER.match(value.text()):
            yield Hit(rule(source, 10), line_of(value), f"name the enumerator {value.text()} in UPPER_SNAKE")
    for item in variables(source):
        problem: str | None = bool_name_problem(item)
        if problem is not None:
            yield Hit(rule(source, 10), line_of(item.node), problem)


# C011, C012 and C027: places to read.


def check_passing(source: Source, project: Project) -> Iterator[Hit]:
    """C011, C012: a pointer to one scalar is named for it, and a structure goes by pointer."""
    structures: frozenset[str] = project.fact("c_structures")
    read: set[str] = set()
    for function in functions(source):
        if has_fixed_signature(source, project, function):
            continue
        # The first place a file copies a structure stands for the rest of them.
        for item in (function, *parameters(function)):
            if (item is function or item.is_plain) and item.stars == 0 and item.type in structures - read:
                read.add(item.type)
                yield Hit(
                    "C012",
                    line_of(item.node),
                    f"pass and return {item.type} through pointers, as every structure is",
                    is_review=True,
                )
        yield from scalar_pointer_reviews(source, function)


def scalar_pointer_reviews(source: Source, function: Declared) -> Iterator[Hit]:
    """Rule 11: an output parameter the body writes only as *name, and never as an array, ends in _ptr."""
    body: SgNode | None = function.statement.field("body")
    outputs: list[Declared] = [
        item
        for item in parameters(function)
        if item.stars == 1
        and "const" not in item.words
        and SCALARS.match(item.type)
        and item.type != "char"
        and not item.name.endswith("_ptr")
    ]
    if body is None or not outputs:
        return
    named: list[SgNode] = [node for node in walk(body) if node.kind() == "identifier"]
    for item in outputs:
        parents: list[SgNode] = [parent for node in named if node.text() == item.name and (parent := node.parent()) is not None]
        is_written: bool = any((up := parent.parent()) is not None and up.kind() == "assignment_expression" for parent in parents)
        if parents and is_written and all(parent.kind() == "pointer_expression" and has_token(parent, "*") for parent in parents):
            yield Hit(
                rule(source, 11),
                line_of(item.node),
                f"name {item.name} {item.name}_ptr if it points at one value",
                is_review=True,
            )


def memset_targets(source: Source) -> Iterator[SgNode]:
    """Every memset to zero over a whole object: memset(&menu, ...) or a size taken from a type or *pointer."""
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        arguments: SgNode | None = call.field("arguments")
        if function is None or arguments is None or function.text() not in ("memset", "std::memset"):
            continue
        values: list[SgNode] = [child for child in arguments.children() if child.is_named() and child.kind() != "comment"]
        if len(values) != 3 or values[1].text() != "0" or values[2].kind() != "sizeof_expression":
            continue
        size: str = values[2].text().removeprefix("sizeof").strip(" ()")
        if values[0].kind() == "pointer_expression" or size.startswith("*") or (_PASCAL.match(size) and not SCALARS.match(size)):
            yield call


def check_resets(source: Source, _project: Project) -> Iterator[Hit]:
    """C027: a reset names every field."""
    for call in memset_targets(source):
        yield Hit("C027", line_of(call), "reset the structure with a compound literal that names each field", is_review=True)


# C013 to C017: types, enums, switches and constants.


def check_renames(source: Source, _project: Project) -> Iterator[Hit]:
    """C013: a typedef defines something."""
    names: list[str] = [name.text() for item in source.nodes("type_definition") for name in item.field_children("declarator")]
    for definition in source.nodes("type_definition"):
        target: SgNode | None = definition.field("type")
        if target is None or target.kind() not in ("type_identifier", "primitive_type", "sized_type_specifier"):
            continue
        if child_of_kind(definition, "attribute_specifier") is not None:
            continue
        for name in definition.field_children("declarator"):
            # A name defined twice in one file is chosen by an #if, so it does more than rename.
            if name.kind() == "type_identifier" and name.text() not in ALIASES and names.count(name.text()) == 1:
                yield Hit(
                    "C013",
                    line_of(name),
                    f"{name.text()} only renames {target.text()}; use {target.text()} and let the variable's name say more",
                )


@dataclass(frozen=True)
class Enumeration:
    """An enum with a body."""

    node: SgNode
    name: str | None
    width: str | None
    is_typedef: bool
    is_scoped: bool
    enumerators: tuple[SgNode, ...]


def enums(source: Source) -> list[Enumeration]:
    """Every enum with a body. C23's `enum : u8` reaches here with the width where C keeps the tag."""
    found: list[Enumeration] = []
    for node in source.nodes("enum_specifier"):
        body: SgNode | None = node.field("body")
        if body is None:
            continue
        colon: SgNode | None = next((child for child in node.children() if child.text().startswith(":")), None)
        tag: SgNode | None = None
        width: str | None = None
        for child in node.children():
            if child.kind() == "ERROR" and len(child.text()) > 1:
                width = child.text().lstrip(": \t\n")
            elif child.kind() in ("type_identifier", "primitive_type", "sized_type_specifier", "qualified_identifier"):
                if colon is not None and child.range().start.index > colon.range().start.index:
                    width = child.text()
                else:
                    tag = child
        parent: SgNode | None = node.parent()
        is_typedef: bool = parent is not None and parent.kind() == "type_definition"
        renamed: SgNode | None = child_of_kind(parent, "type_identifier") if parent is not None and is_typedef else None
        name: SgNode | None = renamed if renamed is not None else tag
        is_scoped: bool = has_token(node, "class") or has_token(node, "struct")
        listed: tuple[SgNode, ...] = tuple(child for child in walk(body) if child.kind() == "enumerator")
        found.append(Enumeration(node, None if name is None else name.text(), width, is_typedef, is_scoped, listed))
    return found


def check_enums(source: Source, project: Project) -> Iterator[Hit]:
    """C014 and C015: a named enum is a sized typedef, and its enumerators carry its name."""
    for enumeration in enums(source):
        name: str | None = enumeration.name
        if name is None:
            continue
        line: int = line_of(enumeration.node)
        if not enumeration.is_typedef:
            yield Hit("C014", line, f"make enum {name} a typedef with its width: typedef enum : u8 {{ ... }} {name};")
        elif enumeration.width is None:
            yield Hit("C014", line, f"state the width of {name}: typedef enum : u8 {{ ... }} {name};")
        elif name not in project.fact("c_size_asserts") and not is_excerpt(source):
            yield Hit("C014", line, f'add static_assert(sizeof({name}) == 1, "...") with its size after the enum')
        prefix: str = f"{upper_snake(name)}_"
        for enumerator in enumeration.enumerators:
            value: SgNode | None = enumerator.field("name")
            if value is None or not UPPER.match(value.text()):
                continue
            if not value.text().startswith(prefix):
                yield Hit("C015", line_of(value), f"start {value.text()} with {prefix}")
            elif value.text() == f"{prefix}COUNT" and enumerator != enumeration.enumerators[-1]:
                yield Hit("C015", line_of(value), f"put {prefix}COUNT last")


def _own_cases(switch: SgNode) -> list[SgNode]:
    """The labels of one switch, without those of a switch inside it."""
    body: SgNode | None = switch.field("body")
    pending: list[SgNode] = [body] if body is not None else []
    found: list[SgNode] = []
    while pending:
        node: SgNode = pending.pop()
        if node.kind() == "case_statement":
            found.append(node)
        pending.extend(child for child in reversed(node.children()) if child.kind() != "switch_statement")
    return found


def _content(case: SgNode) -> list[SgNode]:
    colon: int = next((index for index, child in enumerate(case.children()) if child.text() == ":"), 0)
    return [child for child in case.children()[colon + 1 :] if child.is_named() and child.kind() != "comment"]


def check_switches(source: Source, _project: Project) -> Iterator[Hit]:
    """C016: a default that reports what arrived."""
    for switch in source.nodes("switch_statement"):
        if any(node.kind() == "ERROR" for node in switch.children()):
            continue
        cases: list[SgNode] = _own_cases(switch)
        position: int | None = next((index for index, case in enumerate(cases) if has_token(case, "default")), None)
        if position is None:
            yield Hit(rule(source, 16), line_of(switch), "add a default that reports the unexpected value")
            continue
        content: list[SgNode] = next((found for case in cases[position:] if (found := _content(case))), [])
        if any(node.kind() in ("call_expression", "throw_statement") for part in content for node in walk(part)):
            continue
        # Characters and plain numbers are an open set, where a default that acts is the ordinary path.
        values: list[SgNode] = [value for case in cases if (value := case.field("value")) is not None]
        is_open: bool = bool(values) and all(value.kind() in ("char_literal", "number_literal") for value in values)
        if not is_open or all(
            part.kind() in ("break_statement", "expression_statement") and len(part.text()) < 7 for part in content
        ):
            yield Hit(rule(source, 16), line_of(cases[position]), "report in the default which value arrived and where")


def has_comment_at(source: Source, line: int) -> bool:
    """Whether a comment sits on a line, or is the nearest thing above it."""
    lines: list[str] = source.lines
    if re.search(r"/\*|//|\*/", lines[line - 1]):
        return True
    for above in range(line - 2, -1, -1):
        text: str = lines[above].strip()
        if text and not text.startswith("#"):
            return text.endswith("*/") or text.startswith("//")
    return False


def _configures_header(source: Source, define: SgNode, name: str) -> bool:
    """Whether a #define sets up a header included after it: nothing else in the file reads the name."""
    start: int = define.range().start.index
    is_before: bool = any(include.range().start.index > start for include in source.nodes("preproc_include"))
    return is_before and len(re.findall(rf"\b{name}\b", source.text)) == 1


def check_constants(source: Source, project: Project) -> Iterator[Hit]:
    """C017: a number is a constant with a type, not a macro, and an unnamed block says what it holds."""
    conditionals: frozenset[str] = project.fact("c_conditionals")
    is_assembled: bool = re.search(r"__ASSEMBL(?:ER|Y)__|_LANGUAGE_ASSEMBLY|__ASM__", source.text) is not None
    for define in source.nodes("preproc_def") if not is_assembled else []:
        name: SgNode | None = define.field("name")
        value: SgNode | None = define.field("value")
        if name is None or value is None or name.text() in conditionals or name.text().startswith("_"):
            continue
        text: str = strip_literals(value.text()).strip()
        if source.suffix in HEADER_SUFFIXES and name.text() in project.fact("c_unread_macros"):
            continue
        if not _NUMERIC_VALUE.match(text) or _configures_header(source, define, name.text()):
            continue
        is_float: bool = re.search(r"\d*\.\d|\d\.", text) is not None
        if is_cpp(source):
            yield Hit(
                "CPP017",
                line_of(define),
                f"make {name.text()} a static constexpr {'float' if is_float else 'integer with its width'}, not a macro",
            )
        else:
            yield Hit(
                "C017",
                line_of(define),
                f"make {name.text()} a static const float" if is_float else f"put {name.text()} in an unnamed enum block",
            )
    if is_excerpt(source):
        return
    unnamed: list[SgNode] = [item.node for item in enums(source) if item.name is None] if not is_cpp(source) else []
    unnamed += [
        node for node in source.nodes("struct_specifier", "union_specifier") if node.field("name") is None and node.field("body")
    ]
    for node in unnamed:
        parent: SgNode | None = node.parent()
        if (parent is None or parent.kind() != "type_definition") and not has_comment_at(source, line_of(node)):
            yield Hit(rule(source, 17), line_of(node), f"say in a comment what this unnamed {node.kind().split('_')[0]} is")


# C019 to C025: state, allocation, linkage and headers.


def check_state(source: Source, project: Project) -> Iterator[Hit]:
    """C019: no extern variables, and no file-scope state in simulation code."""
    first: Declared | None = None
    for item in variables(source):
        if item.is_field or item.is_parameter or not is_file_scope(item.statement):
            continue
        is_constant: bool = bool({"const", "constexpr"} & item.words) and item.stars == 0
        if "extern" in item.words:
            # A symbol of the linker or the C library exists only as an extern name, and a const table is not state.
            if not item.name.startswith("_") and item.name not in _LIBRARY_SYMBOLS and not {"const", "constexpr"} & item.words:
                yield Hit(
                    rule(source, 19), line_of(item.node), f"keep {item.name} in a structure with one owner; no extern variables"
                )
        elif "static" in item.words and not is_constant and not {"const", "constexpr"} & item.words:
            first = item if first is None else first
    if first is not None and not is_platform(source, project) and not is_tool(source):
        yield Hit(
            rule(source, 19),
            line_of(first.node),
            "confirm this file is not simulation code; it keeps state at file scope",
            is_review=True,
        )


def allocation_calls(source: Source) -> Iterator[tuple[SgNode, str]]:
    """Calls to malloc and its relatives."""
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        name: str = (
            function.text().removeprefix("std::")
            if function is not None and function.kind() in ("identifier", "qualified_identifier")
            else ""
        )
        if name in _ALLOCATORS:
            yield call, name


def check_allocation(source: Source, project: Project) -> Iterator[Hit]:
    """C020: only platform code allocates."""
    if is_platform(source, project) or is_tool(source):
        return
    for call, name in allocation_calls(source):
        yield Hit(
            "C020", line_of(call), f"use a fixed pool with a named capacity instead of {name}, or allocate in platform setup code"
        )


def _sees_every_header(source: Source, project: Project) -> bool:
    """Whether every header a file includes in quotes was checked too, so an undeclared name is known to be undeclared."""
    headers: frozenset[str] = project.fact("c_header_paths")
    targets: list[str] = [include.target for include in includes(source) if not include.is_angle]
    # Where the parser lost its place, a member or a local can look like a public name.
    if is_excerpt(source) or any(node.text() != ":" for node in source.nodes("ERROR")):
        return False
    return bool(headers) and all(
        re.sub(r"^(?:\.\.?/)+", "", target) in headers or target in _ENGINE_HEADERS for target in targets
    )


def check_linkage(source: Source, project: Project) -> Iterator[Hit]:
    """C023: static unless a header declares it, one header per public function, and (void) for no parameters."""
    declared: frozenset[str] = project.fact("c_header_names")
    is_visible: bool = _sees_every_header(source, project)
    called: set[str] = {
        callee.text() for call in source.nodes("call_expression") if (callee := call.field("function")) is not None
    }
    own: list[Declared] = functions(source)
    exported: list[Declared] = [function for function in own if _is_exported(source, project, function)]
    defined: set[str] = {function.name for function in exported if function.statement.kind() == "function_definition"}
    # A file that exports functions while no header is in sight was checked without its headers, so nothing is proven missing.
    is_proven: bool = is_visible or not defined
    for function in own:
        listed: SgNode | None = function.function.field("parameters") if function.function is not None else None
        if not is_cpp(source) and listed is not None and re.sub(r"\s", "", listed.text()) == "()":
            yield Hit("C023", line_of(function.node), f"write {function.name}(void) when there are no parameters")
        if function not in exported or source.suffix in HEADER_SUFFIXES or source.suffix == ".inl":
            continue
        if function.statement.kind() == "function_definition":
            if is_visible and function.name not in declared:
                yield Hit(rule(source, 23), line_of(function.node), f"make {function.name} static, or declare it in one header")
        elif function.name not in defined and (function.name in declared or (is_proven and function.name in called)):
            yield Hit(
                rule(source, 23),
                line_of(function.node),
                f"include the header that declares {function.name} instead of repeating its prototype",
            )
    for item in variables(source) if is_visible and source.suffix not in HEADER_SUFFIXES and source.suffix != ".inl" else []:
        if (
            item.is_field
            or item.is_parameter
            or not is_file_scope(item.statement)
            or item.words & {"static", "extern", "const", "constexpr"}
        ):
            continue
        if item.name not in declared and "::" not in item.name and nearest(item.statement, "namespace_definition") is None:
            # A linker script or a host may look a variable up by its symbol, which only its comment can say.
            yield Hit(
                rule(source, 23),
                line_of(item.node),
                f"make {item.name} static if nothing outside this file finds it",
                is_review=True,
            )


def _is_exported(source: Source, project: Project, function: Declared) -> bool:
    """Whether a function is public by plain choice: not static, inline, a member, an entry point or marked for a host."""
    statement: SgNode = function.statement
    if function.words & {"static", "inline", "constexpr"} or function.node.kind() != "identifier" or not function.type:
        return False
    if has_fixed_signature(source, project, function) or nearest(
        statement, "linkage_specification", "field_declaration_list", "template_declaration"
    ):
        return False
    space: SgNode | None = nearest(statement, "namespace_definition")
    if space is not None and space.field("name") is None:
        return False
    return child_of_kind(statement, "attribute_specifier", "attribute_declaration", "ms_declspec_modifier", "ERROR") is None


def _guard_of(source: Source) -> str | None:
    """The name a header's first directive tests, when that directive is #ifndef."""
    match: re.Match[str] | None = re.search(r"^[ \t]*#[ \t]*(\w+)[ \t]*(\w*)", strip_literals(source.text), re.MULTILINE)
    return match[2] if match is not None and match[1] == "ifndef" and source.suffix in HEADER_SUFFIXES else None


def check_headers(source: Source, project: Project) -> Iterator[Hit]:
    """C024: one guard form and one include order."""
    suffix: str = "HPP" if is_cpp(source) else "H"
    has_pragma: bool = False
    for call in source.nodes("preproc_call"):
        if re.match(r"^#\s*pragma\s+once\b", call.text()):
            has_pragma = True
            yield Hit(rule(source, 24), line_of(call), f"guard the header with #ifndef PROJECT_FILE_{suffix}, not #pragma once")
    if source.suffix in HEADER_SUFFIXES and not has_pragma:
        guard: str | None = _guard_of(source)
        is_defined: bool = (
            guard is not None and re.search(rf"^[ \t]*#[ \t]*define[ \t]+{guard}\b", source.text, re.MULTILINE) is not None
        )
        if not is_defined:
            if source.nodes(
                "declaration", "type_definition", "function_definition", "preproc_def", "class_specifier", "struct_specifier"
            ):
                yield Hit(rule(source, 24), 1, f"guard the header with #ifndef PROJECT_FILE_{suffix}")
        elif guard is not None and not re.match(rf"^[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]_{suffix}$", guard):
            yield Hit(
                rule(source, 24),
                1 + source.text[: source.text.index(guard)].count("\n"),
                f"name the guard PROJECT_FILE_{suffix}, not {guard}",
            )
    yield from _include_order(source, project)


def _include_order(source: Source, project: Project) -> Iterator[Hit]:
    headers: frozenset[str] = project.fact("c_project_headers")
    listed: list[Include] = includes(source)
    for include in listed:
        is_own: bool = include.target.startswith("uce/") or include.target in headers
        if include.is_angle and is_own and include.target not in C_LIBRARY | CPP_LIBRARY:
            yield Hit(rule(source, 24), include.line, f'include the project header "{include.target}" in quotes')
    if source.suffix in HEADER_SUFFIXES or source.suffix == ".inl":
        return
    # An include after the first declaration, inside an #if or of a data file sits where it does for a reason.
    code: list[int] = [
        line_of(node) for node in source.nodes("declaration", "function_definition", "type_definition", "preproc_def")
    ]
    limit: int = min(code, default=len(source.lines) + 1)
    block: list[Include] = [
        item for item in listed if not item.is_conditional and item.line < limit and re.search(r"\.h\w*$|^\w+$", item.target)
    ]
    stem: str = source.name.rsplit(".", 1)[0]
    own: list[Include] = [
        item for item in block if not item.is_angle and re.sub(r"\.h\w*$", "", item.target.rsplit("/", 1)[-1]) == stem
    ]
    if own and block[0] != own[0]:
        yield Hit(rule(source, 24), own[0].line, f"include {own[0].target} first")
    first_angle: int | None = next((item.line for item in block if item.is_angle), None)
    for item in block:
        if first_angle is not None and not item.is_angle and item.line > first_angle and item not in own:
            yield Hit(rule(source, 24), item.line, f'include "{item.target}" before the headers in angle brackets')


def check_sdk_headers(source: Source, project: Project) -> Iterator[Hit]:
    """C025: portable code includes the engine and the standard library only."""
    if is_platform(source, project) or is_tool(source) or (is_cpp(source) and not project.fact("c_game_code")):
        return
    headers: frozenset[str] = project.fact("c_project_headers")
    for include in includes(source):
        target: str = include.target
        if (
            not include.is_angle
            or target in C_LIBRARY
            or target.startswith("uce/")
            or target in headers
            or (is_cpp(source) and target in CPP_LIBRARY)
        ):
            continue
        yield Hit(
            rule(source, 25),
            include.line,
            f"move <{target}> to a console or native file; portable code includes only the engine and the C library",
        )


@dataclass(frozen=True)
class Scopes:
    """The types a file gives each name: the type, its stars and whether it is an array, by the function that holds it."""

    types: Mapping[tuple[int, str], set[tuple[str, int, bool]]]

    def known(self, node: SgNode | None) -> set[tuple[str, int, bool]]:
        """Every type an expression's last name can have where it stands. More than one means the file does not say."""
        name: str | None = leaf_name(node)
        if node is None or name is None:
            return set()
        is_field: bool = node.kind() == "field_expression"
        return (not is_field and self.types.get((_scope_of(node), name))) or self.types.get((-1, name), set())


def _scope_of(node: SgNode) -> int:
    function: SgNode | None = nearest(node, "function_definition")
    return -1 if function is None else function.range().start.index


def scopes(source: Source) -> Scopes:
    """The declared types of a file. A prototype's parameters name nothing outside it."""
    types: dict[tuple[int, str], set[tuple[str, int, bool]]] = {}
    for item in variables(source):
        scope: int = -1 if item.is_field else _scope_of(item.statement)
        if scope >= 0 or not item.is_parameter:
            types.setdefault((scope, item.name), set()).add((item.type, 99 if item.is_callback else item.stars, item.is_array))
    return Scopes(MappingProxyType(types))


def check_retyped_pointers(source: Source, _project: Project) -> Iterator[Hit]:
    """C026: bits go through a union or memcpy, never a cast pointer."""
    types: Scopes = scopes(source)
    for node in source.nodes("pointer_expression"):
        cast: SgNode | None = bare(node.field("argument")) if has_token(node, "*") else None
        target: SgNode | None = cast.field("type") if cast is not None and cast.kind() == "cast_expression" else None
        value: SgNode | None = bare(cast.field("value")) if cast is not None and target is not None else None
        if target is None or value is None or child_of_kind(target, "abstract_pointer_declarator") is None:
            continue
        wanted: str = type_text(target.field("type"))
        is_address: bool = value.kind() == "pointer_expression" and has_token(value, "&")
        known: set[tuple[str, int, bool]] = types.known(
            value.field("argument") if value.kind() == "pointer_expression" else value
        )
        if is_address:
            # The same type behind the cast only adds volatile or drops const; it retypes nothing.
            is_retyped: bool = known != {(wanted, 0, False)} and not (not known and "volatile" in target.text())
        else:
            is_retyped = len(known) == 1 and all(
                SCALARS.match(found) and SCALARS.match(wanted) and found != wanted and stars + array == 1
                for found, stars, array in known
            )
        if is_retyped:
            yield Hit(
                "C026", line_of(node), "read the bits through a union or memcpy, not a cast pointer", is_review=not is_address
            )


# C028 to C039: control flow, comments, form and tests.


def check_escapes(source: Source, _project: Project) -> Iterator[Hit]:
    """C028 and C029: no goto, and assert only in tests."""
    for node in source.nodes("goto_statement"):
        yield Hit(rule(source, 28), line_of(node), "replace the goto with an early return, a nested check or a small function")
    if is_test(source):
        return
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        if function is not None and function.text() == "assert":
            yield Hit(rule(source, 29), line_of(call), "handle the case or report it; assert is for tests")


_CODE_COMMENT: Final[re.Pattern[str]] = re.compile(
    r"^(?:.*(?:\w\s*\(.*\)|[\w\])]\s*[-+|&*/]?=[^=].*|->\w+.*|\breturn\b.*|\bbreak|\bcontinue));$|^(?:if|for|while|switch)\s*\(.*[{)]$",
    re.DOTALL,
)
_MARKERS: Final[re.Pattern[str]] = re.compile(
    r"^(?:style-allow|clang-format|SPDX|Copyright|NOLINT|fall ?-?through|cppcheck|lint)", re.IGNORECASE
)


def _comment_body(text: str) -> str:
    inner: str = text[2:] if text.startswith("//") else text[2:-2]
    return " ".join(re.sub(r"^\s*[*!/]*\s?", "", line).strip() for line in inner.split("\n")).strip()


def _sentence_problem(body: str, *, starts: bool, ends: bool) -> str | None:
    """What keeps a comment from being a full sentence, or None. Labels, file names and drawings pass."""
    first: str = body.split(" ", 1)[0]
    if (
        not re.match(r"^[A-Za-z]", body)
        or re.search(r"[._/()\d:=\[-]|[a-z][A-Z]|^lib", first.rstrip(".,:"))
        or re.search(r"\s{3}|[|=]{2}|--", body)
    ):
        return None
    if starts and body[0].islower():
        return "start the comment with a capital and make it a full sentence"
    if ends and re.search(r"[A-Za-z0-9,]$", body):
        return "end the comment with a full stop"
    return None


def check_comments(source: Source, _project: Project) -> Iterator[Hit]:
    """C030: full sentences in /* */, no task markers, no dead code, and a comment on each public function."""
    lines: list[str] = source.lines
    comments: list[SgNode] = source.nodes("comment")
    ends_at: set[int] = {node.range().end.line for node in comments}
    starts_at: set[int] = {node.range().start.line for node in comments}
    for node in comments:
        text: str = node.text()
        body: str = _comment_body(text)
        line: int = line_of(node)
        if _MARKERS.match(body):
            continue
        if re.search(r"\b(?:TODO|FIXME|XXX|HACK)\b", body):
            yield Hit(rule(source, 30), line, "do it now or track it in an issue; no task markers in comments")
        elif _CODE_COMMENT.match(body):
            yield Hit(rule(source, 30), line, "remove the commented-out code")
        elif text.startswith("//"):
            yield Hit(rule(source, 30), line, "write the comment as /* ... */")
        elif (
            lines[line - 1][: node.range().start.column].strip() == ""
            and lines[node.range().end.line][node.range().end.column :].strip() == ""
        ):
            is_first: bool = node.range().start.line - 1 not in ends_at
            is_last: bool = node.range().end.line + 1 not in starts_at
            problem: str | None = _sentence_problem(body, starts=is_first, ends=is_last)
            if problem is not None:
                yield Hit(rule(source, 30), line, problem)
    if source.suffix not in HEADER_SUFFIXES:
        return
    for function in functions(source):
        if function.statement.kind() == "declaration" and "static" not in function.words:
            parent: SgNode | None = function.statement.parent()
            outer: SgNode = (
                parent
                if parent is not None and parent.kind() in ("template_declaration", "linkage_specification")
                else function.statement
            )
            if not has_comment_at(source, line_of(outer)) and function.node.kind() == "identifier":
                yield Hit(rule(source, 30), line_of(function.node), f"say in a comment what {function.name} does for its caller")


_BRACED: Final[dict[str, str]] = {
    "function_definition": "the signature",
    "if_statement": "the if",
    "for_statement": "the for",
    "for_range_loop": "the for",
    "while_statement": "the while",
    "do_statement": "the do",
    "switch_statement": "the switch",
    "else_clause": "the else",
    "struct_specifier": "the struct",
    "union_specifier": "the union",
    "enum_specifier": "the enum",
    "class_specifier": "the class",
    "namespace_definition": "the namespace",
    "linkage_specification": "the extern",
}


def check_braces(source: Source, _project: Project) -> Iterator[Hit]:
    """C031: a brace opens on the line that introduces it, and else follows its brace."""
    for body in source.nodes("compound_statement", "field_declaration_list", "enumerator_list", "declaration_list"):
        owner: SgNode | None = body.parent()
        before: SgNode | None = body.prev()
        while before is not None and before.kind() == "comment":
            before = before.prev()
        if (
            owner is None
            or before is None
            or owner.kind() not in _BRACED
            or child_of_kind(owner, "ERROR", "preproc_if", "preproc_ifdef")
        ):
            continue
        if before.range().end.line < body.range().start.line:
            yield Hit(rule(source, 31), line_of(body), f"open the brace at the end of {_BRACED[owner.kind()]}'s line")
    for clause in source.nodes("else_clause"):
        previous: SgNode | None = clause.prev()
        if (
            previous is not None
            and previous.kind() == "compound_statement"
            and previous.range().end.line < clause.range().start.line
        ):
            yield Hit(rule(source, 31), line_of(clause), "write } else { on one line")


def _operator_of(node: SgNode) -> SgNode | None:
    operator: SgNode | None = node.field("operator")
    return operator if operator is not None else next((child for child in node.children() if child.text() == "="), None)


def check_spacing(source: Source, _project: Project) -> Iterator[Hit]:
    """C032: spaces after control keywords and around operators, and four-space indentation."""
    text: str = source.text
    for number, line in enumerate(source.lines, 1):
        if re.match(r" *\t", line):
            yield Hit(rule(source, 32), number, "indent with four spaces, not tabs")
    for node in source.nodes(
        "if_statement", "for_statement", "while_statement", "switch_statement", "do_statement", "for_range_loop"
    ):
        for keyword in node.children():
            if (
                keyword.text() in ("if", "for", "while", "switch")
                and text[keyword.range().end.index : keyword.range().end.index + 1] == "("
            ):
                yield Hit(rule(source, 32), line_of(keyword), f"put a space after {keyword.text()}")
    for node in source.nodes(*_BINARY_GAP):
        operator: SgNode | None = _operator_of(node)
        if operator is None or nearest(node, "ERROR") is not None:
            continue
        left: SgNode | None = node.field("left")
        if operator.text() in ("*", "-", "&", "+") and left is not None and re.match(r"^\(\w+\)$", left.text()):
            # The parser reads the cast in (u8)*cursor as a product.
            continue
        around: str = text[operator.range().start.index - 1] + text[operator.range().end.index : operator.range().end.index + 1]
        # C++ reads some templates as comparisons, so a tight < or > alone proves nothing there.
        if around.strip() == "" or (is_cpp(source) and operator.text() in ("<", ">")):
            continue
        yield Hit(rule(source, 32), line_of(operator), f"put spaces around {operator.text()}")
    yield from _indentation(source)


def _indentation(source: Source) -> Iterator[Hit]:
    """Statements sit four columns in from the brace that closes their block."""
    lines: list[str] = source.lines
    for block in source.nodes("compound_statement"):
        end: int = block.range().end.column - 1
        closing: str = lines[block.range().end.line]
        if closing[:end].strip() or "\t" in closing[:end] or block.range().start.line == block.range().end.line:
            continue
        for child in block.children():
            start: int = child.range().start.column
            line: int = child.range().start.line
            is_statement: bool = child.kind().endswith(("_statement", "declaration")) and child.kind() not in (
                "labeled_statement",
                "case_statement",
            )
            if is_statement and lines[line][:start].strip(" ") == "" and start != end + 4:
                yield Hit(rule(source, 32), line + 1, "indent four spaces from the line that opens the block")


def check_bodies(source: Source, _project: Project) -> Iterator[Hit]:
    """C033: braces on every body, and one statement and one declaration per line."""
    for node in source.nodes("if_statement", "for_statement", "while_statement", "do_statement", "for_range_loop", "else_clause"):
        body: SgNode | None = node.field("consequence") if node.kind() == "if_statement" else node.field("body")
        if node.kind() == "else_clause":
            body = next((child for child in reversed(node.children()) if child.is_named() and child.kind() != "comment"), None)
        if body is not None and body.kind() == "attributed_statement":
            body = child_of_kind(body, "compound_statement") or body
        if body is None or (node.kind() == "else_clause" and body.kind() == "if_statement"):
            continue
        keyword: str = node.children()[0].text()
        if body.kind() != "compound_statement":
            if not (node.kind() == "while_statement" and body.text() == ";") and nearest(node, "ERROR") is None:
                yield Hit(rule(source, 33), line_of(node), f"put braces on the {keyword} body")
            continue
        first: SgNode | None = next((child for child in body.children() if child.is_named() and child.kind() != "comment"), None)
        if first is not None and first.range().start.line == body.range().start.line:
            yield Hit(rule(source, 33), line_of(body), f"start the {keyword} body on its own line")
    for statement in source.nodes("declaration", "field_declaration"):
        parent: SgNode | None = statement.parent()
        if len(statement.field_children("declarator")) > 1 and parent is not None and parent.kind() != "for_statement":
            yield Hit(rule(source, 33), line_of(statement), "give each variable or field its own declaration")
    yield from _statements_per_line(source)


def _statements_per_line(source: Source) -> Iterator[Hit]:
    blocks: list[SgNode] = source.nodes(
        "compound_statement", "case_statement", "field_declaration_list", "translation_unit", "declaration_list"
    )
    for block in blocks:
        previous: SgNode | None = None
        for child in block.children():
            is_statement: bool = child.kind().endswith(("_statement", "declaration", "definition")) and child.text() != ";"
            if previous is not None and source.text[previous.range().end.index - 1] not in ";}":
                previous = None
            if not is_statement or child.kind() in ("compound_statement", "case_statement"):
                previous = None if child.kind() != "comment" else previous
                continue
            if (
                previous is not None
                and previous.range().end.line == child.range().start.line
                and previous.range().end.column <= child.range().start.column
            ):
                yield Hit(rule(source, 33), line_of(child), "put each statement on its own line")
            previous = child


def check_width(source: Source, _project: Project) -> Iterator[Hit]:
    """C034: lines stop at 120 columns, except a long string or a table row."""
    for number, line in enumerate(source.lines, 1):
        if (
            len(line) > 120
            and '"' not in line
            and "http" not in line
            and not re.match(r"^\s*(?:\[\w+\]\s*=\s*)?\{.*\},?\s*(?:/\*.*)?$", line)
        ):
            yield Hit(rule(source, 34), number, f"the line is {len(line)} columns; stop at 120")


def check_literals(source: Source, _project: Project) -> Iterator[Hit]:
    """C035: float and hex forms, ++index in loops, and no ternary."""
    uses_double: bool = re.search(r"\bdouble\b", source.text) is not None
    for node in source.nodes("conditional_expression"):
        yield Hit(rule(source, 35), line_of(node), "write if and else, not the ternary operator")
    for node in source.nodes("number_literal"):
        text: str = node.text().replace("'", "")
        if re.match(r"^0[xX]", text):
            if "." not in text and (text[1] == "X" or re.search(r"[A-F]", text)):
                yield Hit(
                    rule(source, 35), line_of(node), f"write the hex digits in lower case: {text[:-1].lower() + text[-1].lower()}"
                )
        elif re.match(r"^\.\d", text):
            yield Hit(rule(source, 35), line_of(node), f"write a digit before the point: 0{text}")
        elif re.match(r"^\d+\.(?!\d)", text):
            yield Hit(rule(source, 35), line_of(node), "write a digit after the point, such as 1.0f")
        elif re.match(r"^\d+\.\d+(?:[eE][-+]?\d+)?$", text) and not uses_double:
            yield Hit(rule(source, 35), line_of(node), f"end the float literal with f: {text}f")
    for loop in source.nodes("for_statement"):
        update: SgNode | None = loop.field("update")
        for step in walk(update) if update is not None else ():
            if step.kind() == "update_expression" and step.text().endswith(("++", "--")):
                yield Hit(rule(source, 35), line_of(step), f"write {step.text()[-2:]}{step.text()[:-2].strip()} in the loop")


def check_lengths(source: Source, _project: Project) -> Iterator[Hit]:
    """C036: a function over 100 lines deserves a second look."""
    for function in functions(source):
        body: SgNode | None = function.statement.field("body")
        length: int = body.range().end.line - body.range().start.line - 1 if body is not None else 0
        if length > 100:
            yield Hit(
                rule(source, 36),
                line_of(function.node),
                f"{function.name} is {length} lines; see whether each phase wants its own static function",
                is_review=True,
            )


def check_tests(source: Source, _project: Project) -> Iterator[Hit]:
    """C037: a host test is test_<module> and checks with assert."""
    if source.suffix in HEADER_SUFFIXES or source.suffix == ".inl":
        return
    is_named: bool = re.match(r"^test_[a-z0-9_]+$", source.name.rsplit(".", 1)[0]) is not None
    has_main: bool = any(
        function.name == "main" and function.statement.kind() == "function_definition" for function in functions(source)
    )
    if is_named and has_main and not re.search(r"\bassert\s*\(", strip_literals(source.text)):
        yield Hit(rule(source, 37), 1, "check with plain assert in a host test")
    elif not is_named and has_main and (_TEST_FOLDER.search(source.path) or re.search(r"_tests?\.\w+$", source.name)):
        yield Hit(rule(source, 37), 1, f"name the host test test_<module>{source.suffix}, not {source.name}")


def check_addresses(source: Source, _project: Project) -> Iterator[Hit]:
    """C039: addresses become pointers in the console's helper, never through a union or a cast of a literal."""
    for union in source.nodes("union_specifier"):
        body: SgNode | None = union.field("body")
        fields: list[Declared] = (
            [item for field in children_of_kind(body, "field_declaration") for item in declared_in(field)] if body else []
        )
        has_pointer: bool = any(item.stars and not item.is_array for item in fields)
        if has_pointer and any(item.is_plain and (RAW_OR_ALIAS.match(item.type) or item.type == "size_t") for item in fields):
            yield Hit(rule(source, 39), line_of(union), "convert the address with the console's address helper, not a union")
    if "address" in source.name or is_test(source):
        return
    for cast in source.nodes("cast_expression"):
        target: SgNode | None = cast.field("type")
        value: SgNode | None = bare(cast.field("value"))
        number: int | None = _read_integer(value.text()) if value is not None and value.kind() == "number_literal" else None
        if (
            target is not None
            and number is not None
            and number >= 0x1000
            and child_of_kind(target, "abstract_pointer_declarator")
        ):
            yield Hit(rule(source, 39), line_of(cast), "get this hardware address from the console's address helper")


def check_copies(project: Project) -> Iterator[Finding]:
    """C022: one static helper is written once, and the engine's helpers are not written again."""
    copies: dict[tuple[str, str], list[tuple[Source, int]]] = {}
    for source in _all([source for source in project.sources if cpp_view(source) is source]):
        uses_engine: bool = any(include.target.startswith("uce/") for include in includes(source))
        for function in functions(source):
            if (
                "static" not in function.words
                or function.node.kind() != "identifier"
                or nearest(function.statement, "field_declaration_list")
            ):
                continue
            body: SgNode | None = function.statement.field("body")
            is_prototype: bool = body is None and function.statement.text().rstrip().endswith(";")
            # A lone fragment cannot show its copies, so there the helper's well-known name is the evidence.
            is_fragment: bool = source.suffix == ".c" and is_excerpt(source) and body is None and not is_prototype
            if _ENGINE_HELPER.match(function.name) and (is_fragment or (uses_engine and body is not None)):
                yield Finding(
                    source.path,
                    line_of(function.node),
                    rule(source, 22),
                    f"use the engine's helper instead of a local {function.name}",
                )
            elif body is not None:
                text: str = re.sub(r"\s+", " ", strip_literals(body.text()))
                copies.setdefault((function.name, text), []).append((source, line_of(function.node)))
    for (name, _), places in copies.items():
        paths: set[str] = {source.path for source, _ in places}
        if len(paths) > 1:
            for source, line in places:
                others: str = min(paths - {source.path})
                yield Finding(source.path, line, rule(source, 22), f"{name} is copied in {others}; write it once and share it")


SHARED: Final[tuple[Check, ...]] = (
    check_loops,
    check_two_states,
    check_chars,
    check_sizes,
    check_constant_names,
    check_switches,
    check_constants,
    check_state,
    check_linkage,
    check_headers,
    check_sdk_headers,
    check_escapes,
    check_comments,
    check_braces,
    check_spacing,
    check_bodies,
    check_width,
    check_literals,
    check_lengths,
    check_tests,
    check_addresses,
    check_stars,
)
_C_ONLY: Final[tuple[Check, ...]] = (
    check_pointer_integers,
    check_names,
    check_passing,
    check_resets,
    check_renames,
    check_enums,
    check_allocation,
    check_retyped_pointers,
)


def check_c(source: Source, project: Project) -> Iterator[Hit]:
    """Every C check. A .h that holds C++ is not C, so it gets the C++ guide's one answer: rename it."""
    if _is_resource_header(source):
        return
    if source.suffix == ".h" and is_cpp_header(source):
        if "__cplusplus" not in source.text:
            yield Hit("CPP024", 1, "name this C++ header .hpp so the C++ rules are checked; .h is for headers a C file includes")
        return
    suffixes: frozenset[str] = project.fact("c_suffixes")
    if source.suffix == ".h" and CPP_SUFFIXES & suffixes and ".c" not in suffixes:
        yield Hit("CPP024", 1, "name this header .hpp unless a C file includes it", is_review=True)
    for check in (*_C_ONLY, *SHARED):
        yield from check(source, project)


CHECKS: Final[tuple[Check, ...]] = (check_c,)
PROJECT_CHECKS: Final[tuple[ProjectCheck, ...]] = (check_kit, check_copies)
FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    "c_suffixes": collect_suffixes,
    "c_game_code": collect_game_code,
    "c_unread_macros": collect_unread_macros,
    "c_constants": collect_constants,
    "c_conditionals": collect_conditionals,
    "c_header_names": collect_header_names,
    "c_header_paths": collect_header_paths,
    "c_project_headers": collect_project_headers,
    "c_structures": collect_structures,
    "c_size_asserts": collect_size_asserts,
}
