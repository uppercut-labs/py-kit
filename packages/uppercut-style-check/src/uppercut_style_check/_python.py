"""Python: rules PY001 to PY035, read with the standard library's own parser."""

from __future__ import annotations

import ast
import builtins
import io
import re
import tokenize
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Literal, TypeAlias, TypeVar

from ._model import Check, Hit, Source
from ._names import PASCAL, SNAKE, UPPER, category_name, silo_folder, vague_owner
from ._project import Project

_Node = TypeVar("_Node", bound=ast.AST)
_Function: TypeAlias = ast.FunctionDef | ast.AsyncFunctionDef
_Certainty: TypeAlias = Literal["no", "maybe", "sure"]
_Binding: TypeAlias = Literal["plain", "typed", "declared", "other"]
_Bindings: TypeAlias = dict[str, list[tuple[_Binding, ast.AST]]]

_FUNCTIONS: Final[tuple[type[ast.FunctionDef], type[ast.AsyncFunctionDef]]] = (ast.FunctionDef, ast.AsyncFunctionDef)
_TYPING: Final[frozenset[str]] = frozenset({"typing", "typing_extensions", "collections.abc"})
_SCALARS: Final[frozenset[str]] = frozenset({"str", "int", "float", "bool", "bytes", "complex"})
_MUTABLE: Final[frozenset[str]] = frozenset({"list", "dict", "set", "typing.List", "typing.Dict", "typing.Set"})
_BUILTIN_TYPES: Final[frozenset[str]] = _SCALARS | {"list", "dict", "set", "frozenset", "tuple", "type", "object", "bytearray"}
# Calls whose result a type checker only understands when the name has no annotation.
_TYPE_FACTORIES: Final[frozenset[str]] = frozenset(
    {
        *(f"{module}.{name}" for module in ("typing", "typing_extensions") for name in ("TypeVar", "ParamSpec", "TypeVarTuple")),
        *(f"{module}.{name}" for module in ("typing", "typing_extensions") for name in ("NewType", "NamedTuple", "TypedDict")),
        *("collections.namedtuple", "enum.Enum", "enum.IntEnum", "enum.StrEnum", "enum.Flag", "enum.IntFlag"),
        "dataclasses.make_dataclass",
    }
)
_PLAIN_BASES: Final[frozenset[str]] = frozenset(
    {"object", "abc.ABC", "typing.Generic", "typing.Protocol", "typing_extensions.Generic", "typing_extensions.Protocol"}
)
_HTTP_VERBS: Final[tuple[str, ...]] = ("get", "post", "put", "patch", "delete", "head", "options", "request")
_NETWORK: Final[frozenset[str]] = frozenset(
    {*(f"{module}.{verb}" for module in ("requests", "httpx") for verb in _HTTP_VERBS), "httpx.stream", "urllib.request.urlopen"}
)
_PROCESSES: Final[frozenset[str]] = frozenset(
    f"subprocess.{name}" for name in ("run", "call", "check_call", "check_output", "getoutput")
)
_DECODERS: Final[frozenset[str]] = frozenset({"json.loads", "json.load", "yaml.safe_load"})
_TOML_DECODERS: Final[frozenset[str]] = frozenset({"tomllib.loads", "tomllib.load", "tomli.loads", "tomli.load"})
_OPENERS: Final[frozenset[str]] = frozenset({"open", "io.open", "codecs.open", "gzip.open", "bz2.open", "lzma.open"})
# Calls that read a file they are given and never close it.
_READERS: Final[frozenset[str]] = frozenset(
    "load safe_load reader DictReader list tuple set len sum sorted enumerate next max min any all map filter zip".split()
)
_PATH_STRINGS: Final[frozenset[str]] = frozenset(
    f"os.path.{name}" for name in ("join", "dirname", "basename", "splitext", "abspath", "realpath", "expanduser")
)
_LOADERS: Final[frozenset[str]] = frozenset({"pickle.load", "pickle.loads", "marshal.load", "marshal.loads", "shelve.open"})
_CLOSERS: Final[frozenset[str]] = frozenset(
    {"close", "aclose", "__exit__", "__aexit__", "shutdown", "stop", "release", "terminate", "dispose", "cleanup"}
)
_BROAD: Final[frozenset[str]] = frozenset(
    {"BaseException", "asyncio.CancelledError", "asyncio.exceptions.CancelledError", "concurrent.futures.CancelledError"}
)
_SUPPRESSION: Final[re.Pattern[str]] = re.compile(
    r"#\s*(?:(?:type|pyright|ty):\s*ignore(?P<type>\[[^\]]+\])?|noqa\b(?P<noqa>:\s*[A-Z]+\d+(?:[,\s]+[A-Z]+\d+)*)?)",
    re.IGNORECASE,
)
_WHOLE_FILE: Final[re.Pattern[str]] = re.compile(r"#\s*(?:(?:flake8|ruff):\s*noqa\s*$|mypy:\s*ignore-errors)", re.IGNORECASE)
_CAMEL_CASE: Final[re.Pattern[str]] = re.compile(r"^_*[a-z][a-z0-9_]*[A-Z]")
_ASSIGNED: Final[str] = r"\.(\w+)(?:\s*:[^=\n]+)?\s*(?:[-+*/|&%^@]|//|\*\*|<<|>>)?=(?!=)"


@dataclass(frozen=True)
class _Module:
    """One parsed file with the lookups the checks share."""

    tree: ast.Module
    nodes: tuple[ast.AST, ...]
    index: Mapping[type[ast.AST], Sequence[ast.AST]]
    parents: Mapping[ast.AST, ast.AST]
    imports: Mapping[str, str]
    classes: Mapping[str, ast.ClassDef]
    functions: frozenset[str]
    comments: Mapping[int, str]
    text_lines: frozenset[int]

    def of(self, *kinds: type[_Node]) -> Iterator[_Node]:
        """Every node of these kinds, in source order within a kind."""
        for kind in kinds:
            for node in self.index.get(kind, ()):
                if isinstance(node, kind):
                    yield node

    def all_functions(self) -> Iterator[_Function]:
        """Every function and method, the async ones last."""
        yield from self.of(ast.FunctionDef)
        yield from self.of(ast.AsyncFunctionDef)

    def ancestors(self, node: ast.AST) -> Iterator[ast.AST]:
        """The nodes around a node, closest first."""
        parent: ast.AST | None = self.parents.get(node)
        while parent is not None:
            yield parent
            parent = self.parents.get(parent)

    def scope_of(self, node: ast.AST) -> ast.AST:
        """The function, lambda, class or module whose body a node runs in."""
        for ancestor in self.ancestors(node):
            if isinstance(ancestor, (*_FUNCTIONS, ast.Lambda, ast.ClassDef)):
                return ancestor
        return self.tree

    def origin(self, node: ast.AST | None) -> str:
        """The full dotted name an expression refers to through the imports, a bare name as itself, else an empty string."""
        parts: list[str] = []
        current: ast.AST | None = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name):
            return ""
        root: str | None = self.imports.get(current.id)
        if root is None:
            return "" if parts else current.id
        return ".".join([root, *reversed(parts)])

    def typing_name(self, node: ast.AST | None) -> str:
        """The name of a typing construct such as Final or Callable, however it was imported."""
        module, _, name = self.origin(node).rpartition(".")
        return name if module in _TYPING else ""

    def called(self, node: ast.AST | None) -> str:
        """The full name of what a call calls."""
        return self.origin(node.func) if isinstance(node, ast.Call) else ""

    def has_reason(self, line: int) -> bool:
        """Whether a comment sits on a line or directly above it."""
        return line in self.comments or line - 1 in self.comments


def _depth_first(root: ast.AST) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [root]
    while pending:
        node: ast.AST = pending.pop()
        yield node
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _says_why(comment: str) -> bool:
    """Whether a comment holds words besides the checks it silences."""
    return re.search(r"[A-Za-z]{3}", _SUPPRESSION.sub("", comment)) is not None


def _imports(nodes: Sequence[ast.AST]) -> dict[str, str]:
    names: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root: str = alias.name.split(".")[0]
                names[alias.asname or root] = alias.name if alias.asname else root
        elif isinstance(node, ast.ImportFrom):
            module: str = "." * node.level + (node.module or "")
            names.update({alias.asname or alias.name: f"{module}.{alias.name}" for alias in node.names})
    return names


def _comments(text: str) -> dict[int, str]:
    try:
        tokens: list[tokenize.TokenInfo] = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):  # pragma: no cover - the parser accepted the file already
        return {}
    return {token.start[0]: token.string for token in tokens if token.type == tokenize.COMMENT}


@lru_cache(maxsize=2)
def _parse(text: str) -> _Module | None:
    """The parsed file, or None when this Python version cannot read its syntax."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree: ast.Module = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    nodes: tuple[ast.AST, ...] = tuple(_depth_first(tree))
    index: dict[type[ast.AST], list[ast.AST]] = {}
    text_lines: set[int] = set()
    for node in nodes:
        index.setdefault(type(node), []).append(node)
        if isinstance(node, (ast.Constant, ast.JoinedStr)) and node.end_lineno is not None:
            text_lines.update(range(node.lineno + 1, node.end_lineno + 1))
    return _Module(
        tree=tree,
        nodes=nodes,
        index=index,
        parents={child: node for node in nodes for child in ast.iter_child_nodes(node)},
        imports=_imports(nodes),
        classes={node.name: node for node in tree.body if isinstance(node, ast.ClassDef)},
        functions=frozenset(node.name for node in tree.body if isinstance(node, _FUNCTIONS)),
        comments=_comments(text),
        text_lines=frozenset(text_lines),
    )


def _is_test(source: Source) -> bool:
    """Whether a file is test code. A test script run by name is often called test-something.py."""
    return source.is_test or source.name.startswith("test-")


def _names_matching(pattern: str) -> Callable[[list[Source]], frozenset[str]]:
    """A collector of every match of a pattern in the project's Python files."""
    compiled: re.Pattern[str] = re.compile(pattern, re.MULTILINE)
    return lambda sources: frozenset(
        name for source in sources if source.suffix == ".py" for name in compiled.findall(source.text)
    )


def _scope_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes that run in a scope itself, in source order, without the bodies of functions and classes inside it."""
    body: object = getattr(scope, "body", [])
    pending: list[ast.AST] = list(reversed(body)) if isinstance(body, list) else []
    while pending:
        node: ast.AST = pending.pop()
        yield node
        if not isinstance(node, (*_FUNCTIONS, ast.Lambda, ast.ClassDef)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _parameters(function: _Function) -> list[ast.arg]:
    arguments: ast.arguments = function.args
    extra: list[ast.arg] = [argument for argument in (arguments.vararg, arguments.kwarg) if argument is not None]
    return [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, *extra]


def _targets(statement: ast.AST) -> list[ast.expr]:
    """What an assignment assigns to."""
    if isinstance(statement, ast.Assign):
        return statement.targets
    return [statement.target] if isinstance(statement, ast.AnnAssign) else []


def _value_of(statement: ast.AST | None) -> ast.expr | None:
    return statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else None


def _single_target(statement: ast.AST | None) -> ast.expr | None:
    """The one place a statement or a walrus stores its value."""
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        return statement.targets[0]
    return statement.target if isinstance(statement, (ast.AnnAssign, ast.NamedExpr)) else None


def _decorators(module: _Module, node: _Function | ast.ClassDef) -> list[str]:
    return [module.origin(item.func if isinstance(item, ast.Call) else item) for item in node.decorator_list]


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _has_unpacked_keywords(call: ast.Call) -> bool:
    return any(keyword.arg is None for keyword in call.keywords)


def _is_constant(node: ast.AST | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value is value


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _unquoted(node: ast.expr) -> ast.expr:
    """An annotation without the quotes of a forward reference."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return node
    try:
        parsed: ast.expr = ast.parse(node.value.strip(), mode="eval").body
    except SyntaxError:
        return node
    for part in ast.walk(parsed):
        if isinstance(part, ast.expr):
            part.lineno = node.lineno
    return parsed


def _slices(node: ast.Subscript) -> list[ast.expr]:
    return list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]


def _type_parts(module: _Module, annotation: ast.expr) -> Iterator[ast.expr]:
    """Every type named in an annotation. The name before [ is left out: its subscript stands for it."""
    node: ast.expr = _unquoted(annotation)
    yield node
    if isinstance(node, ast.Subscript):
        name: str = module.typing_name(node.value)
        parts: list[ast.expr] = _slices(node)
        if name == "Literal":
            return
        # Callable[..., Any] is one mistake, reported whole.
        if name == "Annotated" or _is_open_callable(module, node):
            parts = parts[:1]
        for part in parts:
            yield from _type_parts(module, part)
    elif isinstance(node, ast.BinOp):
        yield from _type_parts(module, node.left)
        yield from _type_parts(module, node.right)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for item in node.elts:
            yield from _type_parts(module, item)


def _is_open_callable(module: _Module, node: ast.expr) -> bool:
    """Whether a type is Callable[..., Any], which promises nothing."""
    if not isinstance(node, ast.Subscript) or module.typing_name(node.value) != "Callable":
        return False
    parts: list[ast.expr] = _slices(node)
    return _is_constant(parts[0], ...) and module.typing_name(parts[-1]) == "Any"


def _alternatives(module: _Module, annotation: ast.expr) -> list[ast.expr]:
    """The members of a union, or the annotation itself."""
    node: ast.expr = _unquoted(annotation)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [*_alternatives(module, node.left), *_alternatives(module, node.right)]
    if isinstance(node, ast.Subscript) and module.typing_name(node.value) in ("Union", "Optional"):
        members: list[ast.expr] = [member for part in _slices(node) for member in _alternatives(module, part)]
        return [*members, ast.Constant(None)] if module.typing_name(node.value) == "Optional" else members
    return [node]


def _type_origins(module: _Module, annotation: ast.expr) -> list[str]:
    """The name of each member of a union, without its type arguments; None as an empty string."""
    return [
        module.origin(member.value if isinstance(member, ast.Subscript) else member)
        for member in _alternatives(module, annotation)
    ]


def _type_certainty(module: _Module, node: ast.AST) -> _Certainty:
    """Whether an assigned value is a type, so that the assignment names an alias."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides: set[_Certainty] = {_type_certainty(module, node.left), _type_certainty(module, node.right)}
        return "no" if "no" in sides else "sure" if "sure" in sides else "maybe"
    if isinstance(node, ast.Subscript):
        if module.origin(node.value) in _BUILTIN_TYPES or module.typing_name(node.value):
            return "sure"
        return "maybe" if _type_certainty(module, node.value) != "no" and not isinstance(node.slice, ast.Constant) else "no"
    if isinstance(node, ast.Constant):
        return "sure" if node.value is None else "no"
    if isinstance(node, ast.Name) and node.id not in module.imports:
        return "sure" if node.id in _BUILTIN_TYPES or node.id in module.classes else "no"
    last: str = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
    return "maybe" if PASCAL.match(last) and not UPPER.match(last) else "no"


def _is_alias_value(module: _Module, value: ast.expr) -> bool:
    return not isinstance(value, ast.Constant) and _type_certainty(module, value) == "sure"


def _is_union(module: _Module, node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        return module.typing_name(node.value) in ("Union", "Optional")
    return isinstance(node, ast.BinOp) and _type_certainty(module, node) == "sure"


def _type_statements(module: _Module) -> list[tuple[str, ast.expr]]:
    """The name and value of each `type X = ...`, which Python 3.12 added."""
    found: list[tuple[str, ast.expr]] = []
    for node in module.nodes:
        if type(node).__name__ == "TypeAlias":
            name: object = getattr(node, "name", None)
            value: object = getattr(node, "value", None)
            if isinstance(name, ast.Name) and isinstance(value, ast.expr):
                found.append((name.id, value))
    return found


def _bindings(module: _Module, scope: ast.AST) -> _Bindings:
    """How each name of a scope is bound, in source order. `declared` marks parameters, imports, definitions and global names."""
    found: _Bindings = {}
    if isinstance(scope, _FUNCTIONS):
        for parameter in _parameters(scope):
            found.setdefault(parameter.arg, []).append(("declared", parameter))
    for node in _scope_nodes(scope):
        names: list[str] = []
        kind: _Binding = "declared"
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.asname or alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names = node.names
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name is not None:
            names, kind = [node.name], "other"
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            parent: ast.AST | None = module.parents.get(node)
            if any(isinstance(ancestor, ast.comprehension) for ancestor in _around_target(module, node)):
                continue
            names = [node.id]
            kind = "plain" if isinstance(parent, ast.Assign) else "typed" if isinstance(parent, ast.AnnAssign) else "other"
        for name in names:
            found.setdefault(name, []).append((kind, node))
    return found


def _around_target(module: _Module, node: ast.AST) -> Iterator[ast.AST]:
    """The tuples a target stands in, and what holds them."""
    for ancestor in module.ancestors(node):
        yield ancestor
        if not isinstance(ancestor, (ast.Tuple, ast.List, ast.Starred)):
            return


def _own_names(cls: ast.ClassDef) -> set[str]:
    """Every name a class sets on itself or its instances."""
    stored: set[str] = {
        node.attr for node in _depth_first(cls) if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
    }
    return stored | {name for statement in cls.body for name in _statement_names(statement)}


def _statement_names(statement: ast.stmt) -> list[str]:
    """The names a class-level statement defines."""
    if isinstance(statement, _FUNCTIONS):
        return [statement.name]
    return [target.id for target in _targets(statement) if isinstance(target, ast.Name)]


def _inherited_names(module: _Module, cls: ast.ClassDef, seen: frozenset[str] = frozenset()) -> set[str] | None:
    """The names a class inherits, or None when a base is defined elsewhere and could declare anything."""
    names: set[str] = set()
    if cls.keywords or cls.name in seen:
        return None
    for base in cls.bases:
        origin: str = module.origin(base.value if isinstance(base, ast.Subscript) else base)
        native: object = getattr(builtins, origin, None)
        if origin in _PLAIN_BASES:
            continue
        if origin in module.classes:
            above: set[str] | None = _inherited_names(module, module.classes[origin], seen | {cls.name})
            if above is None:
                return None
            names |= above | _own_names(module.classes[origin])
        elif isinstance(native, type) and issubclass(native, BaseException):
            names.update(dir(native))
        else:
            return None
    return names


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """PY001: types on parameters, results and fields."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for function in module.all_functions():
        parameters: list[ast.arg] = _parameters(function)
        owner: ast.AST = module.scope_of(function)
        if parameters and parameters[0].arg in ("self", "cls", "mcs", "metacls") and isinstance(owner, ast.ClassDef):
            if function.name == "__init__":
                yield from _untyped_fields(module, owner, function, parameters[0].arg)
            parameters = parameters[1:]
        untyped: list[ast.arg] = [parameter for parameter in parameters if parameter.annotation is None]
        if untyped:
            yield Hit("PY001", untyped[0].lineno, f"write the type of {', '.join(parameter.arg for parameter in untyped)}")
        if function.returns is None:
            yield Hit("PY001", function.lineno, f"write the result of {function.name}, -> None when there is none")


def _untyped_fields(module: _Module, owner: ast.ClassDef, function: _Function, self_name: str) -> Iterator[Hit]:
    """The fields __init__ sets that neither it, the class body nor a base declares."""
    inherited: set[str] | None = _inherited_names(module, owner)
    if inherited is None:
        return
    declared: set[str] = inherited | {name for statement in owner.body for name in _statement_names(statement)}
    declared.update(
        node.target.attr
        for node in _depth_first(owner)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute)
    )
    for node in _scope_nodes(function):
        for target in node.targets if isinstance(node, ast.Assign) else []:
            if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name) or target.value.id != self_name:
                continue
            if target.attr not in declared:
                declared.add(target.attr)
                yield Hit("PY001", target.lineno, f"write the type: {self_name}.{target.attr}: T")


def _is_stable_constant(module: _Module, name: str, bound: Sequence[tuple[_Binding, ast.AST]]) -> bool:
    """Whether a module name in capitals is bound exactly once, so Final can hold."""
    if not UPPER.match(name) or len(bound) != 1 or bound[0][0] not in ("plain", "typed"):
        return False
    if any(isinstance(ancestor, (ast.For, ast.While)) for ancestor in module.ancestors(bound[0][1])):
        return False
    return not any(name in node.names for node in module.of(ast.Global))


def _is_settled(module: _Module, statement: ast.AST | None) -> bool:
    """Whether an annotation already says Final, in any form, or names a type alias."""
    if not isinstance(statement, ast.AnnAssign):
        return False
    node: ast.expr = _unquoted(statement.annotation)
    return module.typing_name(node.value if isinstance(node, ast.Subscript) else node) in ("Final", "TypeAlias")


def _wraps_member(module: _Module, value: ast.expr, bindings: _Bindings) -> bool:
    """Whether a class-level value renames or wraps a method, as in `add = append` or `size = property(get_size)`."""
    if isinstance(value, ast.Call):
        return module.called(value) in ("property", "staticmethod", "classmethod", "functools.partialmethod")
    return isinstance(value, ast.Name) and value.id in bindings


def check_bindings(source: Source, _project: Project) -> Iterator[Hit]:
    """PY001 and PY003: a type on each first binding, and Final on module constants."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for scope in (module.tree, *module.all_functions(), *module.of(ast.ClassDef)):
        inherited: set[str] | None = _inherited_names(module, scope) if isinstance(scope, ast.ClassDef) else set()
        if inherited is None:
            continue
        bindings: _Bindings = _bindings(module, scope)
        is_module: bool = scope is module.tree
        for name, bound in bindings.items():
            kind, node = bound[0]
            statement: ast.AST | None = module.parents.get(node)
            value: ast.expr | None = _value_of(statement)
            if name == "_" or _is_dunder(name) or name in inherited or value is None or not isinstance(node, ast.Name):
                continue
            if module.called(value) in _TYPE_FACTORIES:
                continue
            is_alias: bool = _is_alias_value(module, value)
            if is_module and _is_stable_constant(module, name, bound) and not (kind == "plain" and is_alias):
                if not _is_settled(module, statement):
                    yield Hit("PY003", node.lineno, f"write {name}: Final[T], since nothing rebinds it")
                continue
            if kind != "plain" or any(other in ("typed", "declared") for other, _ in bound):
                continue
            if isinstance(scope, ast.ClassDef) and _wraps_member(module, value, bindings):
                continue
            if not is_alias:
                yield Hit("PY001", node.lineno, f"write the type: {name}: T")
            # Unions belong to PY007 and renamed scalars to PY010. Inside a function no annotation fits a type object.
            elif is_module and not _is_union(module, value) and module.origin(value) not in _SCALARS:
                yield Hit("PY001", node.lineno, f"write {name}: TypeAlias = ...")


def _annotations(module: _Module) -> Iterator[ast.expr]:
    """Every annotation in a file, and the right side of every type alias."""
    for function in module.all_functions():
        forwarded: set[str] = _forwarded_names(module, function)
        for parameter in _parameters(function):
            if parameter.annotation is not None and parameter.arg not in forwarded:
                yield parameter.annotation
        if function.returns is not None:
            yield function.returns
    for declared in module.of(ast.AnnAssign):
        yield declared.annotation
        if module.typing_name(declared.annotation) == "TypeAlias" and declared.value is not None:
            yield declared.value
    for assigned in module.of(ast.Assign):
        if _is_alias_value(module, assigned.value):
            yield assigned.value
    for _, value in _type_statements(module):
        yield value


def _forwarded_names(module: _Module, function: _Function) -> set[str]:
    """The *args and **kwargs typed Any that a function hands on whole. No plainer type fits what another signature decides."""
    extra: set[str] = {
        parameter.arg
        for parameter in (function.args.vararg, function.args.kwarg)
        if parameter is not None and module.typing_name(parameter.annotation) == "Any"
    }
    if not extra:
        return extra
    passed: list[ast.expr] = [item.value for item in _depth_first(function) if isinstance(item, ast.Starred)]
    passed += [item.value for item in _depth_first(function) if isinstance(item, ast.keyword) and item.arg is None]
    return extra & {item.id for item in passed if isinstance(item, ast.Name)}


def check_annotations(source: Source, _project: Project) -> Iterator[Hit]:
    """PY003, PY011 and PY016: no bare Final, no Any, and callables that show their signature."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for annotation in _annotations(module):
        for part in _type_parts(module, annotation):
            name: str = module.typing_name(part)
            if name == "Final":
                yield Hit("PY003", part.lineno, "write what is stable: Final[T], not Final alone")
            elif name == "Callable":
                yield Hit("PY016", part.lineno, "write the signature: Callable[[A], R]")
            elif name == "Any":
                yield Hit("PY011", part.lineno, "write the type you mean instead of Any, or object for input nothing has checked")
            elif _is_open_callable(module, part):
                yield Hit("PY016", part.lineno, "write the parameters and the result instead of Callable[..., Any]")


def check_decoded(source: Source, _project: Project) -> Iterator[Hit]:
    """PY011: decoded input is object until something inspects it. Tests decode their own fixtures."""
    module: _Module | None = _parse(source.text)
    if module is None or _is_test(source):
        return
    for call in module.of(ast.Call):
        name: str = module.origin(call.func)
        if name not in _DECODERS and name not in _TOML_DECODERS:
            continue
        parent: ast.AST | None = module.parents.get(call)
        claimed: ast.expr | None = None
        if isinstance(parent, ast.AnnAssign):
            claimed = parent.annotation
        elif isinstance(parent, ast.Call) and module.typing_name(parent.func) == "cast" and len(parent.args) == 2:
            claimed = parent.args[0]
        elif isinstance(parent, ast.Return):
            function: ast.AST = module.scope_of(parent)
            claimed = function.returns if isinstance(function, _FUNCTIONS) else None
        if claimed is None or any(module.typing_name(part) == "Any" for part in _type_parts(module, claimed)):
            continue
        text: str = ast.unparse(_unquoted(claimed))
        # A TOML document is always a table, and a named JSON value model is a truthful raw type.
        is_truthful: bool = text == "object" or "json" in text.lower() or (name in _TOML_DECODERS and text == "dict[str, object]")
        if not is_truthful:
            yield Hit("PY011", call.lineno, f"take the result of {name} as object and check it before calling it {text}")


def _mutable_type(module: _Module, annotation: ast.expr) -> str | None:
    """The list, dict or set a field holds, looking through a union with None."""
    return next((name.rsplit(".", 1)[-1].lower() for name in _type_origins(module, annotation) if name in _MUTABLE), None)


def check_snapshots(source: Source, project: Project) -> Iterator[Hit]:
    """PY004: a frozen record holds immutable fields, and a record nothing changes is frozen."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    replacements: dict[str, str] = {"list": "tuple[T, ...]", "set": "frozenset[T]", "dict": "Mapping[K, V] over its own copy"}
    for cls in module.of(ast.ClassDef):
        decorator: ast.expr | None = next(
            (item for item in cls.decorator_list if module.origin(getattr(item, "func", item)) == "dataclasses.dataclass"), None
        )
        if decorator is None:
            continue
        frozen: ast.expr | None = _keyword(decorator, "frozen") if isinstance(decorator, ast.Call) else None
        names: set[str] = set()
        kinds: dict[str, tuple[int, str]] = {}
        for field in cls.body:
            if not isinstance(field, ast.AnnAssign) or not isinstance(field.target, ast.Name):
                continue
            names.add(field.target.id)
            kind: str | None = _mutable_type(module, field.annotation)
            if kind is not None:
                kinds[field.target.id] = (field.lineno, kind)
        if _is_constant(frozen, True):
            for name, (line, held) in kinds.items():
                if not name.startswith("_"):
                    yield Hit("PY004", line, f"a frozen record still shares its {held}; make {name} a {replacements[held]}")
        elif (frozen is None or _is_constant(frozen, False)) and names and not kinds and not cls.bases:
            if not names & project.fact("python_assigned"):
                yield Hit(
                    "PY004",
                    cls.lineno,
                    f"nothing here changes {cls.name}; freeze it unless it is meant to change",
                    is_review=True,
                )


def check_aliases(source: Source, project: Project) -> Iterator[Hit]:
    """PY007 and PY010: unions are declared aliases, and no name only renames a scalar."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    aliases: list[tuple[str, ast.expr]] = _type_statements(module)
    for node in module.of(ast.Assign):
        target: ast.expr = node.targets[0]
        if len(node.targets) != 1 or not isinstance(target, ast.Name) or module.scope_of(node) is not module.tree:
            continue
        aliases.append((target.id, node.value))
        if _is_union(module, node.value):
            yield Hit("PY007", node.lineno, f"declare the union: {target.id}: TypeAlias = ...")
        if module.called(node.value) in ("typing.NewType", "typing_extensions.NewType"):
            builders: frozenset[str] = project.fact("python_results")
            if target.id not in builders and not module.has_reason(node.lineno):
                yield Hit(
                    "PY010",
                    node.lineno,
                    f"NewType checks nothing; return {target.id} from a function that does, or use the plain type",
                )
    for declared in module.of(ast.AnnAssign):
        if (
            isinstance(declared.target, ast.Name)
            and declared.value is not None
            and module.typing_name(declared.annotation) == "TypeAlias"
        ):
            aliases.append((declared.target.id, declared.value))
    for name, value in aliases:
        scalar: str = module.origin(value)
        if scalar in _SCALARS and PASCAL.match(name) and not module.has_reason(value.lineno):
            yield Hit(
                "PY010", value.lineno, f"{name} only renames {scalar}; use {scalar}, or say in a comment what values it allows"
            )


def _case_classes(pattern: ast.pattern) -> list[str]:
    """The classes a case matches at its top level."""
    if isinstance(pattern, ast.MatchClass):
        return [pattern.cls.id if isinstance(pattern.cls, ast.Name) else ""]
    if isinstance(pattern, ast.MatchOr):
        return [name for item in pattern.patterns for name in _case_classes(item)]
    return _case_classes(pattern.pattern) if isinstance(pattern, ast.MatchAs) and pattern.pattern is not None else []


def _matches_anything(pattern: ast.pattern) -> bool:
    """Whether a case takes every value: `case _`, `case other` or `case _ as other`."""
    return isinstance(pattern, ast.MatchAs) and (pattern.pattern is None or _matches_anything(pattern.pattern))


def _stops(module: _Module, statements: Sequence[ast.stmt]) -> bool:
    """Whether a block raises, ends the program or hands the value to assert_never."""
    return any(
        isinstance(node, ast.Raise)
        or module.called(node).rsplit(".", 1)[-1] in ("assert_never", "exit", "_exit", "abort", "fail")
        for statement in statements
        for node in _depth_first(statement)
    )


def _after(module: _Module, statement: ast.stmt) -> list[ast.stmt]:
    """The statements that follow one in its own block."""
    parent: ast.AST | None = module.parents.get(statement)
    for name in ("body", "orelse", "finalbody"):
        block: object = getattr(parent, name, None)
        if isinstance(block, list) and statement in block:
            return block[block.index(statement) + 1 :]
    return []


def check_matches(source: Source, project: Project) -> Iterator[Hit]:
    """PY008: a match over our own classes ends in assert_never."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for match in module.of(ast.Match):
        matched: set[str] = {name for case in match.cases for name in _case_classes(case.pattern)}
        if len(matched) < 2 or not matched <= project.fact("python_classes"):
            continue
        last: ast.match_case = match.cases[-1]
        is_open: bool = last.guard is None and _matches_anything(last.pattern)
        if not is_open and not _stops(module, _after(module, match)):
            yield Hit("PY008", match.lineno, "end with assert_never on the matched value, so a new case fails the type check")
        elif is_open and not _stops(module, last.body):
            message: str = "confirm this match is partial on purpose; assert_never would catch a new case"
            yield Hit("PY008", last.pattern.lineno, message, is_review=True)


def _caught(module: _Module, handler: ast.ExceptHandler) -> set[str]:
    kinds: list[ast.expr] = (
        list(handler.type.elts) if isinstance(handler.type, ast.Tuple) else [handler.type] if handler.type else []
    )
    return {module.origin(kind) for kind in kinds}


def _is_empty_value(node: ast.expr | None) -> bool:
    """Whether a returned value says nothing: None, False, an empty text or an empty collection."""
    if node is None:
        return True
    if isinstance(node, ast.Constant):
        return node.value is None or node.value is False or node.value in ("", b"")
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return not node.elts
    if isinstance(node, ast.Dict):
        return not node.keys
    is_type_call: bool = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _BUILTIN_TYPES
    return is_type_call and isinstance(node, ast.Call) and not node.args and not node.keywords


def _hides_failure(body: Sequence[ast.stmt]) -> bool:
    return all(
        isinstance(statement, ast.Pass)
        or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        or (isinstance(statement, ast.Return) and _is_empty_value(statement.value))
        for statement in body
    )


def check_failures(source: Source, _project: Project) -> Iterator[Hit]:
    """PY013: failures stay visible and keep their cause."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for handler in module.of(ast.ExceptHandler):
        if "Exception" not in _caught(module, handler) or not _hides_failure(handler.body):
            continue
        function: ast.AST = module.scope_of(handler)
        name: str = function.name.lstrip("_") if isinstance(function, _FUNCTIONS) else ""
        if re.match(r"(?:is|has|can|supports)_", name) and isinstance(handler.body[-1], ast.Return):
            yield Hit("PY013", handler.lineno, f"confirm every failure in here means no for {name}", is_review=True)
        elif any(
            _says_why(module.comments.get(line, "")) for line in range(handler.lineno, (handler.end_lineno or handler.lineno) + 1)
        ):
            yield Hit("PY013", handler.lineno, "confirm the comment covers every failure this hides", is_review=True)
        else:
            yield Hit(
                "PY013", handler.lineno, "catch the exceptions you expect here and let the rest through, or report the failure"
            )
    for call in module.of(ast.Call):
        if module.origin(call.func) == "contextlib.suppress" and "Exception" in {
            module.origin(argument) for argument in call.args
        }:
            yield Hit("PY013", call.lineno, "suppress only the exceptions you expect here")
    for statement in module.of(ast.Raise):
        yield from _lost_cause(module, statement)


def _lost_cause(module: _Module, statement: ast.Raise) -> Iterator[Hit]:
    """A new exception raised in an except block without the one that caused it."""
    if statement.cause is not None or statement.exc is None:
        return
    raised: ast.expr = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
    name: str = raised.attr if isinstance(raised, ast.Attribute) else raised.id if isinstance(raised, ast.Name) else ""
    # SystemExit and the Exit classes of command-line libraries end the program; they translate nothing.
    if not PASCAL.match(name) or name.endswith("Exit") or name == "KeyboardInterrupt":
        return
    for ancestor in module.ancestors(statement):
        if isinstance(ancestor, (*_FUNCTIONS, ast.Lambda, ast.ClassDef)):
            return
        if isinstance(ancestor, ast.ExceptHandler):
            yield Hit("PY013", statement.lineno, f"keep the cause: raise {name}(...) from {ancestor.name or 'error'}")
            return


def check_result_names(source: Source, _project: Project) -> Iterator[Hit]:
    """PY013: is_ functions answer yes or no, and parse_ functions return the value or raise."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for function in module.all_functions():
        if function.returns is None:
            continue
        name: str = function.name.lstrip("_")
        results: list[ast.expr] = _alternatives(module, function.returns)
        origins: list[str] = _type_origins(module, function.returns)
        is_builtin: bool = all(
            _is_constant(result, None) or origin in _BUILTIN_TYPES for result, origin in zip(results, origins, strict=True)
        )
        if name.startswith("is_") and is_builtin and "bool" not in origins:
            yield Hit("PY013", function.lineno, f"{function.name} asks a question; return bool, or rename it")
        elif name.startswith("parse_") and len(results) > 1 and any(_is_constant(result, None) for result in results):
            yield Hit("PY013", function.lineno, f"{function.name} must return the value or raise; None hides why it failed")


def check_cancellation(source: Source, _project: Project) -> Iterator[Hit]:
    """PY024: cancellation and exit requests pass through."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for handler in module.of(ast.ExceptHandler):
        caught: set[str] = _caught(module, handler) & _BROAD
        if (handler.type is not None and not caught) or _stops(module, handler.body):
            continue
        if handler.type is None:
            yield Hit("PY024", handler.lineno, "name the exceptions you expect; a bare except also stops cancellation and Ctrl+C")
        elif "BaseException" not in caught and _cancels(module, handler):
            continue
        elif handler.name is not None and any(
            isinstance(node, ast.Name) and node.id == handler.name for node in _depth_first(handler)
        ):
            yield Hit(
                "PY024",
                handler.lineno,
                "confirm this boundary owns termination, or raise again after the cleanup",
                is_review=True,
            )
        else:
            yield Hit("PY024", handler.lineno, "raise again after the cleanup, so cancellation and exit requests pass through")
    for call in module.of(ast.Call):
        if module.origin(call.func) != "contextlib.suppress":
            continue
        suppressed: set[str] = {module.origin(argument) for argument in call.args} & _BROAD
        if "BaseException" in suppressed or (suppressed and not _cancels(module, call)):
            yield Hit("PY024", call.lineno, "do not suppress cancellation; clean up in finally instead")


def _cancels(module: _Module, node: ast.AST) -> bool:
    """Whether the function around a node cancels a task itself, so its CancelledError is the expected answer."""
    return any(
        isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "cancel"
        for call in _depth_first(module.scope_of(node))
    )


def check_asserts(source: Source, _project: Project) -> Iterator[Hit]:
    """PY014: assert is not validation."""
    module: _Module | None = _parse(source.text)
    if module is None or _is_test(source):
        return
    for statement in module.of(ast.Assert):
        yield Hit("PY014", statement.lineno, "confirm this states an internal fact; python -O removes it", is_review=True)


def check_owners(source: Source, _project: Project) -> Iterator[Hit]:
    """PY015: functions before classes that hold nothing."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for cls in module.of(ast.ClassDef):
        vague: str | None = vague_owner(cls.name)
        methods: list[_Function] = [item for item in cls.body if isinstance(item, _FUNCTIONS)]
        has_fields: bool = any(not isinstance(item, (*_FUNCTIONS, ast.Pass)) and not _is_docstring(item) for item in cls.body)
        is_framework: bool = (
            bool(cls.bases or cls.keywords or cls.decorator_list) or _is_test(source) or cls.name.startswith("Test")
        )
        is_used: bool = any(_is_dunder(method.name) or _uses_receiver(module, method) for method in methods)
        if methods and not (has_fields or is_framework or is_used):
            if all({"staticmethod", "classmethod"}.intersection(_decorators(module, method)) for method in methods):
                yield Hit("PY015", cls.lineno, f"{cls.name} holds nothing; write its methods as functions in the module")
            else:
                message: str = f"{cls.name} holds nothing; confirm it stands in for a protocol, or write functions"
                yield Hit("PY015", cls.lineno, message, is_review=True)
        elif vague is not None:
            yield Hit("PY015", cls.lineno, vague, is_review=True)


def _is_docstring(statement: ast.stmt) -> bool:
    return isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)


def _uses_receiver(module: _Module, method: _Function) -> bool:
    """Whether a method reads its self or cls."""
    parameters: list[ast.arg] = _parameters(method)
    if "staticmethod" in _decorators(module, method) or not parameters:
        return False
    return any(isinstance(node, ast.Name) and node.id in (parameters[0].arg, "super") for node in _depth_first(method))


def check_generics(source: Source, _project: Project) -> Iterator[Hit]:
    """PY018: a type parameter relates at least two places."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    shared: set[str] = {
        target.id
        for node in module.of(ast.Assign)
        if module.called(node.value) in ("typing.TypeVar", "typing_extensions.TypeVar")
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for function in module.all_functions():
        own: set[str] = {
            str(getattr(item, "name", "")) for item in getattr(function, "type_params", []) if type(item).__name__ == "TypeVar"
        }
        annotations: list[ast.expr] = [item.annotation for item in _parameters(function) if item.annotation is not None]
        annotations += [function.returns] if function.returns is not None else []
        used: list[str] = [part.id for item in annotations for part in _type_parts(module, item) if isinstance(part, ast.Name)]
        # list[T] may need its T, because a list of a subclass is not a list of the base. A bare T never does.
        bare: set[str] = {name for item in annotations for name in _type_origins(module, item)}
        for name in sorted((own | shared) & bare):
            if used.count(name) == 1 and name not in _generic_names(module, function):
                yield Hit(
                    "PY018",
                    function.lineno,
                    f"{name} appears once in {function.name} and relates nothing; write its bound or object",
                )


def _generic_names(module: _Module, function: _Function) -> set[str]:
    """The names in a function's body and in the classes and functions around it, where a type parameter may be used again."""
    places: list[ast.AST] = list(function.body)
    for ancestor in module.ancestors(function):
        if isinstance(ancestor, ast.ClassDef):
            places.extend(ancestor.bases)
        elif isinstance(ancestor, _FUNCTIONS):
            places.append(ancestor.args)
    return {node.id for place in places for node in _depth_first(place) if isinstance(node, ast.Name)}


def _own_collections(module: _Module, cls: ast.ClassDef) -> dict[str, str]:
    """The private fields of a class that hold a list, dict or set."""
    literals: dict[type[object], str] = {
        ast.List: "list",
        ast.ListComp: "list",
        ast.Dict: "dict",
        ast.DictComp: "dict",
        ast.Set: "set",
    }
    kinds: dict[str, str] = {}
    for node in _depth_first(cls):
        value: ast.expr | None = _value_of(node)
        kind: str | None = (
            _mutable_type(module, node.annotation) if isinstance(node, ast.AnnAssign) else literals.get(type(value))
        )
        for target in _targets(node):
            is_field: bool = isinstance(target, ast.Attribute) or node in cls.body
            name: str = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else ""
            if kind is not None and is_field and name.startswith("_"):
                kinds.setdefault(name, kind)
    return kinds


def check_shared_state(source: Source, _project: Project) -> Iterator[Hit]:
    """PY019: an owner does not hand out its own collection."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    copies: dict[str, str] = {"list": "a tuple", "set": "a frozenset", "dict": "a copy or a Mapping"}
    for cls in module.of(ast.ClassDef):
        kinds: dict[str, str] = _own_collections(module, cls)
        for method in cls.body if kinds else []:
            if not isinstance(method, _FUNCTIONS) or method.name.startswith("_"):
                continue
            # A read-only interface in the result keeps the type checker between the caller and the collection.
            if method.returns is not None and _mutable_type(module, method.returns) is None:
                continue
            for node in _scope_nodes(method):
                if not isinstance(node, ast.Return) or not isinstance(node.value, ast.Attribute):
                    continue
                value: ast.Attribute = node.value
                if isinstance(value.value, ast.Name) and value.value.id == "self" and value.attr in kinds:
                    yield Hit(
                        "PY019",
                        node.lineno,
                        f"{method.name} lets callers change {value.attr}; return {copies[kinds[value.attr]]}",
                    )


def _runs_on_import(module: _Module, node: ast.AST) -> bool:
    """Whether a node runs when the module is imported: outside functions and outside the __name__ guard."""
    return not any(
        isinstance(ancestor, (*_FUNCTIONS, ast.Lambda))
        or (
            isinstance(ancestor, ast.If)
            and any(isinstance(item, ast.Name) and item.id == "__name__" for item in ast.walk(ancestor.test))
        )
        for ancestor in module.ancestors(node)
    )


def check_environment(source: Source, _project: Project) -> Iterator[Hit]:
    """PY020: a constructor receives its settings instead of reading the environment."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for node in (*module.of(ast.Attribute), *module.of(ast.Name)):
        if module.origin(node) not in ("os.environ", "os.getenv"):
            continue
        function: ast.AST = module.scope_of(node)
        parent: ast.AST | None = module.parents.get(node)
        # The whole environment, copied for a child process, is not a hidden setting.
        is_setting: bool = (isinstance(parent, ast.Subscript) and isinstance(parent.ctx, ast.Load)) or (
            isinstance(parent, ast.Attribute) and parent.attr == "get"
        )
        if not isinstance(function, _FUNCTIONS) or function.name != "__init__":
            continue
        if not is_setting and module.origin(node) != "os.getenv":
            continue
        owner: ast.AST = module.scope_of(function)
        # An object that exists to read the settings is the boundary itself.
        if isinstance(owner, ast.ClassDef) and not re.search(r"(?:Settings|Config|Configuration|Environment|Env)$", owner.name):
            yield Hit(
                "PY020", node.lineno, f"pass this value to {owner.name}; read the environment where the program is put together"
            )


def check_imports_run_nothing(source: Source, _project: Project) -> Iterator[Hit]:
    """PY021: importing a module does not run the program."""
    module: _Module | None = _parse(source.text)
    if module is None or source.name == "__main__.py":
        return
    starts: set[ast.AST] = set()
    for call in module.of(ast.Call):
        name: str = module.origin(call.func)
        method: str = call.func.attr if isinstance(call.func, ast.Attribute) else ""
        is_main: bool = name == "main" or name.endswith(".main")
        is_work: bool = (
            name in _NETWORK or name in _PROCESSES or name == "asyncio.run" or method in ("parse_args", "parse_known_args")
        )
        if not (is_main or is_work) or not _runs_on_import(module, call) or starts.intersection(module.ancestors(call)):
            continue
        starts.add(call)
        what: str = "main" if is_main else name or method
        yield Hit("PY021", call.lineno, f'importing this file runs {what}; call it from main() under if __name__ == "__main__":')


def check_async(source: Source, _project: Project) -> Iterator[Hit]:
    """PY022 and PY023: async results, blocking calls and task handles."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for function in module.of(ast.AsyncFunctionDef):
        result: ast.expr | None = _unquoted(function.returns) if function.returns is not None else None
        wrapper: str = module.typing_name(result.value if isinstance(result, ast.Subscript) else result)
        if wrapper in ("Awaitable", "Coroutine"):
            yield Hit("PY022", function.lineno, f"write what {function.name} returns once awaited, without {wrapper}")
    blocking: frozenset[str] = _NETWORK | _PROCESSES | {"time.sleep", "asyncio.run"}
    for call in module.of(ast.Call):
        name: str = module.origin(call.func)
        if name in blocking and isinstance(module.scope_of(call), ast.AsyncFunctionDef):
            advice: str = "await the coroutine" if name == "asyncio.run" else "await its async form or asyncio.to_thread"
            yield Hit("PY022", call.lineno, f"{name} blocks the event loop; {advice}")
        if isinstance(module.parents.get(call), ast.Expr) and _starts_loose_task(module, call):
            yield Hit("PY023", call.lineno, "keep the task and await it, or start it in a TaskGroup")


def _starts_loose_task(module: _Module, call: ast.Call) -> bool:
    """Whether a call starts a task nobody owns. A task group owns the tasks it creates."""
    if module.origin(call.func) in ("asyncio.create_task", "asyncio.ensure_future"):
        return True
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "create_task":
        return False
    loop: ast.expr = call.func.value
    return module.called(loop) in ("asyncio.get_running_loop", "asyncio.get_event_loop") or (
        isinstance(loop, ast.Name) and loop.id == "loop"
    )


def check_resources(source: Source, _project: Project) -> Iterator[Hit]:
    """PY025: files close in a with block, and nothing waits for the garbage collector."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for call in module.of(ast.Call):
        if module.origin(call.func) in _OPENERS and "open" not in module.functions and _is_left_open(module, call):
            yield Hit("PY025", call.lineno, "open the file in a with block")
    for cls in module.of(ast.ClassDef):
        methods: dict[str, int] = {item.name: item.lineno for item in cls.body if isinstance(item, _FUNCTIONS)}
        if "__del__" in methods and not cls.bases and not _CLOSERS.intersection(methods):
            yield Hit("PY025", methods["__del__"], f"give {cls.name} a close method or a context manager; __del__ may never run")


def _is_left_open(module: _Module, call: ast.Call) -> bool:
    """Whether an opened file has no with block, no owner and no close in a finally."""
    if any(isinstance(ancestor, ast.withitem) for ancestor in module.ancestors(call)):
        return False
    parent: ast.AST | None = module.parents.get(call)
    if isinstance(parent, ast.Call) and call in parent.args:
        reader: str = parent.func.attr if isinstance(parent.func, ast.Attribute) else getattr(parent.func, "id", "")
        return reader in _READERS
    if isinstance(parent, (ast.Attribute, ast.For, ast.comprehension, ast.Expr)):
        return True
    target: ast.expr | None = _single_target(parent)
    if not isinstance(target, ast.Name):
        return False
    scope: ast.AST = module.scope_of(call)
    if any(isinstance(node, (ast.Global, ast.Nonlocal)) and target.id in node.names for node in _scope_nodes(scope)):
        return False
    # Only reading from the name, or closing it outside a finally, leaves the file without an owner.
    for node in _depth_first(scope):
        if isinstance(node, ast.Name) and node.id == target.id and isinstance(node.ctx, ast.Load):
            user: ast.AST | None = module.parents.get(node)
            if not isinstance(user, (ast.Attribute, ast.For, ast.comprehension)) or _is_in_finally(module, node):
                return False
    return True


def _is_in_finally(module: _Module, node: ast.AST) -> bool:
    child: ast.AST = node
    for ancestor in module.ancestors(node):
        if isinstance(ancestor, ast.Try) and child in ancestor.finalbody:
            return True
        child = ancestor
    return False


def check_clocks(source: Source, _project: Project) -> Iterator[Hit]:
    """PY026: aware timestamps, and a monotonic clock for elapsed time."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    naive: dict[str, int] = {"now": 0, "today": 0, "fromtimestamp": 1}
    uses_wall_clock: bool = False
    for call in module.of(ast.Call):
        name: str = module.origin(call.func)
        uses_wall_clock = uses_wall_clock or name == "time.time"
        parent: ast.AST | None = module.parents.get(call)
        if not name.startswith("datetime.datetime.") or (isinstance(parent, ast.Attribute) and parent.attr == "astimezone"):
            continue
        method: str = name.removeprefix("datetime.datetime.")
        if method in ("utcnow", "utcfromtimestamp"):
            yield Hit("PY026", call.lineno, f"{method} drops the zone; use {method.removeprefix('utc')} with timezone.utc")
        elif naive.get(method) == len(call.args) and not call.keywords:
            yield Hit("PY026", call.lineno, f"give {method} a time zone, or call astimezone() on the result")
    message: str = "measure elapsed time with time.monotonic(); the wall clock can jump"
    for operation in module.of(ast.BinOp) if uses_wall_clock else ():
        if isinstance(operation.op, ast.Sub) and _is_stamp(module, operation.left) and _is_stamp(module, operation.right):
            yield Hit("PY026", operation.lineno, message)


def _is_stamp(module: _Module, node: ast.expr) -> bool:
    """Whether a value is time.time(), or a name or field of self that is only ever set from it."""
    if module.called(node) == "time.time":
        return True
    is_field: bool = isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
    if not is_field and not isinstance(node, ast.Name):
        return False
    key: str = ast.unparse(node)
    values: list[ast.expr] = []
    for statement in _depth_first(module.tree if is_field else module.scope_of(node)):
        value: ast.expr | None = _value_of(statement)
        # A zero or None only marks that the clock has not started.
        is_unset: bool = isinstance(value, ast.Constant) and not value.value
        if value is not None and not is_unset and any(ast.unparse(target) == key for target in _targets(statement)):
            values.append(value)
    return bool(values) and all(module.called(value) == "time.time" for value in values)


def check_comprehensions(source: Source, _project: Project) -> Iterator[Hit]:
    """PY027: a comprehension builds something."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for statement in module.of(ast.Expr):
        if isinstance(statement.value, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            yield Hit("PY027", statement.lineno, "write a for loop; this comprehension throws its result away")


def check_boundaries(source: Source, _project: Project) -> Iterator[Hit]:
    """PY028 and PY029: paths, subprocesses, text encoding and unsafe loaders."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for call in module.of(ast.Call):
        name: str = module.origin(call.func)
        if name in _PATH_STRINGS:
            yield Hit("PY028", call.lineno, f"use pathlib.Path instead of {name}")
        elif name in ("os.system", "os.popen"):
            yield Hit("PY028", call.lineno, f"use subprocess.run with a list of arguments and check=True instead of {name}")
        elif name.startswith("subprocess."):
            yield from _process_problems(module, call, name)
        elif name in _LOADERS:
            yield Hit(
                "PY029", call.lineno, f"confirm {name} never reads input from outside; loading it runs code", is_review=True
            )
        elif _lacks_encoding(module, call, name):
            yield Hit("PY028", call.lineno, 'say the encoding of this text: encoding="utf-8"')


def _process_problems(module: _Module, call: ast.Call, name: str) -> Iterator[Hit]:
    if _is_constant(_keyword(call, "shell"), True):
        if call.args and isinstance(call.args[0], ast.Constant):
            yield Hit("PY028", call.lineno, "confirm this fixed command needs a shell", is_review=True)
        else:
            yield Hit("PY028", call.lineno, "pass the arguments as a list, without shell=True")
    if (
        name == "subprocess.run"
        and _keyword(call, "check") is None
        and not _has_unpacked_keywords(call)
        and _ignores_status(module, call)
    ):
        yield Hit("PY028", call.lineno, "nothing reads the exit status; pass check=True, or check=False when failure is fine")


def _ignores_status(module: _Module, call: ast.Call) -> bool:
    """Whether the result of subprocess.run is dropped, or used only for its output."""
    parent: ast.AST | None = module.parents.get(call)
    if isinstance(parent, ast.Expr):
        return True
    if isinstance(parent, ast.Attribute):
        return parent.attr in ("stdout", "stderr")
    target: ast.expr | None = _single_target(parent)
    if not isinstance(target, ast.Name):
        return False
    users: list[ast.AST | None] = [
        module.parents.get(node)
        for node in _depth_first(module.scope_of(call))
        if isinstance(node, ast.Name) and node.id == target.id and isinstance(node.ctx, ast.Load)
    ]
    return all(isinstance(user, ast.Attribute) and user.attr in ("stdout", "stderr", "args") for user in users)


def _lacks_encoding(module: _Module, call: ast.Call, name: str) -> bool:
    """Whether a call reads or writes text in whatever encoding the machine prefers."""
    if (
        _keyword(call, "encoding") is not None
        or _has_unpacked_keywords(call)
        or any(isinstance(item, ast.Starred) for item in call.args)
    ):
        return False
    method: str = call.func.attr if isinstance(call.func, ast.Attribute) and not name else ""
    if method in ("read_text", "write_text"):
        return len(call.args) == (0 if method == "read_text" else 1)
    is_path: bool = method == "open" and isinstance(call.func, ast.Attribute) and module.called(call.func.value) == "pathlib.Path"
    if not is_path and (name not in ("open", "io.open") or "open" in module.functions):
        return False
    position: int = 0 if is_path else 1
    if len(call.args) > position + 2:
        return False
    if _is_output_of_process(module, call):
        return False
    mode: ast.expr | None = _keyword(call, "mode") or (call.args[position] if len(call.args) > position else None)
    return mode is None or (isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" not in mode.value)


def _is_output_of_process(module: _Module, call: ast.Call) -> bool:
    """Whether a with block opens a file only to hand it to a child process, which writes bytes to it."""
    item: ast.AST | None = module.parents.get(call)
    if not isinstance(item, ast.withitem) or not isinstance(item.optional_vars, ast.Name):
        return False
    name: str = item.optional_vars.id
    users: list[ast.AST | None] = [
        module.parents.get(node)
        for node in _depth_first(module.parents[item])
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)
    ]
    return bool(users) and all(isinstance(user, ast.keyword) and user.arg in ("stdin", "stdout", "stderr") for user in users)


def check_files(source: Source, project: Project) -> Iterator[Hit]:
    """PY030 and PY031: file names, package names and folders."""
    folder: str = source.path.rpartition("/")[0]
    package: str = folder.rsplit("/", 1)[-1]
    # Migration tools start file names with a number.
    stem: str = re.sub(r"^\d+(?=\w)", "", source.name.removesuffix(".py"))
    if not SNAKE.match(stem) and re.search(r"[^0-9_]", stem):
        yield Hit("PY030", 1, f"name the file in snake_case, not {source.name}")
    if source.name == "__init__.py" and package and not SNAKE.match(package):
        yield Hit("PY030", 1, f"name the package in snake_case, not {package}")
    silo: str | None = silo_folder(source.path)
    if silo is not None:
        inside: list[str] = [item.path for item in project.sources if item.suffix == ".py" and item.path.startswith(f"{silo}/")]
        if source.path == min(inside):
            yield Hit("PY031", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)


def check_names(source: Source, _project: Project) -> Iterator[Hit]:
    """PY030: names and explicit imports."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    for statement in module.of(ast.ImportFrom):
        if any(alias.name == "*" for alias in statement.names):
            yield Hit(
                "PY030", statement.lineno, f"import the names you use from {'.' * statement.level}{statement.module or ''}, not *"
            )
    for cls in module.of(ast.ClassDef):
        # A ctypes class carries the name of the C type it mirrors.
        if not PASCAL.match(cls.name) and not any(module.origin(base).startswith("ctypes.") for base in cls.bases):
            yield Hit("PY030", cls.lineno, f"name {cls.name} in PascalCase")
        category: str | None = category_name(cls.name)
        if category is not None:
            yield Hit("PY030", cls.lineno, category)
        yield from _mangled_names(cls)
    for node in module.of(ast.AnnAssign):
        if (
            isinstance(node.target, ast.Name)
            and module.typing_name(node.annotation) == "TypeAlias"
            and not PASCAL.match(node.target.id)
        ):
            yield Hit("PY030", node.lineno, f"name the type {node.target.id} in PascalCase")
    for function in module.all_functions():
        owner: ast.AST = module.scope_of(function)
        # A base class or a decorator can dictate the names an override or a handler uses.
        is_dictated: bool = isinstance(owner, ast.ClassDef) and bool(owner.bases)
        if re.search(r"[A-Z]", function.name) and not is_dictated:
            yield Hit("PY030", function.lineno, f"name {function.name} in snake_case")
        for parameter in [] if is_dictated or function.decorator_list else _parameters(function):
            if _CAMEL_CASE.match(parameter.arg):
                yield Hit("PY030", parameter.lineno, f"name {parameter.arg} in snake_case")
    for scope in (module.tree, *module.all_functions()):
        for name, bound in _bindings(module, scope).items():
            kind, binding = bound[0]
            if kind != "declared" and _CAMEL_CASE.match(name):
                yield Hit("PY030", getattr(binding, "lineno", 1), f"name {name} in snake_case")


def _mangled_names(cls: ast.ClassDef) -> Iterator[Hit]:
    """Class members with two leading underscores, once each."""
    seen: set[str] = set()
    for node in _depth_first(cls):
        names: list[str] = _statement_names(node) if isinstance(node, ast.stmt) and node in cls.body else []
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            names = [node.attr]
        for name in names:
            if re.match(r"^__[a-zA-Z]", name) and not name.endswith("__") and name not in seen:
                seen.add(name)
                yield Hit("PY030", getattr(node, "lineno", cls.lineno), f"use one leading underscore: {name[1:]}")


def check_form(source: Source, _project: Project) -> Iterator[Hit]:
    """PY033: spaces, and a reason for every silenced check."""
    module: _Module | None = _parse(source.text)
    if module is None:
        return
    lines: list[str] = source.lines
    for number, line in enumerate(lines, 1):
        if re.match(r" *\t", line) and line.strip() and number not in module.text_lines:
            yield Hit("PY033", number, "indent with four spaces, not tabs")
    for number, comment in module.comments.items():
        if _WHOLE_FILE.search(comment):
            yield Hit("PY033", number, "silence the one line and its code, not the whole file")
            continue
        matches: list[re.Match[str]] = list(_SUPPRESSION.finditer(comment))
        if not matches or re.match(r"#\s*(?:flake8|ruff):", comment):
            continue
        above: str = module.comments.get(number - 1, "") if lines[number - 2].lstrip().startswith("#") else ""
        if any(match["type"] is None and match["noqa"] is None for match in matches):
            yield Hit("PY033", number, "name the code this silences, and say why")
        elif not _says_why(comment) and not _says_why(above):
            yield Hit("PY033", number, "say why this check is silenced, after the code")


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_bindings,
    check_annotations,
    check_decoded,
    check_snapshots,
    check_aliases,
    check_matches,
    check_failures,
    check_result_names,
    check_cancellation,
    check_asserts,
    check_owners,
    check_generics,
    check_shared_state,
    check_environment,
    check_imports_run_nothing,
    check_async,
    check_resources,
    check_clocks,
    check_comprehensions,
    check_boundaries,
    check_files,
    check_names,
    check_form,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    "python_assigned": _names_matching(_ASSIGNED),
    "python_classes": _names_matching(r"^[ \t]*class (\w+)"),
    "python_results": _names_matching(r"->\s*[\"']?(\w+)"),
}
