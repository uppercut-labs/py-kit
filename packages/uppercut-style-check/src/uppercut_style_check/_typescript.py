"""TypeScript: rules D001 to D026, and the parts React and JavaScript share with it."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Literal, TypeAlias

from ast_grep_py import SgNode

from ._emoji import emoji_lines
from ._model import Check, Hit, Source, child_of_kind, children_of_kind, has_token, line_of, nearest, node_key, walk
from ._names import (
    CAMEL,
    KEBAB_FILE,
    PASCAL,
    UPPER,
    category_name,
    has_shouted_acronym,
    reads_as_predicate,
    vague_owner,
)
from ._project import Project

FUNCTIONS: Final[tuple[str, ...]] = (
    "function_declaration",
    "generator_function_declaration",
    "function_expression",
    "generator_function",
    "arrow_function",
    "method_definition",
)
FUNCTION_VALUES: Final[tuple[str, ...]] = ("arrow_function", "function_expression", "generator_function")
_DECLARED_FUNCTIONS: Final[tuple[str, ...]] = ("function_declaration", "generator_function_declaration")
_SIGNATURES: Final[tuple[str, ...]] = (
    *_DECLARED_FUNCTIONS,
    "function_signature",
    "method_definition",
    "method_signature",
    "abstract_method_signature",
    "call_signature",
)
_CLASSES: Final[tuple[str, ...]] = ("class_declaration", "abstract_class_declaration", "class")
_BLOCKS: Final[tuple[str, ...]] = (
    "statement_block",
    "program",
    "for_statement",
    "for_in_statement",
    "switch_body",
    "catch_clause",
    *FUNCTIONS,
)
_WRAPPERS: Final[frozenset[str]] = frozenset(
    {"parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression", "await_expression"}
)
_PRIMITIVES: Final[frozenset[str]] = frozenset({"string", "number", "boolean", "bigint", "symbol"})
# What JSON.parse truthfully returns, so naming it claims nothing that was not checked.
_RAW_TYPES: Final[re.Pattern[str]] = re.compile(r"^(?:unknown|any|\*|(?:\w+\.)?J(?:son|SON)(?:Value)?)$")


def named_children(node: SgNode) -> list[SgNode]:
    """The node's children without punctuation and comments."""
    return [child for child in node.children() if child.is_named() and child.kind() != "comment"]


def arguments_of(call: SgNode) -> list[SgNode]:
    """What a call or `new` passes."""
    listed: SgNode | None = call.field("arguments")
    return named_children(listed) if listed is not None else []


def bare(node: SgNode) -> SgNode:
    """The expression inside parentheses, casts and await."""
    while node.kind() in _WRAPPERS:
        inner: list[SgNode] = named_children(node)
        if not inner:
            return node
        node = inner[0]
    return node


def last_name(node: SgNode | None) -> str:
    """The last name of `useState`, `React.useState` or `a.b()`, else an empty string."""
    if node is None:
        return ""
    node = bare(node)
    if node.kind() == "call_expression":
        return last_name(node.field("function"))
    if node.kind() == "member_expression":
        node = node.field("property") or node
    return node.text() if node.kind() in ("identifier", "property_identifier") else ""


def chain_root(node: SgNode) -> SgNode:
    """The first link of `a.b[0].c`."""
    while True:
        node = bare(node)
        if node.kind() not in ("member_expression", "subscript_expression"):
            return node
        target: SgNode | None = node.field("object")
        if target is None:
            return node
        node = target


def is_ambient(node: SgNode) -> bool:
    """Whether a node describes something declared elsewhere: `declare global`, `declare module`, `declare function`."""
    return nearest(node, "ambient_declaration") is not None


def is_explained(source: Source, node: SgNode) -> bool:
    """Whether a comment stands on the node's first line or directly above it."""
    lines: list[str] = source.lines
    index: int = line_of(node) - 1
    return re.search(r"(?:^|\s)(?://|/\*)\s*\S", lines[index]) is not None or (
        index > 0 and re.match(r"\s*(?://|/\*|\*)", lines[index - 1]) is not None
    )


# JSDoc


@dataclass(frozen=True)
class DocTag:
    """One JSDoc tag: `@param {string} name` has the type `string` and the target `name`."""

    name: str
    type: str
    target: str


_TAG: Final[re.Pattern[str]] = re.compile(
    r"@(param|returns?|type|satisfies|typedef|callback|property|prop|overload|inheritdoc|override|template)\b[ \t]*",
    re.IGNORECASE,
)


def _braced(text: str, start: int) -> str:
    """The text inside the braces that open at a position, or nothing when they do not close."""
    depth: int = 0
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return text[start + 1 : index]
    return ""


@lru_cache(maxsize=4096)
def doc_tags(comment: str) -> tuple[DocTag, ...]:
    """The typed tags of a JSDoc comment, in order."""
    if not comment.startswith("/**"):
        return ()
    tags: list[DocTag] = []
    position: int = 0
    while (match := _TAG.search(comment, position)) is not None:
        position = match.end()
        written: str = _braced(comment, position) if comment[position : position + 1] == "{" else ""
        position += len(written) + 2 if written else 0
        target: re.Match[str] | None = re.compile(r"[ \t*]*\[?([\w$.]+)").match(comment, position)
        tags.append(DocTag(match[1].lower(), re.sub(r"\s*\n\s*\*?\s*", " ", written).strip(), target[1] if target else ""))
    return tuple(tags)


# From a value, its comment may stand in front of any of these.
_DOC_CARRIERS: Final[frozenset[str]] = frozenset(
    {
        "export_statement",
        "lexical_declaration",
        "variable_declaration",
        "variable_declarator",
        "public_field_definition",
        "pair",
        "assignment_expression",
        "expression_statement",
    }
)


def doc_of(node: SgNode) -> tuple[DocTag, ...]:
    """The JSDoc tags in front of a declaration or value."""
    current: SgNode = node
    while True:
        previous: SgNode | None = current.prev()
        while previous is not None and previous.kind() in ("comment", "decorator"):
            if previous.text().startswith("/**"):
                return doc_tags(previous.text())
            previous = previous.prev()
        parent: SgNode | None = current.parent()
        if parent is None or parent.kind() not in _DOC_CARRIERS:
            return ()
        current = parent


def documented_type(node: SgNode) -> str | None:
    """The type JSDoc gives a value with @type or @satisfies."""
    return next((tag.type for tag in doc_of(node) if tag.name in ("type", "satisfies") and tag.type), None)


def _annotation(node: SgNode | None) -> str | None:
    return None if node is None else node.text().removeprefix(":").strip()


def declared_type(node: SgNode) -> str | None:
    """The written type of a variable, field or parameter, from its annotation or its JSDoc."""
    return _annotation(node.field("type")) or documented_type(node.field("value") or node)


def declared_result(function: SgNode) -> str | None:
    """The written result of a function, from its annotation or its JSDoc."""
    return _annotation(function.field("return_type")) or next(
        (tag.type for tag in doc_of(function) if tag.name in ("return", "returns") and tag.type), None
    )


# Scopes


@dataclass(frozen=True)
class Binding:
    """A declared name and the range of the file where it is visible."""

    name: str
    keyword: str
    start: int
    end: int
    node: SgNode

    @property
    def value(self) -> SgNode | None:
        return self.node.field("value") if self.node.kind() == "variable_declarator" else None

    @property
    def is_whole(self) -> bool:
        """Whether the name holds the whole value, not a part taken out of it by destructuring."""
        name: SgNode | None = self.node.field("name")
        return self.node.kind() == "variable_declarator" and name is not None and name.kind() == "identifier"

    @property
    def key(self) -> tuple[str, int, int]:
        return (self.name, self.start, self.end)


def bound_names(pattern: SgNode) -> Iterator[SgNode]:
    """Every name a binding pattern introduces."""
    kind: str = pattern.kind()
    if kind in ("identifier", "shorthand_property_identifier_pattern"):
        yield pattern
    elif kind in ("array_pattern", "object_pattern", "rest_pattern"):
        for child in named_children(pattern):
            yield from bound_names(child)
    elif kind in ("pair_pattern", "assignment_pattern", "object_assignment_pattern"):
        inner: SgNode | None = pattern.field("value" if kind == "pair_pattern" else "left")
        if inner is not None:
            yield from bound_names(inner)


def parameters_of(function: SgNode) -> list[SgNode]:
    """The parameters of a function. `value => value` has its bare identifier."""
    listed: SgNode | None = function.field("parameters")
    if listed is not None:
        return named_children(listed)
    single: SgNode | None = function.field("parameter")
    return [] if single is None else [single]


class Scopes:
    """Every name a file declares, so a use can be traced to the declaration it means."""

    def __init__(self, source: Source) -> None:
        self._bindings: dict[str, list[Binding]] = {}
        for declarator in source.nodes("variable_declarator"):
            declaration: SgNode | None = declarator.parent()
            pattern: SgNode | None = declarator.field("name")
            if declaration is not None and pattern is not None:
                keyword: str = declaration.children()[0].text()
                scope: SgNode | None = nearest(declarator, *(("program", *FUNCTIONS) if keyword == "var" else _BLOCKS))
                self._add(pattern, keyword, scope, declarator)
        for loop in source.nodes("for_in_statement"):
            left: SgNode | None = loop.field("left")
            if left is not None:
                self._add(left, next((word for word in ("const", "let", "var") if has_token(loop, word)), ""), loop, loop)
        for clause in source.nodes("catch_clause"):
            caught: SgNode | None = clause.field("parameter")
            if caught is not None:
                self._add(caught, "catch", clause, clause)
        for function in source.nodes(*FUNCTIONS):
            for parameter in parameters_of(function):
                self._add(parameter.field("pattern") or parameter, "parameter", function, parameter)
        for item in source.nodes(*_DECLARED_FUNCTIONS, "class_declaration", "abstract_class_declaration"):
            name: SgNode | None = item.field("name")
            if name is not None:
                self._insert(name.text(), item.kind(), nearest(item, *_BLOCKS), item)
        for clause in source.nodes("import_clause"):
            for node in walk(clause):
                if node.kind() == "identifier":
                    self._insert(node.text(), "import", nearest(clause, "program"), node)

    def _add(self, pattern: SgNode, keyword: str, scope: SgNode | None, node: SgNode) -> None:
        if keyword:
            for name in bound_names(pattern):
                self._insert(name.text(), keyword, scope, node)

    def _insert(self, name: str, keyword: str, scope: SgNode | None, node: SgNode) -> None:
        if scope is not None:
            start: int = scope.range().start.index
            self._bindings.setdefault(name, []).append(Binding(name, keyword, start, scope.range().end.index, node))

    def resolve(self, use: SgNode) -> Binding | None:
        """The declaration an identifier means, or None when the file does not declare it."""
        position: int = use.range().start.index
        visible: list[Binding] = [item for item in self._bindings.get(use.text(), []) if item.start <= position < item.end]
        return min(visible, key=lambda item: item.end - item.start, default=None)


# Mutation

_ARRAY: Final[frozenset[str]] = frozenset({"push", "pop", "shift", "unshift", "splice", "sort", "reverse", "fill", "copyWithin"})
_TABLE: Final[frozenset[str]] = frozenset({"set", "delete", "clear"})
_SET: Final[frozenset[str]] = frozenset({"add", "delete", "clear"})
_FORM: Final[frozenset[str]] = frozenset({"append", "set", "delete", "sort"})
_BYTES: Final[frozenset[str]] = frozenset({"set", "fill", "copyWithin", "sort", "reverse"})
_CONTAINERS: Final[tuple[tuple[re.Pattern[str], frozenset[str]], ...]] = (
    (re.compile(r"^(?:Array<|(?!readonly\b|Readonly).*\[\]$|\[)", re.DOTALL), _ARRAY),
    (re.compile(r"^(?:Weak)?Map\b"), _TABLE),
    (re.compile(r"^(?:Weak)?Set\b"), _SET),
    (re.compile(r"^(?:Headers|FormData|URLSearchParams)$"), _FORM),
    (re.compile(r"^(?:Big)?(?:Ui|I)nt\d+(?:Clamped)?Array\b|^Float\d+Array\b"), _BYTES),
)


def _mutators_of_type(written: str | None) -> frozenset[str]:
    return next((names for pattern, names in _CONTAINERS if written and pattern.match(written)), frozenset())


def container_mutators(written: str | None, value: SgNode | None) -> frozenset[str]:
    """The methods that change a value in place, when its type or first value proves which container it is."""
    proven: frozenset[str] = _mutators_of_type(written)
    if proven or value is None:
        return proven
    value = bare(value)
    if value.kind() == "array":
        return _ARRAY
    if value.kind() == "new_expression":
        made: SgNode | None = value.field("constructor")
        return _ARRAY if made is not None and made.text() == "Array" else _mutators_of_type(made.text() if made else None)
    if value.kind() == "call_expression" and re.match(r"Array\.(?:from|of)\b", value.text()[:12]):
        return _ARRAY
    return frozenset()


@dataclass(frozen=True)
class Mutation:
    """A place that changes what a name holds. `method` is empty for a property, index or delete."""

    name: SgNode
    method: str
    member: str


def _written_targets(source: Source) -> Iterator[SgNode]:
    for assignment in source.nodes("assignment_expression", "augmented_assignment_expression"):
        left: SgNode | None = assignment.field("left")
        if left is None:
            continue
        if left.kind() == "array_pattern":
            yield from named_children(left)
        else:
            yield left
    for update in source.nodes("update_expression"):
        argument: SgNode | None = update.field("argument")
        if argument is not None:
            yield argument
    for unary in source.nodes("unary_expression"):
        operand: SgNode | None = unary.field("argument")
        if operand is not None and has_token(unary, "delete"):
            yield operand


def mutations(source: Source) -> Iterator[Mutation]:
    """Every write through a name: `a.b = 1`, `a[0]++`, `delete a.b`, `a.push(1)`, `Object.assign(a, b)`."""
    for target in _written_targets(source):
        target = bare(target)
        if target.kind() in ("member_expression", "subscript_expression"):
            root: SgNode = chain_root(target)
            member: SgNode | None = target.field("property")
            if root.kind() == "identifier":
                yield Mutation(root, "", member.text() if member is not None else "")
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        if function is None or function.kind() != "member_expression":
            continue
        owner: SgNode | None = function.field("object")
        method: SgNode | None = function.field("property")
        if owner is None or method is None or owner.kind() != "identifier":
            continue
        if owner.text() == "Object" and method.text() == "assign":
            given: list[SgNode] = arguments_of(call)
            if given and given[0].kind() == "identifier":
                yield Mutation(given[0], "", "")
        else:
            yield Mutation(owner, method.text(), "")


HOOK_HANDLES: Final[frozenset[str]] = frozenset({"useState", "useReducer", "useRef"})
_COMPONENT_LABELS: Final[frozenset[str]] = frozenset({"displayName", "defaultProps", "propTypes"})


def find_mutated_consts(source: Source, rule: str) -> Iterator[Hit]:
    """const is for values nothing changes, so a changed one is let. React's own handles are the stated exception."""
    scopes: Scopes = Scopes(source)
    first: dict[tuple[str, int, int], tuple[Binding, int]] = {}
    for mutation in mutations(source):
        binding: Binding | None = scopes.resolve(mutation.name)
        if binding is None or binding.keyword != "const" or mutation.member in _COMPONENT_LABELS:
            continue
        value: SgNode | None = binding.value
        if value is not None and last_name(value) in HOOK_HANDLES:
            continue
        if mutation.method and not (
            binding.is_whole and mutation.method in container_mutators(declared_type(binding.node), value)
        ):
            continue
        line: int = line_of(mutation.name)
        if binding.key not in first or line < first[binding.key][1]:
            first[binding.key] = (binding, line)
    for binding, line in first.values():
        yield Hit(rule, line_of(binding.node), f"use let for {binding.name}; line {line} changes what it holds")


# Contracts


def _is_import_call(value: SgNode) -> bool:
    function: SgNode | None = value.field("function") if value.kind() == "call_expression" else None
    return function is not None and function.kind() == "import"


def _is_precise(value: SgNode) -> bool:
    """Whether a value ends in `satisfies T` or `as const`, whose exact type is the point."""
    while value.kind() == "parenthesized_expression" and named_children(value):
        value = named_children(value)[0]
    return value.kind() == "satisfies_expression" or (value.kind() == "as_expression" and has_token(value, "const"))


_SCHEMA_MODULE: Final[re.Pattern[str]] = re.compile(r"""from\s+["'](?:zod|valibot|arktype|@sinclair/typebox|drizzle-orm)\b""")
_SCHEMA_CALL: Final[re.Pattern[str]] = re.compile(r"(?:z|v|Type|type|\w+Table)\b\s*[.(]")


def _has_inferred_contract(source: Source, name: SgNode, value: SgNode | None, queried: frozenset[str]) -> bool:
    """Whether writing the type would lose it: satisfies, as const, functions, classes, modules and schema builders."""
    if name.kind() == "identifier" and name.text() in queried:
        return True
    if value is None:
        return False
    inner: SgNode = bare(value)
    return (
        _is_precise(value)
        or inner.kind() in (*FUNCTION_VALUES, "class")
        or _is_import_call(inner)
        or (_SCHEMA_CALL.match(inner.text()[:40]) is not None and _SCHEMA_MODULE.search(source.text) is not None)
    )


def _queried_names(source: Source) -> frozenset[str]:
    """Names read by `typeof name` in a type, where the inferred type is the source of another one."""
    return frozenset(chain_root(named_children(query)[0]).text() for query in source.nodes("type_query") if named_children(query))


def _missing_contract(function: SgNode, name: str) -> str | None:
    """What a function's signature leaves out, as an instruction, or None."""
    untyped: list[str] = [
        (parameter.field("pattern") or parameter).text().split("\n")[0]
        for parameter in parameters_of(function)
        if parameter.field("type") is None and parameter.text() != "this"
    ]
    has_no_result: bool = name == "constructor" or has_token(function, "set") or function.field("return_type") is not None
    parts: list[str] = [f"the type of {', '.join(untyped)}"] if untyped else []
    if not has_no_result:
        parts.append(f"the result of {name}")
    return f"write {' and '.join(parts)}" if parts else None


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """D001: a type on every variable, field, parameter and result."""
    queried: frozenset[str] = _queried_names(source)
    for declarator in source.nodes("variable_declarator"):
        name: SgNode | None = declarator.field("name")
        if name is None or declarator.field("type") is not None:
            continue
        if _has_inferred_contract(source, name, declarator.field("value"), queried):
            continue
        shown: str = name.text() if name.kind() == "identifier" else "the whole pattern"
        yield Hit("D001", line_of(declarator), f"write the type of {shown}")
    for field in source.nodes("public_field_definition"):
        field_name: SgNode | None = field.field("name")
        if field_name is None or field.field("type") is not None:
            continue
        if not _has_inferred_contract(source, field_name, field.field("value"), frozenset()):
            yield Hit("D001", line_of(field_name), f"write the type of {field_name.text()}")
    for function in source.nodes(*_SIGNATURES):
        function_name: SgNode | None = function.field("name")
        missing: str | None = _missing_contract(function, function_name.text() if function_name is not None else "this function")
        if missing is not None:
            yield Hit("D001", line_of(function_name or function), missing)


def check_callbacks(source: Source, _project: Project) -> Iterator[Hit]:
    """D015: a callback keeps its own contract, even where its type could be inferred."""
    for function in source.nodes(*FUNCTION_VALUES):
        missing: str | None = _missing_contract(function, "this function")
        if missing is not None:
            yield Hit("D015", line_of(function), missing)


def check_bindings(source: Source, _project: Project) -> Iterator[Hit]:
    """D002: const holds what nothing changes."""
    yield from find_mutated_consts(source, "D002")


# Data shapes

_CALLABLE_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?:Handler|Callback|Listener|Function|Fn|Dispatch|Factory|Constructor)$|^typeof\b"
)


def _union_members(node: SgNode) -> list[SgNode]:
    if node.kind() == "union_type":
        return [member for child in named_children(node) for member in _union_members(child)]
    if node.kind() == "parenthesized_type" and named_children(node):
        return _union_members(named_children(node)[0])
    return [node]


def _reads_as_data(field: SgNode) -> bool | None:
    """True for a property that is surely data, False for a callable one, None when its type name does not say."""
    annotation: SgNode | None = field.field("type")
    members: list[SgNode] = (
        _union_members(named_children(annotation)[0]) if annotation is not None and named_children(annotation) else []
    )
    if not members or any(member.kind() == "function_type" or _CALLABLE_NAME.search(member.text()) for member in members):
        return False
    is_plain: bool = any(member.kind() in ("predefined_type", "literal_type", "array_type", "object_type") for member in members)
    return True if is_plain else None


def _implemented_names(sources: Sequence[Source]) -> frozenset[str]:
    """Interfaces a class implements, which makes them contracts even when they only list properties."""
    return frozenset(
        node.text()
        for source in sources
        if source.suffix in (".ts", ".tsx", ".mts", ".cts")
        for clause in source.nodes("implements_clause")
        for node in walk(clause)
        if node.kind() == "type_identifier"
    )


def _collected(project: Project, name: str) -> frozenset[str]:
    """A fact of this module. It is collected here when the registry has not done it."""
    if name not in project.facts:
        project.facts[name] = FACTS[name](project.sources)
    return project.fact(name)


def check_interfaces(source: Source, project: Project) -> Iterator[Hit]:
    """D005: an interface describes behavior, and data is a type."""
    for item in source.nodes("interface_declaration"):
        body: SgNode | None = item.field("body")
        name: SgNode | None = item.field("name")
        members: list[SgNode] = named_children(body) if body is not None else []
        if name is None or is_ambient(item) or any(member.kind() != "property_signature" for member in members):
            continue
        kinds: list[bool | None] = [_reads_as_data(member) for member in members]
        if False in kinds or True not in kinds or name.text() in _collected(project, "ts_implemented"):
            continue
        if child_of_kind(item, "extends_type_clause") is None:
            yield Hit("D005", line_of(item), f"{name.text()} only holds data; declare it with type")
        else:
            yield Hit(
                "D005",
                line_of(item),
                f"confirm {name.text()} describes behavior; data that extends a type is type A = B & {{ ... }}",
                is_review=True,
            )


def _shape_alternatives(node: SgNode) -> list[SgNode]:
    """The union members of an alias, looking through parentheses, Readonly and intersections."""
    if node.kind() == "intersection_type":
        return max((_shape_alternatives(child) for child in named_children(node)), key=len, default=[])
    if node.kind() == "generic_type" and node.text().startswith("Readonly<"):
        arguments: SgNode | None = child_of_kind(node, "type_arguments")
        return (
            _shape_alternatives(named_children(arguments)[0]) if arguments is not None and named_children(arguments) else [node]
        )
    if node.kind() in ("union_type", "parenthesized_type"):
        return [member for child in named_children(node) for member in _shape_alternatives(child)]
    return [node]


def check_aliases(source: Source, _project: Project) -> Iterator[Hit]:
    """D006 and D010: union variants have names, and an alias says more than the primitive it stands for."""
    for alias in source.nodes("type_alias_declaration"):
        name: SgNode | None = alias.field("name")
        value: SgNode | None = alias.field("value")
        if name is None or value is None or is_ambient(alias):
            continue
        if value.kind() == "predefined_type" and value.text() in _PRIMITIVES:
            yield Hit("D010", line_of(alias), f"{name.text()} allows every {value.text()}; use {value.text()}")
        inline: list[SgNode] = [
            member
            for member in _shape_alternatives(value)
            if member.kind() == "object_type"
            and not member.text().startswith("{ [")
            and child_of_kind(member, "property_signature")
        ]
        # A union inside a function is the helper-local kind the rule leaves alone, and a small private one may be.
        if len(inline) >= 2 and nearest(alias, *FUNCTIONS) is None:
            is_private_pair: bool = len(inline) == 2 and nearest(alias, "export_statement") is None
            advice: str = f"give each variant of {name.text()} its own named type"
            yield Hit(
                "D006",
                line_of(alias),
                f"{advice}, unless one helper owns it" if is_private_pair else advice,
                is_review=is_private_pair,
            )


def find_partial_switches(source: Source, rule: str) -> Iterator[Hit]:
    """A switch over an owned union ends in assertNever, so a new variant fails the type check."""
    for switch in source.nodes("switch_statement"):
        subject: SgNode | None = switch.field("value")
        body: SgNode | None = switch.field("body")
        if subject is None or body is None or last_name(subject) != "kind":
            continue
        cases: list[SgNode] = children_of_kind(body, "switch_case")
        # Cases such as ts.SyntaxKind.Block belong to someone else's numbers, not to an owned union.
        if not cases or any((value := case.field("value")) is None or value.kind() != "string" for case in cases):
            continue
        following: SgNode | None = switch.next()
        if following is not None and "assertNever(" in following.text()[:200]:
            continue
        default: SgNode | None = child_of_kind(body, "switch_default")
        if default is None:
            yield Hit(rule, line_of(switch), "end this switch with default: return assertNever(value)")
        elif not re.search(r"assertNever|[uU]nreachable|[eE]xhaustive|\bnever\b", default.text()):
            yield Hit(
                rule,
                line_of(default),
                "confirm this switch is meant to handle only some variants; a complete one calls assertNever here",
                is_review=True,
            )


def check_switches(source: Source, _project: Project) -> Iterator[Hit]:
    """D007: complete consumers call assertNever."""
    yield from find_partial_switches(source, "D007")


def check_enums(source: Source, _project: Project) -> Iterator[Hit]:
    """D009: a closed set of values is a literal union."""
    for item in source.nodes("enum_declaration"):
        name: SgNode | None = item.field("name")
        if name is not None and not is_ambient(item):
            yield Hit("D009", line_of(item), f"write {name.text()} as a union of literals")


# Untrusted input


def result_without_promise(written: str) -> str:
    """The value a function delivers: `Promise<T>` becomes T."""
    match: re.Match[str] | None = re.match(r"^Promise<(.*)>$", written, re.DOTALL)
    return match[1].strip() if match is not None else written


_PARSED_INPUT: Final[re.Pattern[str]] = re.compile(
    r"^(?:string|unknown|number|Buffer|Uint8Array|ArrayBuffer)(?:\s*\|\s*(?:string|number|Buffer|Uint8Array))*$"
)


def check_parsers(source: Source, _project: Project) -> Iterator[Hit]:
    """D011: isX answers yes or no, and parseX returns the value or throws."""
    for function in source.nodes(*FUNCTIONS):
        parent: SgNode | None = function.parent()
        name: SgNode | None = function.field("name")
        if name is None and parent is not None and parent.kind() == "variable_declarator":
            name = parent.field("name")
        annotation: SgNode | None = function.field("return_type")
        if name is None or annotation is None:
            continue
        written: str = result_without_promise(annotation.text().removeprefix(":").strip())
        if re.match(r"^is[A-Z]", name.text()):
            if annotation.kind() == "type_annotation" and not re.search(r"\bboolean\b|\btrue\b|\bfalse\b", written):
                yield Hit(
                    "D011", line_of(name), f"{name.text()} answers yes or no: return boolean or a type predicate, or rename it"
                )
        elif re.match(r"^parse[A-Z]", name.text()) and re.search(r"(?:^|\|)\s*(?:null|undefined)\s*(?:$|\|)", written):
            # Absent in, absent out is not a failure to parse, so the input itself must be there: text, bytes or unknown.
            given: list[SgNode] = parameters_of(function)
            is_present: bool = bool(given) and _PARSED_INPUT.match(_annotation(given[0].field("type")) or "") is not None
            if is_present and given[0].kind() == "required_parameter" and not re.search(r"Optional|Maybe", name.text()):
                yield Hit(
                    "D011", line_of(name), f"make {name.text()} throw on invalid input, or return a named result that says why"
                )


def _is_raw_json(call: SgNode) -> bool:
    """Whether a call reads outside JSON: JSON.parse(text), or response.json()."""
    function: SgNode | None = call.field("function")
    function = bare(function) if function is not None else None
    if function is None or function.kind() != "member_expression":
        return False
    method: SgNode | None = function.field("property")
    owner: SgNode | None = function.field("object")
    given: list[SgNode] = arguments_of(call)
    if owner is None or method is None:
        return False
    if owner.text() == "JSON" and method.text() == "parse":
        # A copy through JSON.stringify keeps a type that was already known.
        return bool(given) and not given[0].text().startswith("JSON.stringify(")
    return method.text() == "json" and not given


def _documented_cast(parentheses: SgNode) -> str | None:
    """The type a JSDoc cast gives `/** @type {T} */ (value)`, also when `.name` follows the parentheses."""
    start: int = parentheses.range().start.index
    current: SgNode = parentheses
    while (previous := current.prev()) is None:
        parent: SgNode | None = current.parent()
        if parent is None or parent.range().start.index != start:
            return None
        current = parent
    return (
        next((tag.type for tag in doc_tags(previous.text()) if tag.name == "type"), None)
        if previous.kind() == "comment"
        else None
    )


def _claimed_type(call: SgNode) -> str | None:
    """The type someone gives a raw value by annotation, cast, type argument or declared result, or None."""
    arguments: SgNode | None = child_of_kind(call, "type_arguments")
    if arguments is not None:
        return arguments.text()[1:-1].strip()
    current: SgNode = call
    while (parent := current.parent()) is not None:
        kind: str = parent.kind()
        cast: str | None = _documented_cast(parent) if kind == "parenthesized_expression" else None
        if cast is not None:
            return cast
        if kind == "binary_expression" and not (has_token(parent, "??") or has_token(parent, "||")):
            return None
        if kind == "ternary_expression" and (condition := parent.field("condition")) and node_key(condition) == node_key(current):
            return None
        if kind in ("await_expression", "parenthesized_expression", "binary_expression", "ternary_expression"):
            current = parent
            continue
        if kind == "as_expression":
            return named_children(parent)[-1].text()
        if kind == "type_assertion":
            return named_children(parent)[0].text()[1:-1].strip()
        if kind in ("variable_declarator", "public_field_definition"):
            return declared_type(parent)
        function: SgNode | None = (
            nearest(parent, *FUNCTIONS) if kind == "return_statement" else parent if kind == "arrow_function" else None
        )
        written: str | None = declared_result(function) if function is not None else None
        return result_without_promise(written) if written is not None else None
    return None


def find_claimed_json(source: Source, rule: str) -> Iterator[Hit]:
    """A type written on parsed JSON is a hope until something checks the value."""
    for call in source.nodes("call_expression"):
        if not _is_raw_json(call):
            continue
        claimed: str | None = _claimed_type(call)
        if claimed is not None and not _RAW_TYPES.match(claimed):
            yield Hit(rule, line_of(call), "take this as unknown and check its shape before giving it a type")


def check_unknown(source: Source, _project: Project) -> Iterator[Hit]:
    """D012: no any, and no type on input nobody checked."""
    for node in source.nodes("predefined_type"):
        if node.text() != "any" or is_ambient(node):
            continue
        parent: SgNode | None = node.parent()
        if parent is None or parent.kind() in ("as_expression", "type_assertion"):
            continue
        # (...args: any[]) => any is the only way to say "any function" in a constraint.
        if nearest(node, "constraint", "conditional_type") is None:
            yield Hit("D012", line_of(node), "use unknown and narrow it, or write the real type, instead of any")
    yield from find_claimed_json(source, "D012")


def check_assertions(source: Source, _project: Project) -> Iterator[Hit]:
    """D013 and D017: no casts past the compiler and no non-null assertions."""
    for cast in source.nodes("as_expression", "type_assertion"):
        parts: list[SgNode] = named_children(cast)
        if len(parts) != 2:
            continue
        value: SgNode = parts[0] if cast.kind() == "as_expression" else parts[1]
        target: str = parts[1].text() if cast.kind() == "as_expression" else parts[0].text()[1:-1].strip()
        line: int = parts[1].range().start.line + 1
        is_double: bool = value.kind() == "as_expression" and named_children(value)[-1].text() == "unknown"
        if target == "any" or is_double:
            advice: str = "narrow the value or fix its type instead of casting through any or unknown"
            # Interop that is explained in place is the exception the rule allows.
            yield Hit("D013", line, advice, is_review=is_explained(source, cast))
        elif target != "unknown" and not source.is_test and not is_explained(source, cast):
            inner: SgNode = bare(value)
            if inner.kind() != "call_expression" or not _is_raw_json(inner):
                yield Hit("D013", line, f"confirm a check just above proves this is {target.split(chr(10))[0]}", is_review=True)
    for assertion in source.nodes("non_null_expression"):
        yield Hit("D017", assertion.range().end.line + 1, "check for the missing value instead of writing !")


# Functions, generics and classes


def is_module_level(declaration: SgNode | None) -> bool:
    """Whether a declaration stands at the top of the file, exported or not."""
    parent: SgNode | None = declaration.parent() if declaration is not None else None
    if parent is not None and parent.kind() == "export_statement":
        parent = parent.parent()
    return parent is not None and parent.kind() == "program"


def find_function_forms(source: Source, rule: str) -> Iterator[Hit]:
    """Named behavior is a function declaration, and a one-expression arrow needs no block."""
    for declarator in source.nodes("variable_declarator"):
        value: SgNode | None = declarator.field("value")
        name: SgNode | None = declarator.field("name")
        if value is None or name is None or value.kind() not in FUNCTION_VALUES or declared_type(declarator) is not None:
            continue
        if value.kind() != "arrow_function" or is_module_level(declarator.parent()):
            yield Hit(rule, line_of(declarator), f"declare it with function {name.text()}")
    for arrow in source.nodes("arrow_function"):
        body: SgNode | None = arrow.field("body")
        inside: list[SgNode] = (
            [child for child in body.children() if child.is_named()]
            if body is not None and body.kind() == "statement_block"
            else []
        )
        if len(inside) == 1 and inside[0].kind() == "return_statement":
            returned: list[SgNode] = [child for child in inside[0].children() if child.is_named()]
            if len(returned) == 1 and returned[0].kind() not in ("comment", "sequence_expression"):
                yield Hit(rule, line_of(arrow), "drop the braces and return; the expression says it all")


def check_functions(source: Source, _project: Project) -> Iterator[Hit]:
    """D014: declarations for named behavior, arrows for values."""
    yield from find_function_forms(source, "D014")


_KEEPS_RELATION: Final[frozenset[str]] = frozenset(
    {"function_type", "constructor_type", "object_type", "conditional_type", "lookup_type", "index_type_query"}
)


def _is_bare_use(use: SgNode, function: SgNode) -> bool:
    """Whether a type parameter stands alone: T, T[], Promise<T> or `value is T`, not inside a callback or someone's type."""
    for ancestor in use.ancestors():
        if node_key(ancestor) == node_key(function):
            return True
        owner: SgNode | None = ancestor.parent() if ancestor.kind() == "type_arguments" else None
        if owner is not None and not re.match(r"(?:Promise|Array|ReadonlyArray|Readonly)<", owner.text()):
            return False
        if ancestor.kind() in _KEEPS_RELATION:
            return False
    return False


def _repeats_outside_signature(function: SgNode) -> bool:
    """Whether a function stands in for someone else's: an object's member, or a method of a class with a parent."""
    parent: SgNode | None = function.parent()
    if parent is None or parent.kind() in ("object", "pair", "arguments"):
        return True
    owner: SgNode | None = parent.parent() if parent.kind() == "class_body" else None
    return owner is not None and child_of_kind(owner, "class_heritage") is not None


def check_generics(source: Source, _project: Project) -> Iterator[Hit]:
    """D019: a type parameter relates at least two places."""
    for function in source.nodes(*FUNCTIONS):
        listed: SgNode | None = child_of_kind(function, "type_parameters")
        # Without a written result the parameter may still shape the inferred one.
        if listed is None or function.field("return_type") is None or _repeats_outside_signature(function):
            continue
        signature: list[SgNode] = [part for name in ("parameters", "return_type") if (part := function.field(name)) is not None]
        for parameter in children_of_kind(listed, "type_parameter"):
            name: SgNode | None = parameter.field("name")
            if name is None:
                continue
            uses: list[SgNode] = [
                node
                for part in (*signature, listed)
                for node in walk(part)
                if node.kind() == "type_identifier" and node.text() == name.text() and node_key(node) != node_key(name)
            ]
            if not uses or (len(uses) == 1 and _is_bare_use(uses[0], function)):
                yield Hit("D019", line_of(name), f"{name.text()} relates nothing; write the type it stands for, or unknown")


def find_groundless_classes(source: Source, rule: str) -> Iterator[Hit]:
    """A class owns state or a lifetime. Without fields, a constructor or a parent it is a group of functions."""
    for item in source.nodes(*_CLASSES):
        name: SgNode | None = item.field("name")
        body: SgNode | None = item.field("body")
        shown: str = name.text() if name is not None else "this class"
        vague: str | None = vague_owner(shown)
        if vague is not None:
            yield Hit(rule, line_of(item), vague, is_review=True)
        if body is None or source.is_test or is_ambient(item) or child_of_kind(item, "class_heritage", "decorator") is not None:
            continue
        previous: SgNode | None = item.prev()
        if previous is not None and previous.kind() == "decorator":
            continue
        has_owner_part: bool = any(
            member.kind() in ("public_field_definition", "class_static_block", "index_signature")
            or ((member_name := member.field("name")) is not None and member_name.text() == "constructor")
            for member in named_children(body)
        )
        if not has_owner_part:
            yield Hit(rule, line_of(item), f"{shown} holds no state; write its methods as functions")


def check_classes(source: Source, _project: Project) -> Iterator[Hit]:
    """D020: classes are for continuing runtime objects."""
    yield from find_groundless_classes(source, "D020")


# Detached work


def _catches_everything(body: SgNode | None) -> bool:
    """Whether a function body is one try with a catch, apart from declarations."""
    if body is None or body.kind() != "statement_block":
        return False
    acting: list[SgNode] = [child for child in named_children(body) if child.kind() != "lexical_declaration"]
    return bool(acting) and all(
        child.kind() == "try_statement" and child_of_kind(child, "catch_clause") is not None for child in acting
    )


FailureOwner: TypeAlias = Literal["caught", "unsure", "nobody"]


def _owner_in_function(function: SgNode) -> FailureOwner:
    if _catches_everything(function.field("body")):
        return "caught"
    return "unsure" if re.search(r"\bcatch\b", function.text()) else "nobody"


def _failure_owner(node: SgNode, known: Mapping[str, SgNode]) -> FailureOwner:
    """Who handles a rejection of this promise: a catch in its chain, or the function of this file that made it."""
    node = bare(node)
    if node.kind() in FUNCTIONS:
        return _owner_in_function(node)
    if node.kind() != "call_expression":
        made: SgNode | None = known.get(node.text()) if node.kind() == "identifier" else None
        return _failure_owner(made, known) if made is not None and made.kind() == "call_expression" else "nobody"
    function: SgNode | None = node.field("function")
    if function is None:
        return "nobody"
    called: SgNode | None = (
        known.get(function.text()) if function.kind() in ("identifier", "member_expression") else bare(function)
    )
    if called is not None and called.kind() in FUNCTIONS:
        return _owner_in_function(called)
    name: str = last_name(function)
    target: SgNode | None = function.field("object")
    if name == "catch" or (name == "then" and len(arguments_of(node)) == 2):
        return "caught"
    if name not in ("then", "finally") or target is None:
        return "nobody"
    earlier: FailureOwner = _failure_owner(target, known)
    # The promise is safe up to here, but the function given to then can still raise.
    return "unsure" if name == "then" and earlier == "caught" else earlier


def _known_makers(source: Source) -> dict[str, SgNode]:
    """The functions, methods and called values of a file, by the text that names them."""
    known: dict[str, SgNode] = {}
    for function in source.nodes(*_DECLARED_FUNCTIONS, "method_definition"):
        name: SgNode | None = function.field("name")
        if name is not None:
            known[f"this.{name.text()}" if function.kind() == "method_definition" else name.text()] = function
    for declarator in source.nodes("variable_declarator"):
        value: SgNode | None = declarator.field("value")
        variable: SgNode | None = declarator.field("name")
        if value is not None and variable is not None and value.kind() in (*FUNCTION_VALUES, "call_expression"):
            known[variable.text()] = value
    return known


def find_unowned_promises(source: Source, rule: str) -> Iterator[Hit]:
    """`void work()` hides a rejection. The call needs a catch, or an await."""
    known: dict[str, SgNode] = _known_makers(source)
    for statement in source.nodes("expression_statement"):
        unary: SgNode | None = child_of_kind(statement, "unary_expression")
        call: SgNode | None = unary.field("argument") if unary is not None and has_token(unary, "void") else None
        if call is None or bare(call).kind() != "call_expression":
            continue
        owner: FailureOwner = _failure_owner(call, known)
        if owner == "nobody":
            yield Hit(rule, line_of(statement), "await this, or end it with .catch(...); void does not handle a rejection")
        elif owner == "unsure":
            advice: str = "confirm every error this can raise is caught; void does not handle one"
            yield Hit(rule, line_of(statement), advice, is_review=True)


def check_promises(source: Source, _project: Project) -> Iterator[Hit]:
    """D022: detached work has a failure owner."""
    yield from find_unowned_promises(source, "D022")


# Modules

_CONFIG_FILE: Final[re.Pattern[str]] = re.compile(
    r"\.(?:config|workspace|stories|story)(?:\.[\w-]+)*\.\w+$|(?:^|/)\.[^/]+(?:/|\.\w+$)|(?:^|/)(?:global-?setup|globalSetup|setup|teardown)\.\w+$"
)
_ENTRY_FILE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|/)(?:pages|routes|api|functions|edge-functions)/"
    r"|(?:^|/)app/(?:.*/)?(?:page|layout|loading|error|not-found|template|default|global-error|route|sitemap|robots|manifest|index"
    r"|(?:opengraph-image|twitter-image|icon|apple-icon)\w*|[_+\[(][^/]*)\.\w+$"
    r"|(?:^|/)(?:middleware|proxy|instrumentation(?:-client)?|mdx-components|root|routes|entry\.(?:client|server))\.\w+$"
)
_NO_DEFAULT: Final[str] = "export this by name; a default export is only for a file a framework loads"
_HANDLERS: Final[frozenset[str]] = frozenset({"fetch", "scheduled", "queue", "email", "tail", "trace", "test", "tailStream"})
_ENTRY_CLASS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:WorkerEntrypoint|DurableObject|WorkflowEntrypoint|Hono|ExportedHandler|OAuthProvider)\b"
)


def _is_worker_entry(value: SgNode, scopes: Scopes) -> bool:
    """Whether a default export is a Worker's handler object, or an app object that serves as one."""
    inner: SgNode = bare(value)
    if inner.kind() == "identifier":
        binding: Binding | None = scopes.resolve(inner)
        made: SgNode | None = binding.value if binding is not None else None
        if binding is None or made is None:
            return False
        return _ENTRY_CLASS.search(declared_type(binding.node) or "") is not None or _is_worker_entry(made, scopes)
    if inner.kind() == "object":
        return any(
            (member.field("key") or member.field("name") or member).text() in _HANDLERS for member in named_children(inner)
        )
    if inner.kind() in ("new_expression", "class", "call_expression"):
        return _ENTRY_CLASS.search(inner.text()[:200]) is not None or any(
            child.kind() == "object" and _is_worker_entry(child, scopes) for child in arguments_of(inner)
        )
    return False


def find_open_exports(source: Source, rule: str) -> Iterator[Hit]:
    """Exports have names. A default export is for a file some framework or tool loads."""
    is_entry: bool = _CONFIG_FILE.search(source.path) is not None or _ENTRY_FILE.search(source.path) is not None
    statements: list[SgNode] = source.nodes("export_statement")
    scopes: Scopes | None = Scopes(source) if any(has_token(statement, "default") for statement in statements) else None
    for statement in statements:
        # `export * as names` stays legal: it gives the module one visible name.
        if has_token(statement, "*"):
            yield Hit(rule, line_of(statement), "export the names this module offers instead of export *")
        if is_entry:
            continue
        value: SgNode | None = statement.field("value")
        if scopes is not None and has_token(statement, "default") and (value is None or not _is_worker_entry(value, scopes)):
            yield Hit(rule, line_of(statement), _NO_DEFAULT)
    for specifier in () if is_entry else source.nodes("export_specifier"):
        alias: SgNode | None = specifier.field("alias")
        if alias is not None and alias.text() == "default":
            yield Hit(rule, line_of(specifier), _NO_DEFAULT)


def _is_type_use(identifier: SgNode) -> bool:
    """Whether an identifier is only read by the type checker: `typeof x` in a type, or the N of N.Type."""
    for ancestor in identifier.ancestors():
        if ancestor.kind() in ("type_query", "nested_type_identifier"):
            return True
        if ancestor.kind() not in ("member_expression", "nested_identifier"):
            return False
    return False


def check_type_imports(source: Source, _project: Project) -> Iterator[Hit]:
    """D023: a name used only as a type is imported as one."""
    imported: dict[str, SgNode] = {}
    for statement in source.nodes("import_statement"):
        clause: SgNode | None = child_of_kind(statement, "import_clause")
        if clause is None or has_token(statement, "type"):
            continue
        for part in named_children(clause):
            if part.kind() == "named_imports":
                for specifier in children_of_kind(part, "import_specifier"):
                    local: SgNode | None = specifier.field("alias") or specifier.field("name")
                    if local is not None and not has_token(specifier, "type"):
                        imported[local.text()] = local
            else:
                for node in walk(part):
                    # The classic JSX transform reads React and h as values without naming them.
                    if node.kind() == "identifier" and node.text() not in ("React", "h", "Preact"):
                        imported[node.text()] = node
    if not imported or source.nodes("decorator"):
        return
    as_type: set[str] = {node.text() for node in source.nodes("type_identifier")}
    as_value: set[str] = {node.text() for node in source.nodes("shorthand_property_identifier")}
    for node in source.nodes("identifier"):
        name: str = node.text()
        if name not in imported or nearest(node, "import_statement") is not None:
            continue
        (as_type if _is_type_use(node) else as_value).add(name)
    for name, node in imported.items():
        if name in as_type and name not in as_value:
            yield Hit("D023", line_of(node), f"import {name} with import type; it is only used as a type")


def check_modules(source: Source, _project: Project) -> Iterator[Hit]:
    """D023: named exports and narrow entry points."""
    yield from find_open_exports(source, "D023")


# Names

# Axes and byte units are symbols with a fixed spelling, not acronyms.
_SYMBOLS: Final[re.Pattern[str]] = re.compile(r"XYZW?|XY|XZ|YZ|UV|(?<=[a-z])[KMGT]B$")
_FRAMEWORK_FILE: Final[re.Pattern[str]] = re.compile(r"^[_.+@(\[$]|[\[$]")
_VENDOR_PREFIX: Final[re.Pattern[str]] = re.compile(r"^(?:unstable_|experimental_|UNSAFE_)")


def name_problem(name: str) -> str | None:
    """What is wrong with the spelling of a value's name, or None. A name with letters outside ASCII is left alone."""
    core: str = _VENDOR_PREFIX.sub("", name).rstrip("_$")
    if not core or not re.fullmatch(r"[\w$]+", core, re.ASCII):
        return None
    if not (CAMEL.match(core) or PASCAL.match(core) or UPPER.match(core)):
        return f"name {name} in camelCase"
    if has_shouted_acronym(_SYMBOLS.sub("", core)):
        return f"write the acronym in {name} as a word, as in parseJson and apiUrl"
    return None


def find_value_names(source: Source, rule: str) -> Iterator[Hit]:
    """Functions, variables and parameters in camelCase. Names taken out of an object keep that object's spelling."""
    names: list[SgNode] = [name for item in source.nodes(*_DECLARED_FUNCTIONS) if (name := item.field("name")) is not None]
    names.extend(
        target
        for function in source.nodes(*FUNCTIONS)
        for parameter in parameters_of(function)
        if (target := parameter.field("pattern") or parameter).kind() == "identifier"
    )
    for declarator in source.nodes("variable_declarator"):
        variable: SgNode | None = declarator.field("name")
        if variable is None or variable.kind() != "identifier":
            continue
        names.append(variable)
        if UPPER.match(variable.text()) and len(variable.text()) > 2 and nearest(declarator, *FUNCTIONS) is not None:
            advice: str = f"name {variable.text()} in camelCase; capitals are for constants of the module"
            yield Hit(rule, line_of(variable), advice)
    # `{ user_code }` spells a field of someone's request, so the variable may too.
    fields: set[str] = {node.text() for node in source.nodes("shorthand_property_identifier")}
    for name in names:
        problem: str | None = name_problem(name.text())
        if problem is not None and name.text() not in fields:
            yield Hit(rule, line_of(name), problem)


def find_type_names(source: Source, rule: str) -> Iterator[Hit]:
    """Types and classes in PascalCase, without a letter or an ending that names their category."""
    for item in source.nodes("type_alias_declaration", "interface_declaration", "enum_declaration", *_CLASSES):
        name: SgNode | None = item.field("name")
        if name is None or is_ambient(item):
            continue
        text: str = name.text()
        category: str | None = category_name(text)
        if not PASCAL.match(text):
            yield Hit(rule, line_of(name), f"name {text} in PascalCase")
        elif has_shouted_acronym(_SYMBOLS.sub("", text)):
            yield Hit(rule, line_of(name), f"write the acronym in {text} as a word, as in HttpClient")
        elif category is not None:
            yield Hit(rule, line_of(name), category)
        elif re.match(r"^T[A-Z][a-z]", text) and item.kind() in ("type_alias_declaration", "interface_declaration"):
            yield Hit(rule, line_of(name), f"drop the T prefix from {text}")


def find_file_name(source: Source, rule: str) -> Iterator[Hit]:
    """Source files in kebab-case. Names a router reads, such as [slug].tsx, stay as they are."""
    if not KEBAB_FILE.match(source.name) and not _FRAMEWORK_FILE.search(source.name):
        yield Hit(rule, 1, f"name the file in kebab-case, not {source.name}")


def check_names(source: Source, _project: Project) -> Iterator[Hit]:
    """D024: names in the usual TypeScript casing, and booleans that read as statements."""
    yield from find_value_names(source, "D024")
    yield from find_type_names(source, "D024")
    yield from find_file_name(source, "D024")
    if source.is_test:
        return
    for item in source.nodes("variable_declarator", "required_parameter", "property_signature", "public_field_definition"):
        name: SgNode | None = item.field("pattern") or item.field("name")
        if (
            name is None
            or name.kind() not in ("identifier", "property_identifier")
            or _annotation(item.field("type")) != "boolean"
        ):
            continue
        listed: SgNode | None = item.parent() if item.kind() == "required_parameter" else None
        if listed is not None and (owner := listed.parent()) is not None and owner.kind() not in FUNCTIONS:
            continue
        if not reads_as_predicate(name.text()):
            yield Hit(
                "D024", line_of(name), f"confirm {name.text()} reads as a yes-or-no statement, such as isReady", is_review=True
            )


# Suppressions and text

_DIRECTIVE: Final[re.Pattern[str]] = re.compile(
    r"^(?://+|/\*+)\s*(@ts-(?:ignore|nocheck|expect-error)|eslint-disable(?:-next-line|-line)?)\b[ \t:]*(.*?)\s*(?:\*/)?$",
    re.DOTALL,
)


def find_suppressions(source: Source, rule: str) -> Iterator[Hit]:
    """A suppression names one rule and says why."""
    lines: list[str] = source.lines
    for comment in source.nodes("comment"):
        match: re.Match[str] | None = _DIRECTIVE.match(comment.text())
        # React's dependency rule has its own finding, whatever the reason given.
        if match is None or "exhaustive-deps" in match[2]:
            continue
        rules, _, reason = match[2].partition("--")
        is_lint: bool = match[1].startswith("eslint")
        if is_lint and not re.search(r"\w", rules):
            yield Hit(rule, line_of(comment), "name the one lint rule that does not apply here, and say why")
            continue
        above: str = lines[line_of(comment) - 2].strip() if line_of(comment) > 1 else ""
        is_above_reason: bool = re.match(r"(?://|/\*|\*)\s*(?!@ts-|eslint-)\w", above) is not None
        given: str = reason if is_lint else match[2]
        if len(re.findall(r"[A-Za-z]{2,}", given)) < 2 and not is_above_reason:
            yield Hit(rule, line_of(comment), f"say why {match[1]} is needed here")


def check_suppressions(source: Source, _project: Project) -> Iterator[Hit]:
    """D025: suppressions are narrow and explained."""
    yield from find_suppressions(source, "D025")


def find_emoji(source: Source, rule: str) -> Iterator[Hit]:
    """Emoji in strings, templates and JSX text. Comments, patterns and tests are not user interface."""
    if source.is_test or not emoji_lines(source.text):
        return
    lines: set[int] = {
        line_of(node) + offset
        for node in source.nodes("string", "template_string", "jsx_text", "html_character_reference")
        for offset in emoji_lines(node.text())
    }
    for line in sorted(lines):
        yield Hit(rule, line, "use text or an icon from the project's set instead of an emoji")


def check_emoji(source: Source, _project: Project) -> Iterator[Hit]:
    """D026: no emoji. A component file reports the React guide's own rule."""
    if source.suffix != ".tsx":
        yield from find_emoji(source, "D026")


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_callbacks,
    check_bindings,
    check_interfaces,
    check_aliases,
    check_switches,
    check_enums,
    check_parsers,
    check_unknown,
    check_assertions,
    check_functions,
    check_generics,
    check_classes,
    check_promises,
    check_modules,
    check_type_imports,
    check_names,
    check_suppressions,
    check_emoji,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {"ts_implemented": _implemented_names}
