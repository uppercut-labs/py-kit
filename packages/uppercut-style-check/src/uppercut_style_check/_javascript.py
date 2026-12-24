"""JavaScript: rules JS001 to JS029, with JSDoc as the written contract."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from ast_grep_py import SgNode

from ._model import Check, Hit, Source, has_token, line_of, nearest
from ._project import Project
from ._typescript import (
    FUNCTION_VALUES,
    DocTag,
    arguments_of,
    bare,
    chain_root,
    doc_of,
    doc_tags,
    find_claimed_json,
    find_emoji,
    find_file_name,
    find_function_forms,
    find_groundless_classes,
    find_mutated_consts,
    find_open_exports,
    find_partial_switches,
    find_suppressions,
    find_type_names,
    find_unowned_promises,
    find_value_names,
    last_name,
    named_children,
    parameters_of,
)

_WHOLE_CONTRACT: Final[frozenset[str]] = frozenset({"type", "satisfies", "overload", "inheritdoc", "override"})


def _missing_tags(function: SgNode, name: str, tags: tuple[DocTag, ...]) -> list[str]:
    """The JSDoc tags a function still needs for its parameters and result."""
    documented: list[str] = [tag.target for tag in tags if tag.name == "param" and tag.type and "." not in tag.target]
    parameters: list[SgNode] = parameters_of(function)
    missing: list[str] = []
    for position, parameter in enumerate(parameters):
        pattern: SgNode = parameter.field("pattern") or parameter
        inline: SgNode | None = parameter.prev()
        if inline is not None and inline.kind() == "comment" and any(tag.name == "type" for tag in doc_tags(inline.text())):
            continue
        shown: str = pattern.text().lstrip(".")
        if pattern.kind() in ("identifier", "rest_pattern"):
            if shown not in documented:
                missing.append(f"@param {{T}} {shown}")
        elif position >= len(documented):
            missing.append("@param {T} options")
    has_result: bool = any(tag.name in ("return", "returns", "type") and tag.type for tag in tags)
    if not has_result and name != "constructor" and not has_token(function, "set"):
        missing.append("@returns {T}")
    return missing


def check_functions(source: Source, _project: Project) -> Iterator[Hit]:
    """JS002: JSDoc types for every parameter and result."""
    for function in source.nodes("function_declaration", "generator_function_declaration", "method_definition"):
        owner: SgNode | None = function.parent()
        # An object's method takes its contract from the type of the object.
        if function.kind() == "method_definition" and (owner is None or owner.kind() != "class_body"):
            continue
        tags: tuple[DocTag, ...] = doc_of(function)
        if any(tag.name in _WHOLE_CONTRACT for tag in tags):
            continue
        name: SgNode | None = function.field("name")
        shown: str = name.text() if name is not None else "this function"
        missing: list[str] = _missing_tags(function, shown, tags)
        if missing:
            yield Hit("JS002", line_of(name or function), f"write {' and '.join(missing)} for {shown}")


def _is_loaded_module(value: SgNode) -> bool:
    """Whether a value comes from require(...) or import(...), which carry their own types."""
    node: SgNode = bare(value)
    while node.kind() in ("member_expression", "call_expression"):
        function: SgNode | None = node.field("function") if node.kind() == "call_expression" else None
        if function is not None and (function.kind() == "import" or function.text() == "require"):
            return True
        target: SgNode | None = function or node.field("object")
        if target is None:
            return False
        node = bare(target)
    return False


def check_values(source: Source, _project: Project) -> Iterator[Hit]:
    """JS003: @type on variables and fields, and a contract on every named function value."""
    for declarator in source.nodes("variable_declarator", "public_field_definition"):
        value: SgNode | None = declarator.field("value")
        name: SgNode | None = declarator.field("name")
        # A comment inside a for header is legal, but nobody reads a contract there.
        if (
            name is None
            or nearest(declarator, "for_statement", "statement_block", "class_body", "program", "switch_body") is None
        ):
            continue
        declaration: SgNode | None = declarator.parent()
        around: SgNode | None = declaration.parent() if declaration is not None else None
        if around is not None and around.kind() == "for_statement":
            continue
        shown: str = name.text() if name.kind() in ("identifier", "property_identifier") else "the whole pattern"
        tags: tuple[DocTag, ...] = doc_of(value or declarator)
        if any(tag.name in ("type", "satisfies") and tag.type for tag in tags) or (
            value is not None and _is_loaded_module(value)
        ):
            continue
        if value is not None and bare(value).kind() == "class":
            continue
        if value is not None and value.kind() in FUNCTION_VALUES:
            missing: list[str] = _missing_tags(value, shown, tags)
            if missing:
                yield Hit("JS003", line_of(declarator), f"write {' and '.join(missing)} for {shown}")
        else:
            yield Hit("JS003", line_of(declarator), f"write /** @type {{T}} */ for {shown}")


_VAGUE_TYPE: Final[re.Pattern[str]] = re.compile(r"(?<![\w.$])(?:Object(?!\s*\.?<)|Function|any)(?![\w$])|^\*$|<\*>|\*\[\]")
_QUOTED: Final[re.Pattern[str]] = re.compile(r"\"[^\"]*\"|'[^']*'|`[^`]*`")
_SCALAR: Final[re.Pattern[str]] = re.compile(r"^(?:string|number|boolean|bigint|symbol)$")


def check_documented_types(source: Source, _project: Project) -> Iterator[Hit]:
    """JS003 and JS008: JSDoc names real types, and a typedef says more than its primitive."""
    for comment in source.nodes("comment"):
        tags: tuple[DocTag, ...] = doc_tags(comment.text())
        for tag in tags:
            if tag.name == "typedef" and _SCALAR.match(tag.type):
                yield Hit("JS008", line_of(comment), f"{tag.target or 'this typedef'} allows every {tag.type}; use {tag.type}")
            if tag.type == "Object" and (
                tag.name == "typedef" or any(other.target.startswith(f"{tag.target}.") for other in tags)
            ):
                # {Object} followed by its fields is how JSDoc spells a record.
                continue
            vague: re.Match[str] | None = _VAGUE_TYPE.search(_QUOTED.sub('""', tag.type))
            if vague is not None:
                offset: int = max(comment.text().find(f"{{{tag.type}}}"), 0)
                line: int = line_of(comment) + comment.text().count("\n", 0, offset)
                yield Hit("JS003", line, f"write the real type instead of {vague[0].strip('<>[]')}")


def check_bindings(source: Source, _project: Project) -> Iterator[Hit]:
    """JS005: const holds what nothing changes."""
    yield from find_mutated_consts(source, "JS005")


def check_switches(source: Source, _project: Project) -> Iterator[Hit]:
    """JS007: complete consumers call assertNever."""
    yield from find_partial_switches(source, "JS007")


def check_unknown(source: Source, _project: Project) -> Iterator[Hit]:
    """JS010: a cast around JSON.parse checks nothing."""
    yield from find_claimed_json(source, "JS010")


def check_function_forms(source: Source, _project: Project) -> Iterator[Hit]:
    """JS012: declarations for named behavior, arrows for values."""
    yield from find_function_forms(source, "JS012")


def check_classes(source: Source, _project: Project) -> Iterator[Hit]:
    """JS013: classes are for continuing runtime owners."""
    yield from find_groundless_classes(source, "JS013")


def check_promises(source: Source, _project: Project) -> Iterator[Hit]:
    """JS016: detached work has a failure owner."""
    yield from find_unowned_promises(source, "JS016")


def check_suppressions(source: Source, _project: Project) -> Iterator[Hit]:
    """JS023: suppressions are narrow and explained."""
    yield from find_suppressions(source, "JS023")


_PROCESS_MODULE: Final[re.Pattern[str]] = re.compile(r"""["'](?:node:)?child_process["']""")
_PROCESS_OWNER: Final[re.Pattern[str]] = re.compile(r"^(?:cp|child_?process)$", re.IGNORECASE)
_LITERALS: Final[frozenset[str]] = frozenset({"string", "number", "true", "false"})


def _is_built_text(node: SgNode) -> bool:
    """Whether a string is put together from values: a template with substitutions, or a concatenation."""
    if node.kind() == "template_string":
        return any(child.kind() == "template_substitution" for child in node.children())
    if node.kind() != "binary_expression" or not has_token(node, "+"):
        return False
    return any(
        part.kind() != "string" and (part.kind() != "binary_expression" or _is_built_text(part)) for part in named_children(node)
    )


def check_commands(source: Source, _project: Project) -> Iterator[Hit]:
    """JS025: programs get an argument array, not a sentence for a shell."""
    if not _PROCESS_MODULE.search(source.text):
        return
    for call in source.nodes("call_expression"):
        function: SgNode | None = call.field("function")
        arguments: list[SgNode] = arguments_of(call)
        if function is None or not arguments:
            continue
        if function.kind() == "member_expression" and not _PROCESS_OWNER.match(chain_root(function).text()):
            continue
        name: str = last_name(function)
        if name in ("exec", "execSync") and _is_built_text(arguments[0]):
            safer: str = "execFile" if name == "exec" else "execFileSync"
            advice: str = f"pass the arguments as an array to {safer}; do not build a command line"
            yield Hit("JS025", line_of(call), advice)
        elif name in ("spawn", "spawnSync", "execFile", "execFileSync"):
            options: SgNode = arguments[-1]
            has_shell: bool = options.kind() == "object" and re.search(r"\bshell:\s*true\b", options.text()) is not None
            given: list[SgNode] = [
                part
                for argument in arguments[:-1]
                for part in (named_children(argument) if argument.kind() == "array" else [argument])
            ]
            if has_shell and any(part.kind() not in _LITERALS for part in given):
                yield Hit("JS025", line_of(call), "drop shell: true; with it these arguments are read as shell text")


def check_modules(source: Source, _project: Project) -> Iterator[Hit]:
    """JS026: named exports, usual casing and kebab-case files."""
    yield from find_open_exports(source, "JS026")
    yield from find_value_names(source, "JS026")
    yield from find_type_names(source, "JS026")
    yield from find_file_name(source, "JS026")


def check_emoji(source: Source, _project: Project) -> Iterator[Hit]:
    """JS029: no emoji. A component file reports the React guide's own rule."""
    if source.suffix != ".jsx":
        yield from find_emoji(source, "JS029")


CHECKS: Final[tuple[Check, ...]] = (
    check_functions,
    check_values,
    check_documented_types,
    check_bindings,
    check_switches,
    check_unknown,
    check_function_forms,
    check_classes,
    check_promises,
    check_suppressions,
    check_commands,
    check_modules,
    check_emoji,
)
