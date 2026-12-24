"""React + TypeScript: rules RX001 to RX034. The language rules it inherits are checked by the TypeScript module."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterator
from typing import Final, TypeAlias

from ast_grep_py import SgNode

from ._model import Check, Hit, Source, child_of_kind, line_of, nearest, node_key, walk
from ._names import silo_folder
from ._project import Project
from ._typescript import (
    FUNCTION_VALUES,
    FUNCTIONS,
    Binding,
    Scopes,
    arguments_of,
    bare,
    chain_root,
    container_mutators,
    declared_type,
    find_emoji,
    last_name,
    mutations,
    named_children,
    parameters_of,
)

_REACT: Final[re.Pattern[str]] = re.compile(r"""(?:from\s+|require\()["'](?:react|preact/hooks|preact/compat)["']""")
_COMPONENT: Final[re.Pattern[str]] = re.compile(r"^[A-Z]")
_HOOK: Final[re.Pattern[str]] = re.compile(r"^use[A-Z]")
_EFFECTS: Final[frozenset[str]] = frozenset({"useEffect", "useLayoutEffect", "useInsertionEffect"})
_JSX: Final[tuple[str, ...]] = ("jsx_element", "jsx_self_closing_element")
_STORAGE_WRITE: Final[re.Pattern[str]] = re.compile(
    r"^(?:window\.|globalThis\.)?(?:local|session)Storage\.(?:setItem|removeItem|clear)$"
)
_REQUESTS: Final[re.Pattern[str]] = re.compile(
    r"^(?:window\.|globalThis\.)?(?:fetch|setTimeout|setInterval|requestAnimationFrame|queueMicrotask)$"
)

BindingKey: TypeAlias = tuple[str, int, int]


def _uses_react(source: Source) -> bool:
    return source.suffix in (".tsx", ".jsx") or _REACT.search(source.text) is not None


def _callee(call: SgNode) -> str:
    function: SgNode | None = call.field("function")
    return function.text() if function is not None and len(function.text()) < 80 else ""


def _name_of(function: SgNode) -> str:
    """A function's name, also when it is a variable's value or wrapped in memo or forwardRef."""
    name: SgNode | None = function.field("name")
    if name is not None:
        return name.text()
    parent: SgNode | None = function.parent()
    while parent is not None and parent.kind() in (
        "arguments",
        "call_expression",
        "parenthesized_expression",
        "satisfies_expression",
    ):
        if parent.kind() == "call_expression" and last_name(parent) not in ("memo", "forwardRef"):
            return ""
        parent = parent.parent()
    declared: SgNode | None = parent.field("name") if parent is not None and parent.kind() == "variable_declarator" else None
    return declared.text() if declared is not None else ""


class _Rendering:
    """Which functions of a file are components and hooks."""

    def __init__(self, source: Source) -> None:
        self._markup: list[int] = sorted(node.range().start.index for node in source.nodes(*_JSX))

    def renders(self, function: SgNode) -> bool:
        """Whether markup stands anywhere inside a function."""
        found: int = bisect_left(self._markup, function.range().start.index)
        return found < len(self._markup) and self._markup[found] < function.range().end.index

    def is_component(self, function: SgNode) -> bool:
        return _COMPONENT.match(_name_of(function)) is not None and self.renders(function)

    def body_owner(self, node: SgNode) -> SgNode | None:
        """The component or hook whose own body holds this node, not one of the functions inside it."""
        function: SgNode | None = nearest(node, *FUNCTIONS)
        if function is None or not (self.is_component(function) or _HOOK.match(_name_of(function))):
            return None
        # A default value or a parameter pattern is not the body.
        body: SgNode | None = function.field("body")
        inside: bool = body is not None and body.range().start.index <= node.range().start.index < body.range().end.index
        return function if inside else None


class _State:
    """The state variables and setters a file gets from useState and useReducer."""

    def __init__(self, source: Source, scopes: Scopes) -> None:
        self._scopes: Scopes = scopes
        self.values: dict[BindingKey, SgNode] = {}
        self.setters: set[BindingKey] = set()
        for declarator in source.nodes("variable_declarator"):
            pattern: SgNode | None = declarator.field("name")
            value: SgNode | None = declarator.field("value")
            if (
                pattern is None
                or value is None
                or pattern.kind() != "array_pattern"
                or last_name(value) not in ("useState", "useReducer")
            ):
                continue
            parts: list[SgNode] = named_children(pattern)
            if len(parts) != 2:
                continue
            state: Binding | None = scopes.resolve(parts[0]) if parts[0].kind() == "identifier" else None
            setter: Binding | None = scopes.resolve(parts[1]) if parts[1].kind() == "identifier" else None
            if state is not None:
                self.values[state.key] = declarator
            if setter is not None and last_name(value) == "useState":
                self.setters.add(setter.key)

    def declarator_of(self, name: SgNode) -> SgNode | None:
        """The useState or useReducer declaration a name means, or None."""
        binding: Binding | None = self._scopes.resolve(name)
        return self.values.get(binding.key) if binding is not None else None

    def is_setter_call(self, call: SgNode) -> bool:
        function: SgNode | None = call.field("function")
        binding: Binding | None = (
            self._scopes.resolve(function) if function is not None and function.kind() == "identifier" else None
        )
        return binding is not None and binding.key in self.setters


def _state_type(declarator: SgNode) -> str | None:
    """The type of the state variable: from the tuple annotation, or from useState<T>."""
    written: str | None = declared_type(declarator)
    if written is not None and (match := re.match(r"^(?:readonly\s*)?\[\s*(.+?),\s*(?:React\.)?Dispatch\b", written, re.DOTALL)):
        return match[1]
    value: SgNode | None = declarator.field("value")
    arguments: SgNode | None = child_of_kind(bare(value), "type_arguments") if value is not None else None
    return arguments.text()[1:-1].strip() if arguments is not None else None


def _changed_state(source: Source, state: _State) -> Iterator[Hit]:
    """RX007: a state variable is a snapshot; the setter publishes the next one."""
    for mutation in mutations(source):
        declarator: SgNode | None = state.declarator_of(mutation.name)
        if declarator is None:
            continue
        value: SgNode | None = declarator.field("value")
        initial: list[SgNode] = arguments_of(bare(value)) if value is not None else []
        if mutation.method and mutation.method not in container_mutators(
            _state_type(declarator), initial[0] if initial else None
        ):
            continue
        yield Hit(
            "RX007",
            line_of(mutation.name),
            f"copy {mutation.name.text()} and pass the copy to its setter; do not change it in place",
        )


_WAITING: Final[re.Pattern[str]] = re.compile(r"^(?:is)?(?:loading|saving|submitting|pending|fetching)", re.IGNORECASE)
_OUTCOME: Final[re.Pattern[str]] = re.compile(
    r"(?:error|failed|failure|success|succeeded|data|result|loaded|saved|submitted)$", re.IGNORECASE
)


def _separate_flags(state: _State) -> Iterator[Hit]:
    """RX008: one request's states are one union."""
    grouped: dict[tuple[int, int, str], list[tuple[str, SgNode]]] = {}
    for key, declarator in state.values.items():
        owner: SgNode | None = nearest(declarator, *FUNCTIONS)
        if owner is not None:
            grouped.setdefault(node_key(owner), []).append((key[0], declarator))
    for states in grouped.values():
        waiting: list[tuple[str, SgNode]] = [item for item in states if _WAITING.match(item[0])]
        outcomes: list[str] = [name for name, _ in states if _OUTCOME.search(name) and not _WAITING.match(name)]
        if waiting and outcomes:
            name, declarator = waiting[0]
            yield Hit(
                "RX008",
                line_of(declarator),
                f"confirm {name} and {outcomes[0]} are independent; if not, hold them as one union with kind",
                is_review=True,
            )


def _effect_calls(source: Source) -> Iterator[tuple[SgNode, list[SgNode]]]:
    for call in source.nodes("call_expression"):
        if last_name(call) in _EFFECTS:
            yield call, arguments_of(call)


def _is_state_only(statement: SgNode, state: _State) -> bool:
    call: SgNode | None = child_of_kind(statement, "call_expression")
    return (
        statement.kind() == "expression_statement"
        and call is not None
        and state.is_setter_call(call)
        and re.search(r"\b(?:window|document|navigator|localStorage|sessionStorage|current)\b", call.text()) is None
    )


def _effects(source: Source, state: _State) -> Iterator[Hit]:
    """RX010 and RX018: effects reach outside React, and their callback is not async."""
    for call, arguments in _effect_calls(source):
        effect: SgNode | None = arguments[0] if arguments and arguments[0].kind() in FUNCTION_VALUES else None
        if effect is None:
            continue
        if any(child.kind() == "async" or (not child.is_named() and child.text() == "async") for child in effect.children()):
            yield Hit("RX018", line_of(call), "start the async work inside the effect; its callback returns a cleanup or nothing")
        body: SgNode | None = effect.field("body")
        has_dependencies: bool = len(arguments) > 1 and arguments[1].kind() == "array" and bool(named_children(arguments[1]))
        statements: list[SgNode] = named_children(body) if body is not None and body.kind() == "statement_block" else []
        if has_dependencies and statements and all(_is_state_only(statement, state) for statement in statements):
            yield Hit(
                "RX010",
                line_of(call),
                "confirm this state cannot be computed while rendering, without the effect",
                is_review=True,
            )
    for comment in source.nodes("comment"):
        if re.search(r"eslint-disable[\w-]*\b[^\n]*exhaustive-deps", comment.text()):
            yield Hit(
                "RX018",
                line_of(comment),
                "list the real dependencies, or move what should not restart the work out of the effect",
            )


def _render_work(source: Source, scopes: Scopes, rendering: _Rendering) -> Iterator[Hit]:
    """RX016: rendering starts nothing."""
    for call in source.nodes("call_expression"):
        callee: str = _callee(call)
        is_request: bool = callee in ("fetch", "window.fetch", "globalThis.fetch")
        if not (is_request or _STORAGE_WRITE.match(callee) or callee.endswith(".addEventListener")):
            continue
        owner: SgNode | None = rendering.body_owner(call)
        # An async component runs once on the server, where awaiting data is its job.
        if owner is None or any(child.text() == "async" for child in owner.children()[:1]):
            continue
        function: SgNode | None = call.field("function")
        if is_request and function is not None and function.kind() == "identifier" and scopes.resolve(function) is not None:
            continue
        yield Hit(
            "RX016", line_of(call), f"move {callee} into an event handler or an effect; rendering can run again at any time"
        )


def _impure_updaters(source: Source, state: _State) -> Iterator[Hit]:
    """RX020: an updater only computes the next value."""
    for call in source.nodes("call_expression"):
        arguments: list[SgNode] = arguments_of(call)
        if not arguments or arguments[0].kind() not in FUNCTION_VALUES or not state.is_setter_call(call):
            continue
        body: SgNode | None = arguments[0].field("body")
        for inner in walk(body) if body is not None else ():
            if inner.kind() == "call_expression" and (_REQUESTS.match(_callee(inner)) or state.is_setter_call(inner)):
                yield Hit(
                    "RX020",
                    line_of(inner),
                    f"call {_callee(inner)} beside the updater, not inside it; an updater only returns the next value",
                )


def _render_ref_writes(source: Source, scopes: Scopes, rendering: _Rendering) -> Iterator[Hit]:
    """RX021: a ref is written by events and effects. Filling it once behind an if is the documented exception."""
    for assignment in source.nodes("assignment_expression"):
        left: SgNode | None = assignment.field("left")
        if left is None or left.kind() != "member_expression" or not left.text().endswith(".current"):
            continue
        target: SgNode | None = left.field("object")
        binding: Binding | None = scopes.resolve(target) if target is not None and target.kind() == "identifier" else None
        if binding is None or binding.value is None or last_name(binding.value) != "useRef":
            continue
        owner: SgNode | None = rendering.body_owner(assignment)
        condition: SgNode | None = nearest(assignment, "if_statement", *FUNCTIONS)
        if owner is not None and (condition is None or condition.kind() != "if_statement"):
            yield Hit("RX021", line_of(assignment), f"write {left.text()} in an event handler or an effect, not while rendering")


def check_hooks(source: Source, _project: Project) -> Iterator[Hit]:
    """RX007, RX008, RX010, RX016, RX018, RX020 and RX021: state, effects, updaters and refs."""
    if not _uses_react(source):
        return
    scopes: Scopes = Scopes(source)
    state: _State = _State(source, scopes)
    rendering: _Rendering = _Rendering(source)
    yield from _changed_state(source, state)
    yield from _separate_flags(state)
    yield from _effects(source, state)
    yield from _render_work(source, scopes, rendering)
    yield from _impure_updaters(source, state)
    yield from _render_ref_writes(source, scopes, rendering)


def check_component_types(source: Source, _project: Project) -> Iterator[Hit]:
    """RX002 and RX003: truthful results and readonly props."""
    for declarator in source.nodes("variable_declarator"):
        annotation: SgNode | None = declarator.field("type")
        if annotation is not None and re.match(r"^:\s*(?:React\.)?(?:FC|FunctionComponent|VFC|SFC)\b", annotation.text()):
            yield Hit(
                "RX002", line_of(declarator), "write a function with typed props and a ReactElement result instead of React.FC"
            )
    for function in source.nodes(*FUNCTIONS):
        result: SgNode | None = function.field("return_type")
        if result is not None and re.search(r"\bJSX\.Element\b", result.text()):
            yield Hit("RX002", line_of(result), "return ReactElement, or ReactElement | null, instead of JSX.Element")
    for item in source.nodes("type_alias_declaration", "interface_declaration"):
        name: SgNode | None = item.field("name")
        if name is None or not name.text().endswith("Props") or f"Readonly<{name.text()}>" in source.text:
            continue
        open_field: str | None = _writable_field(item.field("value") or item.field("body"))
        if open_field is not None:
            yield Hit("RX003", line_of(item), f"mark the fields of {name.text()} readonly, starting with {open_field}")


def _writable_field(shape: SgNode | None) -> str | None:
    """The first property without readonly in a props shape, looking through intersections and unions."""
    if shape is None:
        return None
    if shape.kind() in ("intersection_type", "union_type", "parenthesized_type"):
        return next((found for part in named_children(shape) if (found := _writable_field(part)) is not None), None)
    if shape.kind() not in ("object_type", "interface_body"):
        return None
    for field in named_children(shape):
        name: SgNode | None = field.field("name")
        if field.kind() == "property_signature" and name is not None and child_token(field, "readonly") is None:
            return name.text()
    return None


def child_token(node: SgNode, word: str) -> SgNode | None:
    """The direct child that is this keyword, or None."""
    return next((child for child in node.children() if child.text() == word and not child.is_named()), None)


def check_component_identity(source: Source, _project: Project) -> Iterator[Hit]:
    """RX013: components are declared once at the top and used as markup."""
    rendering: _Rendering = _Rendering(source)
    scopes: Scopes = Scopes(source)
    for function in source.nodes(*FUNCTIONS):
        if function.kind() == "method_definition" or not rendering.is_component(function):
            continue
        outer: SgNode | None = nearest(function, *FUNCTIONS)
        if outer is not None and rendering.is_component(outer):
            yield Hit(
                "RX013",
                line_of(function),
                f"move {_name_of(function)} out of {_name_of(outer)}; here it is a new component on every render",
            )
    if source.is_test:
        return
    for call in source.nodes("call_expression"):
        callee: SgNode | None = call.field("function")
        if callee is None or callee.kind() != "identifier" or not _COMPONENT.match(callee.text()):
            continue
        binding: Binding | None = scopes.resolve(callee)
        declared: SgNode | None = (binding.value or binding.node) if binding is not None else None
        if declared is not None and declared.kind() in FUNCTIONS and rendering.is_component(declared):
            yield Hit("RX013", line_of(call), f"render <{callee.text()} /> instead of calling it")


_RANDOM_KEY: Final[re.Pattern[str]] = re.compile(
    r"\b(?:Math\.random|randomUUID|Date\.now|performance\.now|nanoid|uuid(?:v\d)?)\("
)
_POSITION_ONLY: Final[re.Pattern[str]] = re.compile(
    r"^\[\s*\.\.\.\s*(?:new\s+)?Array\(|^(?:Array\.from|Array)\(|\.split\([^()]*\)$"
)
_UPPER_NAME: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _attribute_value(attribute: SgNode) -> SgNode | None:
    """The expression or string an attribute holds."""
    children: list[SgNode] = named_children(attribute)
    if len(children) < 2:
        return None
    if children[1].kind() != "jsx_expression":
        return children[1]
    inside: list[SgNode] = named_children(children[1])
    return inside[0] if inside else None


def _is_only_index(value: SgNode, scopes: Scopes) -> bool:
    """Whether a key is a list position and nothing else: the second parameter of the map callback around it."""
    names: list[SgNode] = [
        node
        for node in walk(value)
        if node.kind() == "identifier"
        and node.text() != "String"
        and (up := node.parent()) is not None
        and not (up.kind() == "member_expression" and up.field("object") is None)
    ]
    if len(names) != 1 or value.kind() not in ("identifier", "template_string", "call_expression"):
        return False
    binding: Binding | None = scopes.resolve(names[0])
    callback: SgNode | None = (
        nearest(binding.node, *FUNCTIONS) if binding is not None and binding.keyword == "parameter" else None
    )
    listed: SgNode | None = callback.parent() if callback is not None else None
    call: SgNode | None = listed.parent() if listed is not None and listed.kind() == "arguments" else None
    if callback is None or binding is None or call is None or last_name(call) != "map":
        return False
    parameters: list[SgNode] = parameters_of(callback)
    if len(parameters) < 2 or node_key(parameters[1]) != node_key(binding.node):
        return False
    function: SgNode | None = call.field("function")
    items: SgNode | None = function.field("object") if function is not None else None
    # Placeholders, split text and fixed lists have no other identity than their position.
    return items is not None and not (
        _POSITION_ONLY.search(items.text()) or items.kind() == "array" or _UPPER_NAME.match(chain_root(items).text())
    )


def check_keys(source: Source, _project: Project) -> Iterator[Hit]:
    """RX022: a key is the item's own identity."""
    scopes: Scopes = Scopes(source)
    for attribute in source.nodes("jsx_attribute"):
        value: SgNode | None = _attribute_value(attribute) if attribute.children()[0].text() == "key" else None
        if value is None:
            continue
        if _RANDOM_KEY.search(value.text()):
            yield Hit("RX022", line_of(attribute), "use the item's own id as the key; this one changes on every render")
        elif _is_only_index(value, scopes):
            yield Hit(
                "RX022",
                line_of(attribute),
                "confirm these items never move or change; if they can, key them by their own id",
                is_review=True,
            )


def check_semantics(source: Source, _project: Project) -> Iterator[Hit]:
    """RX024: what can be pressed is a button or a link."""
    for element in source.nodes("jsx_opening_element", "jsx_self_closing_element"):
        name: SgNode | None = element.field("name")
        if name is None or name.text() not in ("div", "span", "li", "p", "section", "a"):
            continue
        # A spread can carry the role, so the element cannot be judged from here.
        if any(child.kind() == "jsx_expression" for child in element.children()):
            continue
        attributes: dict[str, SgNode] = {
            child.children()[0].text(): child for child in element.children() if child.kind() == "jsx_attribute"
        }
        click: SgNode | None = attributes.get("onClick")
        if click is None or "role" in attributes or "aria-hidden" in attributes:
            continue
        if name.text() == "a":
            if "href" not in attributes:
                yield Hit("RX024", line_of(element), "use a button for an action, or give this link its href")
        elif not re.search(r"^[^;]*\.stopPropagation\(\);?\s*\}?\s*\}$", click.text().split("=>")[-1].strip()):
            yield Hit("RX024", line_of(element), f"use a button instead of a {name.text()} with onClick")


def check_folders(source: Source, project: Project) -> Iterator[Hit]:
    """RX030: code lives with its feature. One note for each bucket folder, on its first file."""
    silo: str | None = silo_folder(source.path)
    if silo is None or source.is_test:
        return
    first: str = next(
        (other.path for other in project.sources if other.suffix in (".tsx", ".jsx") and silo_folder(other.path) == silo), ""
    )
    if first == source.path:
        yield Hit("RX030", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)


def check_emoji(source: Source, _project: Project) -> Iterator[Hit]:
    """RX034: text and proper icons."""
    yield from find_emoji(source, "RX034")


HOOK_CHECKS: Final[tuple[Check, ...]] = (check_hooks,)
COMPONENT_CHECKS: Final[tuple[Check, ...]] = (
    check_component_types,
    check_component_identity,
    check_keys,
    check_semantics,
    check_folders,
    check_emoji,
)
FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {}
