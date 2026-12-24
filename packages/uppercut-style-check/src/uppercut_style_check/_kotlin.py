"""Kotlin: rules K001 to K038."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Final

from ast_grep_py import SgNode

from ._model import (
    Check,
    Hit,
    NodeKey,
    Source,
    child_of_kind,
    children_of_kind,
    first_member_indent,
    has_comment_beside,
    has_token,
    line_of,
    nearest,
    node_key,
    walk,
)
from ._names import PASCAL, UPPER, category_name, silo_folder, vague_owner
from ._project import Project

_SCALAR: Final[re.Pattern[str]] = re.compile(r"^(?:String|CharSequence|Boolean|Char|U?(?:Int|Long|Short|Byte)|Float|Double)$")
_WRITABLE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Mutable(?:\w*State|StateFlow|SharedFlow|LiveData|List|Set|Map|Collection|LongList|IntList)"
    r"|(?:Array|Linked)List|(?:Linked)?Hash(?:Map|Set)|ArrayDeque|SnapshotState(?:List|Map|Set))$"
)
_WRITABLE_BUILDER: Final[re.Pattern[str]] = re.compile(
    r"^(?:Mutable(?:StateFlow|SharedFlow|LiveData)|mutable\w+Of|arrayListOf|(?:linked|hash)(?:Map|Set)Of)$"
)
_SCOPE_FUNCTIONS: Final[frozenset[str]] = frozenset({"let", "run", "also", "apply"})
_BROAD_FAILURES: Final[frozenset[str]] = frozenset({"Exception", "Throwable"})
_SUSPENDING: Final[frozenset[str]] = frozenset(
    {"delay", "withContext", "withTimeout", "withTimeoutOrNull", "awaitAll", "joinAll", "coroutineScope", "supervisorScope"}
)
# A failure inside one of these lambdas belongs to the work it starts, not to the code around the call.
_STARTERS: Final[frozenset[str]] = frozenset(
    {
        "launch",
        "async",
        "runBlocking",
        "flow",
        "callbackFlow",
        "channelFlow",
        "produce",
        "future",
        "LaunchedEffect",
        "execute",
        "submit",
        "post",
    }
)
_HANDLES_CANCELLATION: Final[re.Pattern[str]] = re.compile(r"[Cc]ancell|ensureActive|isActive|getOrThrow")
_ENTRY_POINT: Final[re.Pattern[str]] = re.compile(r"(?:Screen|Route|App|Root|Host|Home|Page|Preview)$")
# An acronym of two letters stays in capitals (IOStream); a longer one reads as a word (HttpSource).
_SHOUTED: Final[re.Pattern[str]] = re.compile(r"[A-Z]{4,}(?=[a-z])|[A-Z]{3,}(?=$|[0-9_])")
_MODIFIER: Final[re.Pattern[str]] = re.compile(
    r"^(?:public|private|internal|protected|sealed|data|abstract|open|inner|fun|annotation)$"
)


def _nodes(source: Source, *kinds: str) -> list[SgNode]:
    """Nodes of these kinds, without what the grammar misreads: `@A("x") internal interface B { }` parses as a call."""
    misread: list[tuple[int, int]] = [
        (node.range().start.index, node.range().end.index)
        for node in source.nodes("infix_expression")
        if _MODIFIER.match(re.split(r"\W", node.text(), maxsplit=1)[0])
    ]
    found: list[SgNode] = source.nodes(*kinds)
    if not misread:
        return found
    return [node for node in found if not any(start <= node.range().start.index < end for start, end in misread)]


def _name(node: SgNode) -> SgNode | None:
    return child_of_kind(node, "simple_identifier", "type_identifier")


def _modifiers(node: SgNode) -> frozenset[str]:
    """The keywords in front of a declaration, such as private and suspend."""
    modifiers: SgNode | None = child_of_kind(node, "modifiers")
    return frozenset(child.text() for child in (modifiers.children() if modifiers else []) if child.kind() != "annotation")


def _annotations(node: SgNode) -> frozenset[str]:
    """The names of the annotations on a declaration."""
    modifiers: SgNode | None = child_of_kind(node, "modifiers")
    names: list[re.Match[str] | None] = [
        re.match(r"@(?:\w+:)?([\w.]+)", child.text())
        for child in (modifiers.children() if modifiers else [])
        if child.kind() == "annotation"
    ]
    return frozenset(name[1].rsplit(".", 1)[-1] for name in names if name is not None)


def _type_name(node: SgNode) -> str | None:
    """The outermost type a declaration names: MutableList for `MutableList<String>?`."""
    written: SgNode | None = child_of_kind(node, "user_type", "nullable_type")
    if written is not None and written.kind() == "nullable_type":
        written = child_of_kind(written, "user_type")
    names: list[SgNode] = children_of_kind(written, "type_identifier") if written is not None else []
    return names[-1].text() if names else None


def _callee(call: SgNode) -> str | None:
    """The function a call names: launch for both `launch { }` and `scope.launch { }`."""
    target: SgNode | None = child_of_kind(call, "simple_identifier", "navigation_expression")
    if target is not None and target.kind() == "navigation_expression":
        suffixes: list[SgNode] = children_of_kind(target, "navigation_suffix")
        target = child_of_kind(suffixes[-1], "simple_identifier") if suffixes else None
    return None if target is None else target.text()


def _is_local(node: SgNode) -> bool:
    """Whether a declaration sits in a function, a lambda or an object literal."""
    return nearest(node, "function_body", "lambda_literal", "anonymous_initializer", "object_literal") is not None


def _is_composable(function: SgNode) -> bool:
    return "Composable" in _annotations(function)


def _returns_nothing(function: SgNode) -> bool:
    """Whether a function gives no value: it says Unit, or has a block body and says nothing."""
    if has_token(function, ":"):
        return _type_name(function) == "Unit"
    body: SgNode | None = child_of_kind(function, "function_body")
    return body is None or has_token(body, "{") or body.text().startswith("{")


def _states_its_type(value: SgNode) -> bool:
    """Whether a value already spells its type, or has one that cannot be written."""
    if value.kind() == "anonymous_function":
        return has_token(value, ":")
    literal: SgNode | None = value if value.kind() == "object_literal" else child_of_kind(value, "object_literal")
    if literal is None or value.kind() not in ("object_literal", "call_expression"):
        return False
    adds_members: bool = any(
        "override" not in _modifiers(node) and nearest(node, "function_body") == nearest(literal, "function_body")
        for node in walk(value)
        if node.kind() in ("function_declaration", "property_declaration")
    )
    return adds_members or len(children_of_kind(literal, "delegation_specifier")) != 1


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """K001: a type on every simple property and lambda parameter, and a result on every function."""
    for declaration in _nodes(source, "property_declaration"):
        variable: SgNode | None = child_of_kind(declaration, "variable_declaration")
        if variable is None or has_token(variable, ":"):
            continue
        delegate: SgNode | None = child_of_kind(declaration, "property_delegate")
        if delegate is not None and source.suffix == ".kts":
            continue
        if any(_states_its_type(child) for child in declaration.children()):
            continue
        yield Hit("K001", line_of(variable), f"write the type: {variable.text()}: T")
    for function in _nodes(source, "function_declaration"):
        name: SgNode | None = _name(function)
        if name is not None and not has_token(function, ":"):
            yield Hit("K001", line_of(name), f"write the result of {name.text()}, : Unit when there is none")
    for parameters in _nodes(source, "lambda_parameters"):
        for parameter in children_of_kind(parameters, "variable_declaration"):
            if not has_token(parameter, ":") and parameter.text() != "_":
                yield Hit("K001", line_of(parameter), f"write the type of the lambda parameter {parameter.text()}")


def check_implicit_parameters(source: Source, _project: Project) -> Iterator[Hit]:
    """K004: lambdas name their parameter. Tests and build scripts are not business logic."""
    if source.is_test or source.suffix == ".kts":
        return
    seen: set[NodeKey] = set()
    for name in _nodes(source, "simple_identifier", "interpolated_identifier"):
        parent: SgNode | None = name.parent()
        if name.text() != "it" or parent is None or parent.kind() in ("navigation_suffix", "variable_declaration", "parameter"):
            continue
        if parent.kind() == "value_argument" and has_token(parent, "=") and node_key(parent.children()[0]) == node_key(name):
            continue
        for lambda_literal in name.ancestors():
            if lambda_literal.kind() != "lambda_literal":
                continue
            parameters: SgNode | None = child_of_kind(lambda_literal, "lambda_parameters")
            if parameters is not None and re.search(r"\bit\b", parameters.text()):
                break
            if parameters is None:
                if node_key(lambda_literal) not in seen:
                    seen.add(node_key(lambda_literal))
                    yield Hit("K004", line_of(name), "name and type the lambda parameter instead of using it")
                break


def check_data_classes(source: Source, _project: Project) -> Iterator[Hit]:
    """K003: a data class is a value, so its fields do not change."""
    for declaration in _nodes(source, "class_declaration"):
        constructor: SgNode | None = child_of_kind(declaration, "primary_constructor")
        if "data" not in _modifiers(declaration) or constructor is None:
            continue
        for parameter in children_of_kind(constructor, "class_parameter"):
            name: SgNode | None = _name(parameter)
            binding: SgNode | None = child_of_kind(parameter, "binding_pattern_kind")
            written: str = _type_name(parameter) or ""
            if name is None or binding is None:
                continue
            if binding.text() == "var":
                yield Hit("K003", line_of(name), f"make {name.text()} a val and replace the value with copy()")
            elif _WRITABLE.match(written):
                yield Hit("K003", line_of(name), f"give {name.text()} a read-only type instead of {written}")


def collect_closed_types(sources: list[Source]) -> frozenset[str]:
    """The full names of our enums and sealed types. One with a supertype is left out: a `when` may be over the wider type."""
    names: set[str] = set()
    for source in sources:
        if source.suffix != ".kt":
            continue
        for declaration in _nodes(source, "class_declaration"):
            is_closed: bool = has_token(declaration, "enum") or "sealed" in _modifiers(declaration)
            if is_closed and child_of_kind(declaration, "delegation_specifier") is None:
                names.add(_full_name(source, declaration))
    return frozenset(names)


def _full_name(source: Source, declaration: SgNode) -> str:
    parts: list[str] = []
    for node in (declaration, *declaration.ancestors()):
        name: SgNode | None = _name(node) if node.kind() in ("class_declaration", "object_declaration") else None
        if name is not None:
            parts.append(name.text())
    package: SgNode | None = next(iter(source.nodes("package_header")), None)
    identifier: SgNode | None = child_of_kind(package, "identifier") if package is not None else None
    return ".".join([*([identifier.text()] if identifier is not None else []), *reversed(parts)])


def collect_variants(sources: list[Source]) -> frozenset[str]:
    """The classes and objects that only extend one of our sealed types and share their name with nothing else."""
    closed: set[str] = {name.rsplit(".", 1)[-1] for name in collect_closed_types(sources)}
    declared: Counter[str] = Counter()
    variants: set[str] = set()
    for source in sources:
        if source.suffix != ".kt":
            continue
        for declaration in _nodes(source, "class_declaration", "object_declaration"):
            name: SgNode | None = _name(declaration)
            if name is None:
                continue
            declared[name.text()] += 1
            supertypes: set[str] = {
                re.split(r"[(<\s]", specifier.text(), maxsplit=1)[0].rsplit(".", 1)[-1]
                for specifier in children_of_kind(declaration, "delegation_specifier")
            }
            if supertypes and supertypes <= closed:
                variants.add(name.text())
    return frozenset(name for name in variants if declared[name] == 1)


def _imports(source: Source) -> list[tuple[SgNode, str, bool, bool]]:
    """Each import: its node, its path, whether it takes everything and whether it has an alias."""
    return [
        (
            header,
            path.text(),
            child_of_kind(header, "wildcard_import") is not None,
            child_of_kind(header, "import_alias") is not None,
        )
        for header in source.nodes("import_header")
        if (path := child_of_kind(header, "identifier")) is not None
    ]


def check_matches(source: Source, project: Project) -> Iterator[Hit]:
    """K007: a `when` over one of our closed types lists every variant. A test may care about one variant only."""
    if source.is_test:
        return
    closed: frozenset[str] = project.fact("kotlin_closed")
    variants: frozenset[str] = project.fact("kotlin_variants")
    foreign: set[str] = {path.rsplit(".", 1)[-1] for _, path, _, _ in _imports(source) if path not in closed}
    owners: set[str] = {name.rsplit(".", 1)[-1] for name in closed} - foreign
    for expression in _nodes(source, "when_expression"):
        entries: list[SgNode] = children_of_kind(expression, "when_entry")
        fallback: SgNode | None = next((entry for entry in entries if has_token(entry, "else")), None)
        if fallback is None or child_of_kind(expression, "when_subject") is None:
            continue
        matched: set[str] = set()
        is_ours: bool = True
        for condition in (condition for entry in entries for condition in children_of_kind(entry, "when_condition")):
            text: str = re.sub(r"^is\s+", "", condition.text())
            parts: list[str] = text.split(".")
            if len(parts) > 1 and parts[-2] in owners or len(parts) == 1 and text in variants:
                matched.add(text)
            elif text != "null":
                is_ours = False
        bodies: list[SgNode] = [body for entry in entries if (body := child_of_kind(entry, "control_structure_body")) is not None]
        is_predicate: bool = all(body.text() in ("true", "false") for body in bodies)
        if not is_ours or len(matched) < 2 or is_predicate:
            continue
        if bodies[-1].text().strip("{} \n") in ("", "Unit", "null", "false", "return"):
            yield Hit(
                "K007",
                line_of(fallback),
                "confirm this is a partial operation; if not, list the remaining variants",
                is_review=True,
            )
        else:
            yield Hit("K007", line_of(fallback), "list the remaining variants instead of else, so a new one fails to compile")


def check_types(source: Source, _project: Project) -> Iterator[Hit]:
    """K005, K008 and K025: scalars keep their own name, owners own something, and stability is true."""
    for alias in _nodes(source, "type_alias"):
        name: SgNode | None = child_of_kind(alias, "type_identifier")
        target: SgNode | None = child_of_kind(alias, "user_type", "nullable_type")
        if name is not None and target is not None and _SCALAR.match(target.text().rstrip("?")):
            yield Hit("K008", line_of(alias), f"{name.text()} only renames {target.text()}; use {target.text()}")
    for declaration in _nodes(source, "class_declaration", "object_declaration"):
        owner: SgNode | None = _name(declaration)
        if owner is None:
            continue
        vague: str | None = None if source.is_test or has_token(declaration, "interface") else vague_owner(owner.text())
        if vague is not None:
            yield Hit("K005", line_of(owner), vague, is_review=True)
        for promise in sorted(_annotations(declaration) & {"Stable", "Immutable"}):
            for field in _unobserved_fields(declaration, promise):
                yield Hit(
                    "K025",
                    line_of(field),
                    f"@{promise} is not true while {field.text()} can change unseen; fix the field or drop it",
                )


def _unobserved_fields(declaration: SgNode, promise: str) -> Iterator[SgNode]:
    """The names of visible fields that can change without Compose knowing."""
    constructor: SgNode | None = child_of_kind(declaration, "primary_constructor")
    body: SgNode | None = child_of_kind(declaration, "class_body")
    fields: list[SgNode] = [
        *(children_of_kind(constructor, "class_parameter") if constructor is not None else []),
        *(children_of_kind(body, "property_declaration") if body is not None else []),
    ]
    for field in fields:
        binding: SgNode | None = child_of_kind(field, "binding_pattern_kind")
        holder: SgNode | None = child_of_kind(field, "variable_declaration") if field.kind() == "property_declaration" else field
        name: SgNode | None = child_of_kind(holder, "simple_identifier") if holder is not None else None
        if binding is None or holder is None or name is None or "private" in _modifiers(field):
            continue
        following: SgNode | None = field.next()
        while following is not None and following.kind() == "setter":
            following = following.next()
        is_computed: bool = child_of_kind(field, "getter") is not None or (following is not None and following.kind() == "getter")
        is_observed: bool = promise == "Stable" and child_of_kind(field, "property_delegate") is not None
        if binding.text() == "var" and not is_computed and not is_observed:
            yield name
        elif promise == "Immutable" and binding.text() == "val" and not is_computed and _WRITABLE.match(_type_name(holder) or ""):
            yield name


def check_absence(source: Source, _project: Project) -> Iterator[Hit]:
    """K009 and K010: no `!!`, and lateinit only where a framework or test sets the value first."""
    if source.is_test:
        return
    for expression in _nodes(source, "postfix_expression"):
        if has_token(expression, "!!"):
            line: int = expression.range().end.line + 1
            yield Hit("K009", line, "narrow the value, or use requireNotNull or checkNotNull with a message, instead of !!")
    for declaration in _nodes(source, "property_declaration"):
        if "lateinit" in _modifiers(declaration) and not _annotations(declaration) & {"Inject", "Mock", "BindView"}:
            variable: SgNode | None = child_of_kind(declaration, "variable_declaration")
            message: str = "confirm the framework always sets this lateinit property before the first read"
            yield Hit("K010", line_of(variable or declaration), message, is_review=True)


def _scope_function(call: SgNode) -> str | None:
    """The scope function a call applies to a value, such as also in `value.also { }`, or None."""
    is_member: bool = child_of_kind(call, "navigation_expression") is not None
    name: str | None = _callee(call)
    return name if is_member and name in _SCOPE_FUNCTIONS else None


def check_scope_chains(source: Source, _project: Project) -> Iterator[Hit]:
    """K014: scope functions are not stacked."""
    for call in _nodes(source, "call_expression"):
        outer: str | None = _scope_function(call)
        if outer is None:
            continue
        target: SgNode | None = child_of_kind(call, "navigation_expression")
        receiver: SgNode | None = child_of_kind(target, "call_expression") if target is not None else None
        inner: str | None = _scope_function(receiver) if receiver is not None else None
        if target is None or inner is None:
            continue
        parent: SgNode | None = call.parent()
        following: SgNode | None = parent.parent() if parent is not None and parent.kind() == "navigation_expression" else None
        if following is not None and following.kind() == "call_expression" and _scope_function(following) is not None:
            continue
        yield Hit("K014", target.range().end.line + 1, f"name the steps instead of stacking {inner} and {outer}")


def check_writers(source: Source, _project: Project) -> Iterator[Hit]:
    """K015: a writable flow, state or collection stays private to its owner."""
    if source.is_test:
        return
    for declaration in _nodes(source, "property_declaration", "class_parameter"):
        modifiers: frozenset[str] = _modifiers(declaration)
        is_parameter: bool = declaration.kind() == "class_parameter"
        if modifiers & {"private", "override"} or _is_local(declaration) or (is_parameter and not _is_open_field(declaration)):
            continue
        owner: SgNode | None = nearest(declaration, "class_declaration", "object_declaration")
        if owner is not None and "private" in _modifiers(owner):
            continue
        holder: SgNode | None = declaration if is_parameter else child_of_kind(declaration, "variable_declaration")
        name: SgNode | None = child_of_kind(holder, "simple_identifier") if holder is not None else None
        if holder is None or name is None:
            continue
        value: SgNode | None = child_of_kind(declaration, "call_expression")
        written: str = _type_name(holder) or ("" if has_token(holder, ":") or value is None else _callee(value) or "")
        if _WRITABLE.match(written) or (not has_token(holder, ":") and _WRITABLE_BUILDER.match(written)):
            yield Hit("K015", line_of(name), f"keep {name.text()} private and expose a read-only type, so only the owner writes")


def _is_open_field(parameter: SgNode) -> bool:
    """Whether a constructor parameter is a field of a class other than a data class, which K003 covers."""
    owner: SgNode | None = nearest(parameter, "class_declaration")
    return child_of_kind(parameter, "binding_pattern_kind") is not None and owner is not None and "data" not in _modifiers(owner)


def collect_suspending(sources: list[Source]) -> frozenset[str]:
    """The functions we only declare as suspend."""
    suspending: set[str] = set()
    ordinary: set[str] = set()
    for source in sources:
        for function in _nodes(source, "function_declaration") if source.suffix == ".kt" else []:
            name: SgNode | None = _name(function)
            if name is not None:
                (suspending if "suspend" in _modifiers(function) else ordinary).add(name.text())
    return frozenset(suspending - ordinary)


def _suspends(node: SgNode, ours: frozenset[str]) -> bool:
    """Whether a suspending call runs directly in this code, not in a coroutine or thread it starts."""
    for call in walk(node):
        name: str | None = _callee(call) if call.kind() == "call_expression" else None
        # A one-word method, such as sound.load(), may belong to a library type that shares our function's name.
        is_clear: bool = name is not None and (child_of_kind(call, "simple_identifier") is not None or name != name.lower())
        if name not in _SUSPENDING and not (name in ours and is_clear):
            continue
        starters: list[SgNode] = [node, *(ancestor for ancestor in call.ancestors() if ancestor.kind() == "call_expression")]
        inside: list[str | None] = [
            _callee(starter) for starter in starters[1:] if starter.range().start.index >= node.range().start.index
        ]
        if not _STARTERS.intersection(filter(None, inside)):
            return True
    return False


def check_coroutines(source: Source, project: Project) -> Iterator[Hit]:
    """K018 and K019: work has an owner, and cancellation is not an ordinary failure."""
    ours: frozenset[str] = project.fact("kotlin_suspending")
    for name in _nodes(source, "simple_identifier"):
        if name.text() == "GlobalScope" and nearest(name, "import_header") is None:
            yield Hit("K018", line_of(name), "launch in a scope that ends with its owner instead of GlobalScope")
    for call in _nodes(source, "call_expression"):
        callee: str | None = _callee(call)
        function: SgNode | None = nearest(call, "function_declaration")
        if callee == "runBlocking" and not source.is_test and source.suffix == ".kt":
            enclosing: SgNode | None = _name(function) if function is not None else None
            if enclosing is None or enclosing.text() != "main":
                yield Hit("K018", line_of(call), "confirm this thread may block until the coroutine ends", is_review=True)
        elif callee == "runCatching" and _suspends(call, ours) and not _HANDLES_CANCELLATION.search((function or call).text()):
            yield Hit("K019", line_of(call), "runCatching also catches cancellation; catch the expected exception, or rethrow it")
    for attempt in _nodes(source, "try_expression"):
        body: SgNode | None = child_of_kind(attempt, "statements")
        handlers: list[SgNode] = children_of_kind(attempt, "catch_block")
        for index, handler in enumerate(handlers):
            caught: str = _type_name(handler) or ""
            if caught not in _BROAD_FAILURES or body is None:
                continue
            variable: SgNode | None = child_of_kind(handler, "simple_identifier")
            text: str = " ".join(earlier.text() for earlier in handlers[: index + 1])
            rethrows: bool = (
                variable is not None and re.search(rf"\bthrow\s+{re.escape(variable.text())}\b", handler.text()) is not None
            )
            if not rethrows and not _HANDLES_CANCELLATION.search(text) and _suspends(body, ours):
                yield Hit("K019", line_of(handler), f"rethrow CancellationException before handling {caught}")


def check_compose(source: Source, _project: Project) -> Iterator[Hit]:
    """K023, K024 and K026: composable names and inputs, lifecycle-aware collection, one component family."""
    for function in _nodes(source, "function_declaration"):
        name: SgNode | None = _name(function)
        if name is None or not _is_composable(function):
            continue
        if (
            _returns_nothing(function)
            and re.match(r"[a-z]", name.text())
            and "override" not in _modifiers(function)
            and not source.is_test
        ):
            yield Hit("K023", line_of(name), f"name the UI composable {name.text()} in PascalCase")
        parameters: SgNode | None = child_of_kind(function, "function_value_parameters")
        for parameter in children_of_kind(parameters, "parameter") if parameters is not None and not source.is_test else []:
            following: SgNode | None = parameter.next()
            has_default: bool = following is not None and following.text() == "="
            written: str = _type_name(parameter) or ""
            is_broad: bool = written == "Context" or written.endswith("ViewModel")
            if is_broad and not has_default and not _ENTRY_POINT.search(name.text()):
                message: str = f"confirm {name.text()} needs the whole {written}, not a value or a callback"
                yield Hit("K023", line_of(parameter), message, is_review=True)
    for call in _nodes(source, "call_expression"):
        if _callee(call) == "collectAsState" and child_of_kind(call, "navigation_expression") is not None and not source.is_test:
            target: SgNode | None = child_of_kind(call, "navigation_expression")
            yield Hit("K024", (target or call).range().end.line + 1, "collect with collectAsStateWithLifecycle()")
    mobile: list[SgNode] = [
        node for node, path, _, alias in _imports(source) if path.startswith("androidx.compose.material3") and not alias
    ]
    television: bool = any(path.startswith("androidx.tv.material3") and not alias for _, path, _, alias in _imports(source))
    if mobile and television:
        yield Hit("K026", line_of(mobile[0]), "use one Material family here, or import the mobile component under an alias")


def check_files(source: Source, _project: Project) -> Iterator[Hit]:
    """K031 and K032: file and package names, bucket folders and explicit imports."""
    stem: str = source.name.split(".", 1)[0]
    if source.suffix == ".kt" and not re.match(r"^[A-Z][A-Za-z0-9]*$", stem):
        yield Hit("K031", 1, f"name the file in PascalCase, not {source.name}")
    silo: str | None = silo_folder(source.path)
    if silo is not None:
        yield Hit("K031", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)
    for header in source.nodes("package_header"):
        path_node: SgNode | None = child_of_kind(header, "identifier")
        if path_node is not None and re.search(r"[A-Z]", path_node.text()):
            yield Hit("K031", line_of(header), "write the package in lowercase")
    for node, path, takes_all, _ in _imports(source):
        if takes_all:
            yield Hit("K032", line_of(node), f"import the names you use instead of {path}.*")


def check_type_names(source: Source, _project: Project) -> Iterator[Hit]:
    """K033: types and enum entries."""
    for declaration in _nodes(source, "class_declaration", "object_declaration", "type_alias"):
        name: SgNode | None = _name(declaration)
        if name is None or "`" in name.text():
            continue
        category: str | None = category_name(name.text(), interfaces=has_token(declaration, "interface"))
        if not PASCAL.match(name.text()):
            yield Hit("K033", line_of(name), f"name {name.text()} in PascalCase")
        elif _SHOUTED.search(name.text()) and not UPPER.match(name.text()):
            yield Hit("K033", line_of(name), f"write the acronym in {name.text()} as a word, such as HttpSource")
        elif category is not None:
            yield Hit("K033", line_of(name), category)
    for entry in _nodes(source, "enum_entry"):
        constant: SgNode | None = _name(entry)
        if constant is not None and not UPPER.match(constant.text()):
            yield Hit("K033", line_of(constant), f"name the enum entry {constant.text()} in SCREAMING_SNAKE_CASE")


def check_member_names(source: Source, _project: Project) -> Iterator[Hit]:
    """K033: functions and properties. Names a framework or a wire format sets are left alone."""
    functions: list[SgNode] = _nodes(source, "function_declaration")
    for function in functions:
        name: SgNode | None = _name(function)
        if (
            name is None
            or source.is_test
            or "`" in name.text()
            or _modifiers(function) & {"override", "external"}
            or _is_composable(function)
        ):
            continue
        text: str = name.text()
        # A capital is right for a function that builds the type it is named after.
        if "_" in text.strip("_") or (text[0].isupper() and _returns_nothing(function)):
            yield Hit("K033", line_of(name), f"name {text} in camelCase")
        elif _SHOUTED.search(text):
            yield Hit("K033", line_of(name), f"write the acronym in {text} as a word, such as parseJson")
    holders: list[tuple[SgNode, SgNode]] = [
        (declaration, holder)
        for declaration in _nodes(source, "property_declaration", "class_parameter")
        if (
            holder := declaration
            if declaration.kind() == "class_parameter"
            else child_of_kind(declaration, "variable_declaration")
        )
    ]
    names: list[tuple[SgNode, SgNode]] = [
        (declaration, name) for declaration, holder in holders if (name := child_of_kind(holder, "simple_identifier")) is not None
    ]
    public: set[str] = {name.text() for _, name in names} | {
        name.text() for function in functions if (name := _name(function)) is not None
    }
    for declaration, name in names:
        text = name.text()
        modifiers: frozenset[str] = _modifiers(declaration)
        if "override" in modifiers or "`" in text or not text.strip("_") or text == "serialVersionUID":
            continue
        if text.startswith("_") and text.strip("_") not in public:
            yield Hit("K033", line_of(name), f"drop the underscore: {text} backs no public {text.strip('_')}")
        elif "const" in modifiers and not UPPER.match(text):
            yield Hit("K033", line_of(name), f"name the constant {text} in SCREAMING_SNAKE_CASE")
        elif UPPER.match(text) or declaration.kind() == "class_parameter":
            continue
        elif "_" in text.strip("_"):
            yield Hit("K033", line_of(name), f"name {text} in camelCase")
        elif _SHOUTED.search(text):
            yield Hit("K033", line_of(name), f"write the acronym in {text} as a word, such as apiUrl")


def check_form(source: Source, _project: Project) -> Iterator[Hit]:
    """K034 and K035: indentation, width and explained suppressions."""
    literals: list[SgNode] = source.nodes("string_literal", "multiline_string_literal")
    quoted: set[int] = {line for node in literals for line in range(line_of(node), node.range().end.line + 2)}
    inside: set[int] = {line for node in literals for line in range(line_of(node) + 1, node.range().end.line + 2)}
    for number, line in enumerate(source.lines, 1):
        if re.match(r"\s*\t", line) and number not in inside:
            yield Hit("K034", number, "indent with four spaces, not tabs")
        if (
            len(line) > 100
            and number not in quoted
            and not re.match(r"\s*(?:import|package)\s", line)
            and not re.search(r"https?:|`", line)
        ):
            yield Hit("K034", number, f"the line is {len(line)} columns; stop at 100")
    off: tuple[int, int] | None = first_member_indent(
        source, _nodes(source, "class_declaration", "object_declaration"), ("class_body",)
    )
    if off is not None:
        yield Hit("K034", off[0], f"indent by four spaces, not {off[1]}")
    for annotation in source.nodes("annotation", "file_annotation"):
        line_number: int = line_of(annotation)
        if not re.match(r"@(?:\w+:)?\s*(?:Suppress|SuppressLint|SuppressWarnings)\b", annotation.text()):
            continue
        following: str = "".join(source.lines[annotation.range().end.line + 1 : annotation.range().end.line + 2])
        if not has_comment_beside(source, line_number) and not re.match(r"\s*//", following):
            yield Hit("K035", line_number, "say in a comment why this suppression is needed")


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_implicit_parameters,
    check_data_classes,
    check_matches,
    check_types,
    check_absence,
    check_scope_chains,
    check_writers,
    check_coroutines,
    check_compose,
    check_files,
    check_type_names,
    check_member_names,
    check_form,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    "kotlin_closed": collect_closed_types,
    "kotlin_variants": collect_variants,
    "kotlin_suspending": collect_suspending,
}
