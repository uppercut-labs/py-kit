"""Rust: rules RS001 to RS036."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Final

from ast_grep_py import SgNode

from ._model import Check, Hit, Source, child_of_kind, children_of_kind, has_token, line_of, nearest, walk
from ._names import SNAKE, UPPER, category_name, has_shouted_acronym, silo_folder, vague_owner
from ._project import Project

_SCALAR: Final[re.Pattern[str]] = re.compile(r"^(?:String|&(?:'\w+ )?str|bool|char|[iu](?:8|16|32|64|128|size)|f(?:32|64))$")
_NUMBER: Final[re.Pattern[str]] = re.compile(r"^(?:[iu](?:8|16|32|64|128|size)|f(?:32|64))$")
_SPAWN: Final[frozenset[str]] = frozenset({"spawn", "spawn_blocking", "spawn_local"})
_LOCKS: Final[frozenset[str]] = frozenset({"lock", "read", "write"})


def _is_in_test(source: Source, node: SgNode) -> bool:
    """Whether a node sits in test code: a test file, a #[cfg(test)] module or a #[test] function."""
    if source.is_test or source.path.startswith("examples/") or "/examples/" in source.path:
        return True
    for ancestor in (node, *node.ancestors()):
        if ancestor.kind() not in ("mod_item", "function_item"):
            continue
        previous: SgNode | None = ancestor.prev()
        while previous is not None and previous.kind() in ("attribute_item", "line_comment", "block_comment"):
            if previous.kind() == "attribute_item" and re.search(r"\btest\b", previous.text()):
                return True
            previous = previous.prev()
    return False


def _has_comment_beside(source: Source, line: int, pattern: str = r"//|/\*") -> bool:
    """Whether a comment explains a line: on the line itself, or directly above it."""
    lines: list[str] = source.lines
    if re.search(pattern, lines[line - 1]):
        return True
    above: int = line - 2
    while above >= 0 and re.match(r"\s*(?://|/\*|\*|#\[)", lines[above]):
        if re.search(pattern, lines[above]):
            return True
        above -= 1
    return False


def _method(call: SgNode) -> tuple[SgNode, SgNode] | None:
    """The receiver and the method name of a call such as value.unwrap(), or None."""
    function: SgNode | None = call.field("function")
    if function is None or function.kind() != "field_expression":
        return None
    receiver: SgNode | None = function.field("value")
    name: SgNode | None = function.field("field")
    return None if receiver is None or name is None else (receiver, name)


def _takes_lock(call: SgNode) -> bool:
    """Whether a call is one of lock(), read() and write() without arguments."""
    method: tuple[SgNode, SgNode] | None = _method(call) if call.kind() == "call_expression" else None
    arguments: SgNode | None = call.field("arguments")
    return method is not None and method[1].text() in _LOCKS and arguments is not None and arguments.text() == "()"


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """RS001: a type on every simple binding and a result on every function."""
    for binding in source.nodes("let_declaration"):
        pattern: SgNode | None = binding.field("pattern")
        value: SgNode | None = binding.field("value")
        if binding.field("type") is not None or pattern is None or pattern.kind() != "identifier":
            continue
        # A closure, a future and an iterator over a closure have types that cannot be written.
        if value is not None and any(node.kind() in ("closure_expression", "async_block") for node in walk(value)):
            continue
        yield Hit("RS001", line_of(binding), f"write the type: let {pattern.text()}: T")
    for function in source.nodes("function_item", "function_signature_item"):
        name: SgNode | None = function.field("name")
        if function.field("return_type") is None and name is not None and nearest(function, "macro_definition") is None:
            yield Hit("RS001", line_of(function), f"write the result of {name.text()}, -> () when there is none")


def check_closures(source: Source, _project: Project) -> Iterator[Hit]:
    """RS010: closures show their inputs and output."""
    for closure in source.nodes("closure_expression"):
        parameters: SgNode | None = closure.field("parameters")
        untyped: list[str] = [
            child.text()
            for child in (parameters.children() if parameters else [])
            if child.is_named() and child.kind() != "parameter"
        ]
        if untyped:
            yield Hit("RS010", line_of(closure), f"write the type of the closure parameter {untyped[0]}")
        elif closure.field("return_type") is None:
            yield Hit("RS010", line_of(closure), "write the closure's result: |value: T| -> U { ... }")


def collect_enums(sources: list[Source]) -> frozenset[str]:
    """The enums this crate declares, whose variants it can list in full."""
    names: set[str] = set()
    for source in sources:
        if source.suffix == ".rs":
            names.update(name.text() for item in source.nodes("enum_item") if (name := item.field("name")) is not None)
    return frozenset(names)


def check_matches(source: Source, project: Project) -> Iterator[Hit]:
    """RS006: a match over one of our enums lists every variant."""
    enums: frozenset[str] = project.fact("rust_enums")
    for match in source.nodes("match_expression"):
        body: SgNode | None = match.field("body")
        arms: list[SgNode] = children_of_kind(body, "match_arm") if body is not None else []
        patterns: list[SgNode] = [pattern for arm in arms if (pattern := arm.field("pattern")) is not None]
        owners: set[str] = {
            path.text().rsplit("::", 1)[-1]
            for pattern in patterns
            for node in walk(pattern)
            if node.kind() in ("scoped_identifier", "scoped_type_identifier") and (path := node.field("path")) is not None
        }
        for pattern in patterns:
            if pattern.text() == "_" and owners & enums:
                yield Hit(
                    "RS006",
                    line_of(pattern),
                    f"list the variants of {min(owners & enums)} instead of _, so a new one fails to compile",
                )


def check_scalars(source: Source, _project: Project) -> Iterator[Hit]:
    """RS008: no alias or open newtype that only renames a scalar."""
    for alias in source.nodes("type_item"):
        target: SgNode | None = alias.field("type")
        name: SgNode | None = alias.field("name")
        if target is None or name is None or nearest(alias, "impl_item", "trait_item") is not None:
            continue
        # An all-capitals alias, such as WPARAM, repeats a foreign API's own name.
        if _SCALAR.match(target.text()) and not UPPER.match(name.text()):
            yield Hit("RS008", line_of(alias), f"{name.text()} only renames {target.text()}; use {target.text()}")
    for item in source.nodes("struct_item"):
        body: SgNode | None = item.field("body")
        if body is None or body.kind() != "ordered_field_declaration_list":
            continue
        fields: list[SgNode] = [child for child in body.children() if child.is_named()]
        if len(fields) == 2 and fields[0].kind() == "visibility_modifier" and _SCALAR.match(fields[1].text()):
            yield Hit(
                "RS008",
                line_of(item),
                "anyone can build this wrapper with any value; keep the field private behind a check, or use the scalar",
            )


def check_casts(source: Source, _project: Project) -> Iterator[Hit]:
    """RS015: a numeric cast states why it is in range."""
    for cast in source.nodes("type_cast_expression"):
        target: SgNode | None = cast.field("type")
        if target is None or not _NUMBER.match(target.text()) or _is_in_test(source, cast):
            continue
        if not _has_comment_beside(source, line_of(cast)):
            yield Hit(
                "RS015", line_of(cast), f"use {target.text()}::from or try_from, or say in a comment why this cast stays in range"
            )


def check_errors(source: Source, _project: Project) -> Iterator[Hit]:
    """RS016: errors keep their identity."""
    for function in source.nodes("function_item", "function_signature_item"):
        result: SgNode | None = function.field("return_type")
        if result is None or _is_in_test(source, function):
            continue
        text: str = re.sub(r"\s+", " ", result.text())
        is_public: bool = child_of_kind(function, "visibility_modifier") is not None
        if re.match(r"^(?:std::result::)?Result<.*, ?(?:String|&'static str)>$", text):
            yield Hit("RS016", line_of(function), "return an error type a caller can match on, not a string")
        elif is_public and re.search(r"Box<dyn (?:std::error::)?Error", text) and source.name != "main.rs":
            yield Hit(
                "RS016",
                line_of(function),
                "a public function names its error type; keep Box<dyn Error> at the reporting boundary",
            )


def check_panics(source: Source, _project: Project) -> Iterator[Hit]:
    """RS017 and RS023: no unwrap outside tests, and a stated choice for poisoned locks."""
    for call in source.nodes("call_expression"):
        method: tuple[SgNode, SgNode] | None = _method(call)
        if method is None:
            continue
        receiver, called = method
        if called.text() not in ("unwrap", "expect", "unwrap_err", "expect_err") or _is_in_test(source, call):
            continue
        line: int = line_of(called)
        if _takes_lock(receiver):
            yield Hit("RS023", line, "choose what a poisoned lock means here; do not unwrap it")
        elif called.text().startswith("unwrap"):
            yield Hit("RS017", line, "handle the missing or failed case with ?, match or a default; do not unwrap")
        else:
            yield Hit("RS017", line, "confirm this is a proven invariant and the message says why", is_review=True)
    for macro in source.nodes("macro_invocation"):
        name: SgNode | None = macro.field("macro")
        if name is None or _is_in_test(source, macro):
            continue
        if name.text() in ("todo", "unimplemented"):
            yield Hit("RS017", line_of(macro), f"{name.text()}! panics when it runs; finish this path or return an error")
        elif name.text() in ("panic", "unreachable"):
            yield Hit(
                "RS017", line_of(macro), f"confirm {name.text()}! marks a programming defect, not input or I/O", is_review=True
            )


def check_shared_state(source: Source, _project: Project) -> Iterator[Hit]:
    """RS020: no mutable statics and no hand-written thread promises without a reason."""
    for item in source.nodes("static_item"):
        if child_of_kind(item, "mutable_specifier") is not None:
            yield Hit("RS020", line_of(item), "no static mut: give the state an owner and pass it")
    for item in source.nodes("impl_item"):
        trait: SgNode | None = item.field("trait")
        if trait is not None and has_token(item, "unsafe") and trait.text() in ("Send", "Sync"):
            if not _has_comment_beside(source, line_of(item), "SAFETY"):
                yield Hit("RS020", line_of(item), f"prove unsafe impl {trait.text()} in a SAFETY comment, or remove it")


def check_tasks(source: Source, _project: Project) -> Iterator[Hit]:
    """RS021: a started task keeps its handle."""
    for statement in source.nodes("expression_statement"):
        call: SgNode | None = child_of_kind(statement, "call_expression")
        function: SgNode | None = call.field("function") if call is not None else None
        if function is None or function.kind() != "scoped_identifier" or _is_in_test(source, statement):
            continue
        name: SgNode | None = function.field("name")
        if name is not None and name.text() in _SPAWN:
            yield Hit("RS021", line_of(statement), f"keep the handle from {function.text()} and join or await it")


def check_unsafe(source: Source, _project: Project) -> Iterator[Hit]:
    """RS025 and RS026: unsafe code explains its guarantees."""
    for block in source.nodes("unsafe_block"):
        statement: SgNode = next(
            (node for node in (block, *block.ancestors()) if (up := node.parent()) and up.kind() == "block"), block
        )
        if not any(_has_comment_beside(source, line_of(node), "SAFETY") for node in (block, statement)):
            yield Hit("RS026", line_of(block), "say in a SAFETY comment what makes this unsafe block sound")
    for function in source.nodes("function_item", "function_signature_item"):
        modifiers: SgNode | None = child_of_kind(function, "function_modifiers")
        if modifiers is None or not has_token(modifiers, "unsafe") or child_of_kind(function, "visibility_modifier") is None:
            continue
        if not _has_comment_beside(source, line_of(function), r"# Safety"):
            yield Hit("RS026", line_of(function), "document the caller's obligations under a # Safety heading")
    for name in source.nodes("identifier"):
        if name.text() == "transmute" and nearest(name, "use_declaration") is None:
            yield Hit(
                "RS025",
                line_of(name),
                "confirm transmute is a recorded systems requirement, not a way past a type error",
                is_review=True,
            )


def check_imports(source: Source, _project: Project) -> Iterator[Hit]:
    """RS028: explicit imports."""
    for wildcard in source.nodes("use_wildcard"):
        if "prelude" in wildcard.text() or _is_in_test(source, wildcard):
            continue
        yield Hit("RS028", line_of(wildcard), f"import the names you use instead of {wildcard.text()}")


def _exports_a_symbol(item: SgNode) -> bool:
    modifiers: SgNode | None = child_of_kind(item, "function_modifiers")
    return modifiers is not None and "extern" in modifiers.text()


def check_names(source: Source, _project: Project) -> Iterator[Hit]:
    """RS029 and RS030: file and item names, and vague owners."""
    stem: str = source.name.removesuffix(".rs")
    if not SNAKE.match(stem) and stem != "build":
        yield Hit("RS029", 1, f"name the file in snake_case, not {source.name}")
    silo: str | None = silo_folder(source.path)
    if silo is not None:
        yield Hit("RS029", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)
    for item in source.nodes("struct_item", "enum_item", "trait_item", "type_item", "enum_variant"):
        name: SgNode | None = item.field("name")
        if name is None:
            continue
        category: str | None = category_name(name.text())
        if not re.match(r"^[A-Z][A-Za-z0-9]*$", name.text()):
            yield Hit("RS030", line_of(name), f"name {name.text()} in UpperCamelCase")
        elif has_shouted_acronym(name.text()):
            yield Hit("RS030", line_of(name), f"write the acronym in {name.text()} as a word, such as HttpSource")
        elif category is not None and item.kind() != "enum_variant":
            yield Hit("RS030", line_of(name), category)
        vague: str | None = vague_owner(name.text()) if item.kind() == "struct_item" else None
        if vague is not None:
            yield Hit("RS004", line_of(name), vague, is_review=True)
    for item in source.nodes("function_item", "function_signature_item", "mod_item"):
        item_name: SgNode | None = item.field("name")
        # A foreign block repeats the other library's names, and an exported symbol keeps the name its caller expects.
        if item_name is None or nearest(item, "foreign_mod_item") is not None or _exports_a_symbol(item):
            continue
        if not SNAKE.match(item_name.text().removeprefix("r#")):
            yield Hit("RS030", line_of(item_name), f"name {item_name.text()} in snake_case")
    for item in source.nodes("const_item", "static_item"):
        constant: SgNode | None = item.field("name")
        if constant is not None and constant.text() != "_" and not UPPER.match(constant.text()):
            yield Hit("RS030", line_of(constant), f"name {constant.text()} in SCREAMING_SNAKE_CASE")


def check_form(source: Source, _project: Project) -> Iterator[Hit]:
    """RS031 and RS034: indentation, width and explained allowances."""
    literals: set[int] = {
        line
        for node in source.nodes("string_literal", "raw_string_literal")
        for line in range(line_of(node), node.range().end.line + 2)
    }
    for number, line in enumerate(source.lines, 1):
        if line.startswith("\t"):
            yield Hit("RS031", number, "indent with four spaces, not tabs")
        if len(line) > 100 and number not in literals and "http" not in line:
            yield Hit("RS031", number, f"the line is {len(line)} columns; stop at 100")
    for attribute in source.nodes("attribute_item", "inner_attribute_item"):
        if not re.match(r"#!?\[(?:allow|expect)\b", attribute.text()) or "clippy::unused_unit" in attribute.text():
            continue
        if "reason" not in attribute.text() and not _has_comment_beside(source, line_of(attribute), "//"):
            yield Hit("RS034", line_of(attribute), 'give the reason: #[expect(lint, reason = "...")]')


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_closures,
    check_matches,
    check_scalars,
    check_casts,
    check_errors,
    check_panics,
    check_shared_state,
    check_tasks,
    check_unsafe,
    check_imports,
    check_names,
    check_form,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {"rust_enums": collect_enums}
