"""C++: rules CPP001 to CPP052. The checks C and C++ share are in the C module; these cover what C++ changes or adds."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Final

from ast_grep_py import SgNode
from uppercut_c_style import strip_literals

from ._c import (
    ALIASES,
    ENTRY_POINTS,
    HEADER_SUFFIXES,
    RAW_INTEGERS,
    RAW_OR_ALIAS,
    SCALARS,
    SHARED,
    SNAKE,
    Declared,
    Enumeration,
    Scopes,
    allocation_calls,
    bare,
    cpp_view,
    declared_in,
    enums,
    functions,
    has_comment_at,
    has_fixed_signature,
    is_cpp,
    is_excerpt,
    is_file_scope,
    is_platform,
    is_test,
    is_tool,
    leaf_name,
    memset_targets,
    parameters,
    scalar_pointer_reviews,
    scopes,
    type_text,
    variables,
)
from ._model import Check, Hit, Source, child_of_kind, children_of_kind, has_token, line_of, nearest, walk
from ._names import UPPER, upper_snake
from ._project import Project

_PASCAL: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Za-z0-9]*$")
_CPP11: Final[re.Pattern[str]] = re.compile(
    r"\b(?:nullptr|constexpr|static_assert|override|noexcept|decltype|enum\s+(?:class|struct))\b|\busing\s+\w+\s*="
    r"|=\s*(?:default|delete)\s*;|\bauto\b[\w\s*&]*[=:]|\bstd::(?:unique_ptr|shared_ptr|optional|array|move|span|string_view|variant"
    r"|function|atomic|thread|mutex|u?int\d+_t)\b|\[[&=\w, ]*\]\s*\("
    r"|\b(?!struct|class|union|enum|namespace|return|else|do)\w+\s+\w+\s?\{[^{};]*\}\s*;"
)
# The standard library reads these type names and calls these functions, so their spelling is fixed.
_STL_TYPES: Final[frozenset[str]] = frozenset(
    "value_type difference_type size_type pointer const_pointer reference const_reference iterator const_iterator "
    "reverse_iterator const_reverse_iterator iterator_category iterator_concept element_type key_type mapped_type "
    "result_type argument_type type is_transparent rebind other promise_type allocator_type traits_type "
    "char_type int_type".split()
)
_STREAM: Final[re.Pattern[str]] = re.compile(r"stream(?:buf)?\b")
_CLASSES: Final[tuple[str, ...]] = ("class_specifier", "struct_specifier")


def _is_modern(source: Source) -> bool:
    """Whether a file already uses C++11, so the rules that need it apply."""
    return _CPP11.search(strip_literals(source.text)) is not None


def _is_member_or_file(node: SgNode) -> bool:
    return nearest(node, "compound_statement", "parameter_list", "ERROR", "friend_declaration") is None


def _all_functions(source: Source) -> list[Declared]:
    """Every function a file declares or defines, members included. A declaration inside a body is a variable."""
    found: list[Declared] = []
    for statement in source.nodes("function_definition", "declaration", "field_declaration"):
        if statement.kind() == "function_definition" or _is_member_or_file(statement):
            found.extend(item for item in declared_in(statement) if item.function is not None)
    return found


def _own_name(function: Declared) -> str:
    return function.name.rsplit("::", 1)[-1]


def _is_override(function: Declared) -> bool:
    return function.function is not None and child_of_kind(function.function, "virtual_specifier") is not None


def _is_fixed(source: Source, project: Project, function: Declared) -> bool:
    """Whether a base class, a C interface, the language or the settings set a function's name and types."""
    return (
        _is_override(function)
        or has_fixed_signature(source, project, function)
        or function.node.kind() in ("operator_name", "destructor_name", "template_function")
        or "operator" in function.name
        or _own_name(function) in project.fact("cpp_overrides")
        or nearest(function.statement, "linkage_specification", "friend_declaration") is not None
        or _is_visitor(function)
    )


def _is_visitor(function: Declared) -> bool:
    """Whether a method sits in class Reader : Visitor<Reader>, where the base calls the methods it knows by name."""
    holder: SgNode | None = nearest(function.statement, *_CLASSES)
    clause: SgNode | None = child_of_kind(holder, "base_class_clause") if holder is not None else None
    return holder is not None and clause is not None and re.search(rf"<[^>]*\b{_class_name(holder)}\b", clause.text()) is not None


def _is_template(node: SgNode) -> bool:
    return nearest(node, "template_declaration") is not None


def collect_overrides(sources: list[Source]) -> frozenset[str]:
    """Methods some class marks override. Their names belong to the base class."""
    return frozenset(
        _own_name(function)
        for source in map(cpp_view, sources)
        if is_cpp(source)
        for function in _all_functions(source)
        if _is_override(function)
    )


def _class_name(node: SgNode) -> str:
    name: SgNode | None = node.field("name")
    return "" if name is None else name.text()


def _members(node: SgNode) -> list[Declared]:
    """The fields and methods a class declares itself, looking inside #if and template lines."""
    body: SgNode | None = node.field("body")
    pending: list[SgNode] = list(reversed(body.children())) if body is not None else []
    found: list[Declared] = []
    while pending:
        child: SgNode = pending.pop()
        if child.kind() in ("field_declaration", "declaration", "function_definition"):
            found.extend(declared_in(child))
        elif child.kind().startswith("preproc_") or child.kind() == "template_declaration":
            pending.extend(reversed(child.children()))
    return found


def _signature(function: Declared) -> str:
    """A method's name, parameter types and constness, as an override must repeat them."""
    listed: SgNode | None = function.function.field("parameters") if function.function is not None else None
    types: list[str] = []
    for child in (
        children_of_kind(listed, "parameter_declaration", "optional_parameter_declaration") if listed is not None else []
    ):
        end: SgNode | None = child.field("declarator")
        symbols: str = re.sub(r"[^*&\[\]]", "", end.text()) if end is not None else ""
        qualifier: str = "const " if any(part.text() == "const" for part in child.children()) else ""
        types.append(f"{qualifier}{type_text(child.field('type'))}{symbols}")
    is_const: bool = function.function is not None and any(
        part.text() == "const" for part in children_of_kind(function.function, "type_qualifier")
    )
    return f"{_own_name(function)}({','.join(types)}){' const' if is_const else ''}"


def collect_virtuals(sources: list[Source]) -> frozenset[str]:
    """Every virtual method of the project's classes, as Class::name(types)."""
    names: set[str] = set()
    for source in map(cpp_view, sources):
        for node in source.nodes(*_CLASSES) if is_cpp(source) else []:
            for member in _members(node):
                if member.function is not None and "virtual" in member.words and not member.name.startswith("~"):
                    names.add(f"{_class_name(node)}::{_signature(member)}")
    return frozenset(names)


def collect_c_names(sources: list[Source]) -> frozenset[str]:
    """Functions a .h declares, which C may share."""
    return frozenset(
        function.name
        for source in sources
        if source.suffix == ".h" and cpp_view(source) is source
        for function in functions(source)
    )


# CPP001 to CPP013: types, references, casts and names.


def check_integers(source: Source, project: Project) -> Iterator[Hit]:
    """CPP001: engine widths outside required signatures."""
    fixed: set[int] = set()
    for function in _all_functions(source):
        is_required: bool = (
            has_fixed_signature(source, project, function) or _is_override(function) or "operator" in function.name
        )
        if function.function is not None and (is_required or nearest(function.statement, "linkage_specification") is not None):
            fixed.update(range(line_of(function.statement), function.function.range().end.line + 2))
    for alias in source.nodes("alias_declaration", "type_definition"):
        name: SgNode | None = alias.field("name") or alias.field("declarator")
        if name is not None and name.text() in ALIASES:
            fixed.update(range(line_of(alias), alias.range().end.line + 2))
    for node in source.nodes("primitive_type", "sized_type_specifier", "type_identifier"):
        parent: SgNode | None = node.parent()
        text: str = re.sub(r"\s+", " ", node.text())
        is_part: bool = parent is not None and parent.kind() == "sized_type_specifier"
        if not is_part and RAW_INTEGERS.match(text) and line_of(node) not in fixed:
            yield Hit("CPP001", line_of(node), f"use an engine width, u8 to u64 or i8 to i64, for {text}")


def _tested(condition: SgNode | None) -> Iterator[SgNode]:
    """The operands a condition reads as true or false."""
    node: SgNode | None = bare(condition)
    if node is None:
        return
    if node.kind() == "binary_expression" and (has_token(node, "&&") or has_token(node, "||")):
        yield from _tested(node.field("left"))
        yield from _tested(node.field("right"))
    elif node.kind() in ("identifier", "field_expression"):
        yield node


def check_conditions(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP002: only a bool is tested alone; a pointer meets nullptr and a number meets 0."""
    if not _is_modern(source):
        return
    types: Scopes = scopes(source)
    tested: list[SgNode] = [
        operand
        for node in source.nodes("unary_expression")
        if has_token(node, "!")
        for operand in _tested(node.field("argument"))
    ]
    for node in source.nodes("if_statement", "while_statement", "do_statement"):
        tested.extend(_tested(node.field("condition")))
    for operand in tested:
        name: str | None = leaf_name(operand)
        known: set[tuple[str, int, bool]] = types.known(operand)
        if known and all(0 < stars < 99 and not is_array for _, stars, is_array in known):
            yield Hit("CPP002", line_of(operand), f"compare {name} with nullptr")
        elif known and all(stars == 0 and not is_array and RAW_OR_ALIAS.match(found) for found, stars, is_array in known):
            yield Hit("CPP002", line_of(operand), f"compare {name} with 0")


def _is_rvalue(item: Declared) -> bool:
    declarator: SgNode | None = item.statement.field("declarator")
    return declarator is not None and declarator.text().startswith("&&")


def check_references(source: Source, project: Project) -> Iterator[Hit]:
    """CPP003 and CPP012: a parameter is a value or a pointer, so a write shows at the call."""
    for function in _all_functions(source):
        if _is_fixed(source, project, function) or _own_name(function) == "swap":
            continue
        # One place to read per template: the caller decides whether T is a scalar or a structure.
        is_open: bool = _is_template(function.statement)
        read: set[str] = set()
        for item in parameters(function):
            if not item.is_reference or item.is_array or _is_rvalue(item) or _STREAM.search(item.type):
                continue
            if not function.type and item.type.rsplit("::", 1)[-1] == _own_name(function):
                continue
            if is_open and item.type in read:
                continue
            read.add(item.type)
            if "const" not in item.words:
                yield Hit("CPP012", line_of(item.node), f"take {item.name} by pointer, so the write shows at the call", is_open)
            elif SCALARS.match(item.type):
                yield Hit("CPP012", line_of(item.node), f"take {item.name} by value")
            else:
                yield Hit("CPP003", line_of(item.node), f"take {item.name} as const {item.type}*, not a reference", is_open)


def check_null(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP003: nullptr where the compiler has it."""
    if _is_modern(source):
        for node in source.nodes("null"):
            if node.text() == "NULL":
                yield Hit("CPP003", line_of(node), "write nullptr, not NULL")


def check_casts(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP007: named casts only."""
    for node in source.nodes("cast_expression"):
        target: SgNode | None = node.field("type")
        value: SgNode | None = node.field("value")
        text: str = target.text() if target is not None else ""
        # (size) - 1 and (count) * 2 look like casts to the parser unless the name is known to be a type.
        is_doubtful: bool = value is not None and value.kind() in (
            "unary_expression",
            "pointer_expression",
            "parenthesized_expression",
        )
        if text == "void" or (is_doubtful and re.match(r"^\w+$", text) and not SCALARS.match(text)):
            continue
        yield Hit("CPP007", line_of(node), f"convert with static_cast<{text}>, not a C cast")
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        arguments: SgNode | None = call.field("arguments")
        # The parser reads the cast in (u8)(a + b) as a call.
        name: str = function.text().strip("() ") if function is not None else ""
        if function is None or arguments is None or not SCALARS.match(name):
            continue
        if sum(child.is_named() for child in arguments.children()) == 1:
            yield Hit(
                "CPP007",
                line_of(call),
                f"convert with static_cast<{name}>, not a {'C' if function.text() != name else 'functional'} cast",
            )


def _check_type_names(source: Source) -> Iterator[Hit]:
    names: list[SgNode] = []
    for node in source.nodes(*_CLASSES, "union_specifier", "enum_specifier"):
        name: SgNode | None = node.field("name")
        if name is not None and name.kind() == "type_identifier" and node.field("body") is not None:
            names.append(name)
    for alias in source.nodes("alias_declaration"):
        renamed: SgNode | None = alias.field("name")
        if renamed is not None and renamed.text() not in _STL_TYPES | ALIASES:
            names.append(renamed)
    for definition in source.nodes("type_definition"):
        for declarator in definition.field_children("declarator"):
            found: SgNode | None = next((node for node in walk(declarator) if node.kind() == "type_identifier"), None)
            if found is not None and found.text() not in _STL_TYPES | ALIASES:
                names.append(found)
    for parameter in source.nodes(
        "type_parameter_declaration", "variadic_type_parameter_declaration", "optional_type_parameter_declaration"
    ):
        listed: SgNode | None = child_of_kind(parameter, "type_identifier")
        if listed is not None:
            names.append(listed)
    for name in names:
        if not _PASCAL.match(name.text()) and nearest(name, "linkage_specification", "ERROR") is None:
            yield Hit("CPP010", line_of(name), f"name the type {name.text()} in PascalCase with no _t")
    for space in source.nodes("namespace_definition"):
        title: SgNode | None = space.field("name")
        if title is not None and title.text() != "std" and not all(_PASCAL.match(part) for part in title.text().split("::")):
            yield Hit("CPP010", line_of(title), f"name the namespace {title.text()} in PascalCase")


def _value_name_problem(item: Declared) -> str | None:
    """What to do about a variable's name, or None."""
    name: str = item.name
    if "constexpr" in item.words:
        return None if UPPER.match(name) else f"name the constant {name} in UPPER_SNAKE"
    if re.match(r"^m_\w", name):
        return f"drop the m_ prefix from {name}"
    if re.search(r"[A-Za-z0-9]_$", name):
        return f"drop the trailing underscore from {name}"
    if SNAKE.match(name) or ("const" in item.words and UPPER.match(name)):
        return None
    return f"name {name} in snake_case"


def check_names(source: Source, project: Project) -> Iterator[Hit]:
    """CPP010: one form for each kind of name."""
    yield from _check_type_names(source)
    fixed_lines: set[int] = set()
    for function in _all_functions(source):
        is_constructor: bool = not function.type
        if _is_fixed(source, project, function) and function.function is not None:
            fixed_lines.update(range(line_of(function.function), function.function.range().end.line + 2))
        elif not is_constructor and function.node.kind() != "qualified_identifier" and not SNAKE.match(function.name):
            yield Hit("CPP010", line_of(function.node), f"name the function {function.name} in snake_case")
    for item in variables(source):
        if (
            "extern" in item.words
            or item.node.kind() not in ("identifier", "field_identifier")
            or nearest(item.statement, "ERROR", "linkage_specification")
        ):
            continue
        parent: SgNode | None = item.statement.parent()
        if (parent is not None and parent.kind() in ("template_declaration", "template_parameter_list")) or (
            item.is_parameter and line_of(item.node) in fixed_lines
        ):
            continue
        problem: str | None = _value_name_problem(item)
        if problem is not None:
            yield Hit("CPP010", line_of(item.node), problem)


def check_self(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP010: no this-> outside templates, one spelling for a class's private fields, and return types first."""
    for access in source.nodes("field_expression"):
        owner: SgNode | None = access.field("argument")
        if owner is not None and owner.kind() == "this" and not _is_template(access):
            yield Hit("CPP010", line_of(access), f"write {access.text().split('->', 1)[-1]} without this->")
    for node in source.nodes("class_specifier"):
        hidden: list[Declared] = _private_fields(node)
        if any(field.name.startswith("private_") for field in hidden):
            for field in hidden:
                if not field.name.startswith("private_"):
                    yield Hit(
                        "CPP010",
                        line_of(field.node),
                        f"name {field.name} private_{field.name}, like the class's other private fields",
                    )
    for trailing in source.nodes("trailing_return_type"):
        parent: SgNode | None = trailing.parent()
        if parent is None or parent.kind() != "function_declarator" or _is_template(trailing) or "decltype" in trailing.text():
            continue
        if nearest(trailing, "lambda_expression") is None or nearest(trailing, "function_definition") is None:
            yield Hit("CPP010", line_of(trailing), "write the return type first, not after an arrow")


def _private_fields(node: SgNode) -> list[Declared]:
    body: SgNode | None = node.field("body")
    is_private: bool = True
    found: list[Declared] = []
    for child in body.children() if body is not None else []:
        if child.kind() == "access_specifier":
            is_private = child.text().startswith("private")
        elif child.kind() == "field_declaration" and is_private:
            found.extend(
                item for item in declared_in(child) if item.function is None and not {"static", "constexpr"} & item.words
            )
    return found


def check_callables(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP010: a template parameter the body calls is named for its job, ending in Function."""
    for template in source.nodes("template_declaration"):
        listed: SgNode | None = template.field("parameters")
        definition: SgNode | None = child_of_kind(template, "function_definition")
        if listed is None or definition is None:
            continue
        names: dict[str, SgNode] = {
            name.text(): name
            for item in children_of_kind(listed, "type_parameter_declaration")
            if (name := child_of_kind(item, "type_identifier"))
        }
        called: set[str] = {
            callee.text()
            for node in walk(definition)
            if node.kind() == "call_expression" and (callee := node.field("function")) is not None
        }
        for function in declared_in(definition):
            for item in parameters(function) if function.function is not None else []:
                if item.type in names and item.name in called and not item.type.endswith("Function"):
                    yield Hit(
                        "CPP010",
                        line_of(names[item.type]),
                        f"name {item.type} for what it does, ending in Function, such as VisitFunction",
                    )


def check_outputs(source: Source, project: Project) -> Iterator[Hit]:
    """CPP011: a pointer to one scalar ends in _ptr."""
    for function in functions(source):
        if not _is_fixed(source, project, function):
            yield from scalar_pointer_reviews(source, function)


def check_wrappers(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP013: no renamed scalar and no struct around one."""
    aliases: list[tuple[SgNode, SgNode]] = []
    for alias in source.nodes("alias_declaration"):
        name: SgNode | None = alias.field("name")
        target: SgNode | None = alias.field("type")
        if name is not None and target is not None:
            aliases.append((name, target))
    for definition in source.nodes("type_definition"):
        renamed: SgNode | None = definition.field("type")
        aliases.extend(
            (name, renamed)
            for name in definition.field_children("declarator")
            if renamed is not None and name.kind() == "type_identifier"
        )
    names: list[str] = [name.text() for name, _ in aliases]
    for name, target in aliases:
        is_plain: bool = SCALARS.match(target.text()) is not None and name.text() not in ALIASES | _STL_TYPES
        # A name defined twice in one file is chosen by an #if, so it does more than rename.
        if (
            is_plain
            and names.count(name.text()) == 1
            and not _is_template(name)
            and nearest(name, "linkage_specification") is None
        ):
            yield Hit(
                "CPP013", line_of(name), f"{name.text()} only renames {target.text()}; use {target.text()} and name the variable"
            )
    for node in source.nodes(*_CLASSES):
        body: SgNode | None = node.field("body")
        if body is None or _is_template(node) or child_of_kind(node, "base_class_clause") is not None:
            continue
        content: list[SgNode] = [
            child for child in body.children() if child.is_named() and child.kind() not in ("comment", "access_specifier")
        ]
        fields: list[Declared] = (
            list(declared_in(content[0])) if len(content) == 1 and content[0].kind() == "field_declaration" else []
        )
        if len(fields) == 1 and fields[0].is_plain and SCALARS.match(fields[0].type) and _class_name(node):
            yield Hit("CPP013", line_of(node), f"{_class_name(node)} holds one value; use {fields[0].type} and name the variable")


# CPP014 to CPP027: sets, constants, memory, failure, linkage and representation.


def check_enums(source: Source, project: Project) -> Iterator[Hit]:
    """CPP014, CPP015 and CPP017: scoped, sized enums whose values do not repeat the name, and typed constants."""
    is_modern: bool = _is_modern(source)
    for enumeration in enums(source):
        if nearest(enumeration.node, "linkage_specification") is None:
            yield from _enum_problems(source, project, enumeration, is_modern=is_modern)


def _enum_problems(source: Source, project: Project, enumeration: Enumeration, *, is_modern: bool) -> Iterator[Hit]:
    line: int = line_of(enumeration.node)
    name: str | None = enumeration.name
    if name is None:
        if is_modern:
            yield Hit("CPP017", line, "write these constants as static constexpr with their types, not an unnamed enum")
        elif not is_excerpt(source) and not has_comment_at(source, line):
            yield Hit("CPP017", line, "say in a comment what this unnamed enum is")
        return
    if not enumeration.is_scoped:
        if is_modern:
            yield Hit("CPP014", line, f"make {name} a scoped enum with its width: enum class {name} : u8")
        return
    if enumeration.width is None:
        yield Hit("CPP014", line, f"state the width: enum class {name} : u8")
    elif name not in project.fact("c_size_asserts") and not is_excerpt(source):
        yield Hit("CPP014", line, f'add static_assert(sizeof({name}) == 1, "...") with its size after the enum')
    for enumerator in enumeration.enumerators:
        value: SgNode | None = enumerator.field("name")
        if value is not None and value.text().startswith(f"{upper_snake(name)}_"):
            yield Hit("CPP015", line_of(value), f"drop the prefix: {name}::{value.text().removeprefix(upper_snake(name) + '_')}")
        elif value is not None and value.text() == "COUNT" and enumerator != enumeration.enumerators[-1]:
            yield Hit("CPP015", line_of(value), "put COUNT last")


def check_allocation(source: Source, project: Project) -> Iterator[Hit]:
    """CPP020: a game allocates in platform setup only."""
    if is_platform(source, project) or is_tool(source):
        return
    found: list[tuple[int, str]] = [(line_of(call), name) for call, name in allocation_calls(source)]
    for node in source.nodes("new_expression"):
        placement: SgNode = node.children()[1]
        if placement.kind() != "argument_list" or "nothrow" in placement.text():
            found.append((line_of(node), "new"))
    found.extend((line_of(node), "delete") for node in source.nodes("delete_expression"))
    if project.fact("c_game_code"):
        for line, name in found:
            yield Hit("CPP020", line, f"use a pool reserved in platform setup instead of {name}")
    elif found:
        line, name = min(found)
        yield Hit("CPP020", line, f"confirm {name} here never runs during play", is_review=True)


def check_optionals(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP021: an optional is read with has_value() and *."""
    is_optional: re.Pattern[str] = re.compile(r"^(?:std::)?optional<")
    types: Scopes = scopes(source)
    returning: dict[str, set[bool]] = {}
    for function in _all_functions(source):
        returning.setdefault(_own_name(function), set()).add(is_optional.match(function.type) is not None and function.stars == 0)
    for call in source.nodes("call_expression"):
        function_node: SgNode | None = call.field("function")
        field: SgNode | None = (
            function_node.field("field") if function_node is not None and function_node.kind() == "field_expression" else None
        )
        owner: SgNode | None = function_node.field("argument") if function_node is not None and field is not None else None
        if owner is None or field is None or field.text() != "value":
            continue
        callee: SgNode | None = owner.field("function") if owner.kind() == "call_expression" else None
        known: set[tuple[str, int, bool]] = types.known(owner)
        is_from_call: bool = callee is not None and returning.get(callee.text().rsplit("::", 1)[-1]) == {True}
        if is_from_call or (known and all(is_optional.match(found) for found, _, _ in known)):
            yield Hit("CPP021", line_of(field), "check has_value() and read with *, not .value()")


def check_linkage(source: Source, project: Project) -> Iterator[Hit]:
    """CPP023: named namespaces, and () for no parameters outside the headers C shares."""
    for space in source.nodes("namespace_definition"):
        if space.field("name") is None:
            yield Hit("CPP023", line_of(space), "name the namespace for the file, and make its functions and variables static")
    shared: frozenset[str] = project.fact("cpp_c_names")
    for function in _all_functions(source):
        listed: SgNode | None = function.function.field("parameters") if function.function is not None else None
        if listed is None or re.sub(r"\s", "", listed.text()) != "(void)" or _own_name(function) in shared | ENTRY_POINTS:
            continue
        if nearest(function.statement, "linkage_specification") is None:
            yield Hit("CPP023", line_of(function.node), f"write {_own_name(function)}() for no parameters")


def _cast_type(call: SgNode, name: str) -> SgNode | None:
    """The type inside name<type>(...), or None when the call is something else."""
    function: SgNode | None = call.field("function") if call.kind() == "call_expression" else None
    title: SgNode | None = function.field("name") if function is not None and function.kind() == "template_function" else None
    arguments: SgNode | None = (
        function.field("arguments") if function is not None and title is not None and title.text() == name else None
    )
    return None if arguments is None else child_of_kind(arguments, "type_descriptor")


def _operand(call: SgNode) -> SgNode | None:
    arguments: SgNode | None = call.field("arguments")
    return None if arguments is None else bare(next((child for child in arguments.children() if child.is_named()), None))


def check_retyped_pointers(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP026, CPP039 and CPP049: bits are copied, bytes are decoded, and addresses come from a helper."""
    types: Scopes = scopes(source)
    for call in source.nodes("call_expression"):
        target: SgNode | None = _cast_type(call, "reinterpret_cast")
        value: SgNode | None = _operand(call) if target is not None else None
        if target is None or value is None or child_of_kind(target, "abstract_pointer_declarator") is None:
            continue
        if value.kind() == "number_literal":
            if value.text() not in ("0", "0u") and "address" not in source.name and not is_test(source):
                yield Hit("CPP039", line_of(call), "get this hardware address from the console's address helper")
            continue
        parent: SgNode | None = call.parent()
        if parent is None or parent.kind() != "pointer_expression" or not has_token(parent, "*"):
            continue
        is_offset: bool = value.kind() == "binary_expression"
        base: SgNode | None = bare(value.field("left")) if is_offset else value
        known: set[tuple[str, int, bool]] = types.known(base)
        is_address: bool = value.kind() == "pointer_expression" and has_token(value, "&")
        is_pointer: bool = bool(known) and all((stars > 0 or is_array) and found != "void" for found, stars, is_array in known)
        # Storage for an object built in place is read back this way, so a class type proves nothing.
        is_scalar: bool = SCALARS.match(type_text(target.field("type"))) is not None
        if is_scalar and (is_address or is_pointer):
            message: str = (
                "assemble the value from its bytes in the format's order"
                if is_offset
                else "copy the bits with std::bit_cast or std::memcpy"
            )
            yield Hit("CPP049" if is_offset else "CPP026", line_of(parent), f"{message}, not a reinterpreted pointer")


def check_initializers(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP027: braces initialize a scalar, and a reset names every field."""
    if _is_modern(source):
        for item in variables(source):
            if item.is_field or item.is_parameter or item.is_array or item.is_reference or item.is_callback or item.value is None:
                continue
            declarator: SgNode | None = next((node for node in item.node.ancestors() if node.kind() == "init_declarator"), None)
            if (
                declarator is not None
                and has_token(declarator, "=")
                and (item.stars or SCALARS.match(item.type))
                and item.type != "auto"
            ):
                yield Hit("CPP027", line_of(item.node), f"initialize {item.name} with braces: {item.name} {{...}}")
    for call in memset_targets(source):
        yield Hit("CPP027", line_of(call), "reset the object by naming every field, not with memset")


# CPP032 and CPP034: what C++ adds to the form.


def check_form(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP032 and CPP034: a space before braces, tight calls, aligned labels, indented namespaces and no padded columns."""
    text: str = source.text
    lines: list[str] = source.lines
    for node in source.nodes("compound_literal_expression", "init_declarator", "field_declaration"):
        value: SgNode | None = node.field("default_value") if node.kind() == "field_declaration" else node.field("value")
        if value is not None and value.kind() == "initializer_list" and re.match(r"[\w>\]]", text[value.range().start.index - 1]):
            yield Hit("CPP032", line_of(value), "put a space before the brace initializer")
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        arguments: SgNode | None = call.field("arguments")
        if function is None or arguments is None:
            continue
        if re.match(r"^ +$", text[function.range().end.index : arguments.range().start.index]):
            yield Hit("CPP032", line_of(call), "keep the call tight: no space before its parenthesis")
    for switch in source.nodes("switch_statement"):
        body: SgNode | None = switch.field("body")
        margin: int = len(lines[line_of(switch) - 1]) - len(lines[line_of(switch) - 1].lstrip())
        for case in children_of_kind(body, "case_statement") if body is not None else []:
            if lines[line_of(case) - 1][: case.range().start.column].strip() == "" and case.range().start.column != margin:
                yield Hit("CPP032", line_of(case), "align the case label with its switch")
    for space in source.nodes("namespace_definition"):
        listed: SgNode | None = space.field("body")
        for child in listed.children() if listed is not None else []:
            is_code: bool = (
                child.is_named() and child.kind() != "comment" and not child.kind().startswith("preproc_") and child.text() != ";"
            )
            is_first: bool = lines[line_of(child) - 1][: child.range().start.column].strip(" ") == ""
            if is_code and is_first and child.range().start.column != space.range().start.column + 4:
                yield Hit("CPP032", line_of(child), "indent the namespace's body four spaces")
    for item in variables(source):
        kind: SgNode | None = item.statement.field("type")
        declarator: SgNode | None = item.statement.field("declarator")
        if kind is None or declarator is None:
            continue
        gap: str = text[kind.range().end.index : declarator.range().start.index]
        if re.match(r"^ {2,}$", gap) or re.search(rf"\b{re.escape(item.name)} {{2,}}=", item.statement.text()):
            yield Hit("CPP034", line_of(item.node), "use one space, not columns lined up with spaces")


# CPP040 to CPP048: what C has no word for.


def check_classes(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP040 and CPP041: the public section first, and one owner for what a destructor releases."""
    for node in source.nodes("class_specifier"):
        body: SgNode | None = node.field("body")
        name: str = _class_name(node)
        has_private: bool = False
        is_private: bool = True
        for child in body.children() if body is not None else []:
            if child.kind() == "access_specifier":
                is_private = not child.text().startswith("public")
                if not is_private and has_private:
                    yield Hit("CPP040", line_of(child), f"put {name}'s public section before its private one", is_review=True)
                    break
            elif child.kind() in ("field_declaration", "function_definition", "declaration"):
                has_private = has_private or is_private
        members: list[Declared] = _members(node)
        destructor: Declared | None = next((member for member in members if member.name.startswith("~")), None)
        if destructor is None or "virtual" in destructor.words or not name:
            continue
        written: SgNode | None = destructor.statement.field("body")
        is_empty: bool = child_of_kind(destructor.statement, "default_method_clause") is not None or (
            written is not None and not any(child.is_named() for child in written.children())
        )
        copies: bool = any(
            member.function is not None and re.search(rf"\b{name}\s*(?:const\s*)?&", member.function.text()) for member in members
        )
        if not is_empty and not copies and child_of_kind(node, "base_class_clause") is None:
            yield Hit("CPP041", line_of(node), f"delete copying if {name} owns what its destructor releases", is_review=True)


def _is_unnameable(value: SgNode | None) -> bool:
    """Whether a value's type has no name to write, such as a lambda, a view or a bound call."""
    if value is None:
        return False
    return (
        any(node.kind() == "lambda_expression" for node in walk(value))
        or re.search(r"\bviews::|\bstd::(?:bind|ranges)\b", value.text()) is not None
    )


def check_deduced(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP042: auto only where a type has no name."""
    for node in source.nodes("placeholder_type_specifier"):
        parent: SgNode | None = node.parent()
        if parent is None or node.text() != "auto" or nearest(node, "ERROR") is not None:
            continue
        kind: str = parent.kind()
        if kind in ("declaration", "for_range_loop", "condition_declaration", "init_statement"):
            is_bound: bool = any(
                part.kind() == "structured_binding_declarator"
                for child in parent.field_children("declarator")
                for part in walk(child)
            )
            declarator: SgNode | None = parent.field("declarator")
            value: SgNode | None = (
                declarator.field("value")
                if declarator is not None and declarator.kind() == "init_declarator"
                else parent.field("value")
            )
            is_function: bool = any(item.function is not None for item in declared_in(parent))
            if (
                not is_bound
                and not is_function
                and not _is_unnameable(value)
                and not _is_unnameable(parent.field("right") if kind == "for_range_loop" else None)
            ):
                yield Hit("CPP042", line_of(node), "write the type instead of auto")
        elif kind == "function_definition":
            returned: list[SgNode] = [part for part in walk(parent) if part.kind() == "return_statement"]
            has_arrow: bool = any(
                part.kind() == "trailing_return_type" for child in parent.field_children("declarator") for part in walk(child)
            )
            if not has_arrow and not _is_template(node) and not any(_is_unnameable(part) for part in returned):
                yield Hit("CPP042", line_of(node), "write the return type instead of auto")


def check_conversions(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP042: a constructor that takes one argument is explicit."""
    for node in source.nodes(*_CLASSES):
        name: str = _class_name(node)
        for member in _members(node):
            listed: SgNode | None = (
                member.function.field("parameters") if member.function is not None and member.name == name else None
            )
            if (
                listed is None
                or any(word.startswith("explicit") for word in member.words)
                or child_of_kind(member.statement, "delete_method_clause")
            ):
                continue
            taken: list[SgNode] = [child for child in listed.children() if child.is_named() and child.kind() != "comment"]
            required: int = sum(child.kind() == "parameter_declaration" for child in taken)
            if not taken or required > 1 or any("variadic" in child.kind() for child in taken) or taken[0].text() == "void":
                continue
            first: str = type_text(taken[0].field("type"))
            if first.rsplit("::", 1)[-1] != name and "initializer_list" not in first:
                yield Hit("CPP042", line_of(member.node), f"mark this {name} constructor explicit")


def check_abstractions(source: Source, project: Project) -> Iterator[Hit]:
    """CPP044: named captures, marked overrides, and no using namespace in a header."""
    for capture in source.nodes("lambda_default_capture"):
        yield Hit("CPP044", line_of(capture), f"name each capture instead of [{capture.text()}]")
    if source.suffix in HEADER_SUFFIXES:
        for using in source.nodes("using_declaration"):
            if has_token(using, "namespace") and is_file_scope(using):
                yield Hit("CPP044", line_of(using), "keep using namespace out of headers")
    virtuals: frozenset[str] = project.fact("cpp_virtuals")
    for node in source.nodes(*_CLASSES):
        clause: SgNode | None = child_of_kind(node, "base_class_clause")
        bases: list[str] = (
            [part.text().rsplit("::", 1)[-1] for part in clause.children() if part.is_named()] if clause is not None else []
        )
        for member in _members(node) if bases else []:
            if member.function is None or _is_override(member) or "static" in member.words:
                continue
            base: str | None = next((base for base in bases if f"{base}::{_signature(member)}" in virtuals), None)
            if base is not None:
                yield Hit("CPP044", line_of(member.node), f"mark {member.name} override; it replaces {base}'s virtual method")


def check_exceptions(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP045: exceptions and type information stay in one marked adapter."""
    advice: str = "return the failure, or keep this in the one adapter file and say so in an allowance"
    for node in source.nodes("throw_statement", "try_statement"):
        yield Hit("CPP045", line_of(node), f"no {node.kind().split('_')[0]}: {advice}")
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        if _cast_type(call, "dynamic_cast") is not None or (function is not None and function.text() == "typeid"):
            yield Hit("CPP045", line_of(call), "no run-time type information: store the kind in the object or use its interface")


def check_packing(source: Source, _project: Project) -> Iterator[Hit]:
    """CPP048: no packing switch that outlives its record."""
    if re.search(r"#\s*pragma\s+pack\s*\(\s*(?:push|pop|\))", source.text):
        return
    for call in source.nodes("preproc_call"):
        if re.match(r"^#\s*pragma\s+pack\s*\(\s*\d", call.text()):
            yield Hit(
                "CPP048", line_of(call), "assert the record's offsets and size instead of switching packing for the whole file"
            )


CHECKS: Final[tuple[Check, ...]] = (
    *SHARED,
    check_integers,
    check_conditions,
    check_references,
    check_null,
    check_casts,
    check_names,
    check_self,
    check_callables,
    check_outputs,
    check_wrappers,
    check_enums,
    check_allocation,
    check_optionals,
    check_linkage,
    check_retyped_pointers,
    check_initializers,
    check_form,
    check_classes,
    check_deduced,
    check_conversions,
    check_abstractions,
    check_exceptions,
    check_packing,
)
FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    "cpp_overrides": collect_overrides,
    "cpp_virtuals": collect_virtuals,
    "cpp_c_names": collect_c_names,
}
