"""Swift and SwiftUI: rules SW001 to SW035."""

from __future__ import annotations

import re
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
)
from ._names import PASCAL, category_name, silo_folder, vague_owner
from ._project import Project

_SCALAR: Final[re.Pattern[str]] = re.compile(
    r"^(?:String|Substring|Character|Bool|U?Int(?:8|16|32|64)?|Double|Float|CGFloat|TimeInterval)$"
)
# Core Foundation style types allow no `as?`: the compiler rejects a conditional cast to them.
_FOUNDATION_TYPE: Final[re.Pattern[str]] = re.compile(r"^(?:CF|CG|CT|CV|CM|AX|Sec|IO)[A-Z]\w*$")
_CODED: Final[re.Pattern[str]] = re.compile(r"\b(?:Codable|Decodable|Encodable|CodingKey|String)\b")
_CASE: Final[re.Pattern[str]] = re.compile(r"^(?:(?:let|var)\s+)?([A-Z]\w*)?\.(\w+)")
_BUILDER_MODIFIERS: Final[frozenset[str]] = frozenset(
    "sheet popover fullScreenCover navigationDestination alert confirmationDialog overlay background overlayPreferenceValue "
    "backgroundPreferenceValue toolbar contextMenu safeAreaInset visualEffect scrollTransition phaseAnimator keyframeAnimator "
    "inspector swipeActions annotation tabItem".split()
)
_CONTROLS: Final[frozenset[str]] = frozenset(
    "Button Toggle TextField SecureField TextEditor Link NavigationLink Picker Menu Slider Stepper DatePicker ColorPicker "
    "ShareLink PhotosPicker List DisclosureGroup EditButton".split()
)
# A tap that only closes something or drops the keyboard repeats what another control already does.
_DISMISSES: Final[re.Pattern[str]] = re.compile(r"[Dd]ismiss|[Ff]ocus|resign|endEditing|[Cc]lose|[Hh]ide|= (?:nil|false)\b")

# Losing these failures changes nothing: the pause was cut short, or the file to clean up was already gone.
_HARMLESS: Final[re.Pattern[str]] = re.compile(r"\b(?:Task\.sleep|removeItem)\b")
_PLATFORM: Final[re.Pattern[str]] = re.compile(r"^(?:i(?:Pad|Phone|Pod|OS|Cloud|Tunes|Message)|(?:mac|tv|watch|vision)OS)")


def _attributes(node: SgNode) -> list[str]:
    """The attributes in front of a declaration, such as `@State` and `@Environment(Model.self)`."""
    modifiers: SgNode | None = child_of_kind(node, "modifiers")
    return [child.text() for child in (modifiers.children() if modifiers is not None else []) if child.kind() == "attribute"]


def _modifiers(node: SgNode) -> str:
    """The keywords in front of a declaration, as one string."""
    modifiers: SgNode | None = child_of_kind(node, "modifiers")
    return " ".join(
        child.text() for child in (modifiers.children() if modifiers is not None else []) if child.kind() != "attribute"
    )


def _callee(call: SgNode) -> str | None:
    """The function a call names: onTapGesture for `Text("x").onTapGesture { }`."""
    target: SgNode | None = child_of_kind(call, "simple_identifier", "navigation_expression")
    if target is not None and target.kind() == "navigation_expression":
        suffixes: list[SgNode] = children_of_kind(target, "navigation_suffix")
        target = child_of_kind(suffixes[-1], "simple_identifier") if suffixes else None
    return None if target is None else target.text()


def _call_of(closure: SgNode) -> tuple[SgNode | None, str | None]:
    """The call that receives a closure, and the closure's argument label, or None when it trails the call."""
    argument: SgNode | None = closure.parent()
    label: str | None = None
    if argument is not None and argument.kind() == "value_argument":
        written: SgNode | None = argument.field("name")
        label = written.text() if written is not None else ""
    elif argument is None or argument.kind() != "call_suffix":
        return None, None
    return nearest(closure, "call_expression", "macro_invocation"), label


def _is_builder(closure: SgNode) -> bool:
    """Whether a closure builds views or a macro's tree, which keep their native syntax."""
    call, label = _call_of(closure)
    if call is None or label not in (None, "content", "label", "header", "footer"):
        return False
    name: str | None = _callee(call)
    return name is None or name[0].isupper() or name in _BUILDER_MODIFIERS


def _bound_name(declaration: SgNode) -> SgNode | None:
    """The name a `let` or `var` binds, or None for a tuple pattern."""
    pattern: SgNode | None = declaration.field("name")
    names: list[SgNode] = [child for child in pattern.children() if child.is_named()] if pattern is not None else []
    return names[0] if len(names) == 1 and names[0].kind() == "simple_identifier" else None


def _states_its_type(declaration: SgNode) -> bool:
    """Whether the value or the property wrapper already spells the type."""
    if any(re.match(r"@\w+\([\w.]+\.self\)", attribute) for attribute in _attributes(declaration)):
        return True
    value: SgNode | None = declaration.field("value")
    signature: SgNode | None = value.field("type") if value is not None and value.kind() == "lambda_literal" else None
    if signature is None or signature.field("return_type") is None:
        return False
    parameters: SgNode | None = child_of_kind(signature, "lambda_function_type_parameters")
    return parameters is None or all(
        child.field("type") is not None for child in children_of_kind(parameters, "lambda_parameter")
    )


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """SW001: a type on every simple binding, a result on every function, named closure parameters."""
    # The Swift package tools expect the usual `let package = Package(...)`.
    for declaration in source.nodes("property_declaration") if source.name != "Package.swift" else []:
        name: SgNode | None = _bound_name(declaration)
        if name is None or child_of_kind(declaration, "type_annotation") is not None or _states_its_type(declaration):
            continue
        yield Hit("SW001", line_of(name), f"write the type: {name.text()}: T")
    for function in source.nodes("function_declaration", "protocol_function_declaration"):
        named: SgNode | None = function.field("name")
        if named is not None and function.field("return_type") is None:
            yield Hit("SW001", line_of(named), f"write the result of {named.text()}, -> Void when there is none")
    seen: set[NodeKey] = set()
    for shorthand in source.nodes("simple_identifier"):
        if re.match(r"^\$\d+$", shorthand.text()) is None:
            continue
        closure: SgNode | None = nearest(shorthand, "lambda_literal")
        if closure is None or node_key(closure) in seen or _is_builder(closure):
            continue
        seen.add(node_key(closure))
        yield Hit("SW001", line_of(shorthand), f"name and type the closure parameter instead of using {shorthand.text()}")


def collect_cases(sources: list[Source]) -> frozenset[str]:
    """Every case of every enum we declare, as Phase.running."""
    cases: set[str] = set()
    for source in sources:
        for declaration in source.nodes("class_declaration") if source.suffix == ".swift" else []:
            name: SgNode | None = declaration.field("name")
            body: SgNode | None = child_of_kind(declaration, "enum_class_body")
            if name is None or body is None:
                continue
            for entry in children_of_kind(body, "enum_entry"):
                cases.update(f"{name.text()}.{child.text()}" for child in children_of_kind(entry, "simple_identifier"))
    return frozenset(cases)


def _subject_type(source: Source, switch: SgNode) -> str | None:
    """The type of what a switch looks at: '' when it is written nowhere here, None when it can't be a single enum."""
    subject: SgNode | None = next((child for child in switch.children() if child.is_named()), None)
    if subject is None or subject.kind() not in (
        "self_expression",
        "simple_identifier",
        "navigation_expression",
        "call_expression",
    ):
        return None
    if subject.text() == "self":
        owner: SgNode | None = nearest(switch, "class_declaration")
        name: SgNode | None = owner.field("name") if owner is not None else None
        return "" if name is None else name.text().rsplit(".", 1)[-1]
    wanted: str = subject.text().removeprefix("self.")
    if re.match(r"^\w+$", wanted) is None:
        return ""
    types: set[str] = set()
    for parameter in source.nodes("parameter", "lambda_parameter"):
        named: SgNode | None = parameter.field("name")
        written: SgNode | None = parameter.field("type")
        if named is not None and named.text() == wanted:
            types.add(written.text() if written is not None else "")
    for declaration in source.nodes("property_declaration"):
        bound: SgNode | None = _bound_name(declaration)
        if bound is not None and bound.text() == wanted:
            annotation: SgNode | None = child_of_kind(declaration, "type_annotation")
            types.add(annotation.text().lstrip(": ") if annotation is not None else "")
    return types.pop().rstrip("?").rsplit(".", 1)[-1] if len(types) == 1 else ""


def check_switches(source: Source, project: Project) -> Iterator[Hit]:
    """SW004: a switch over one of our enums lists every case."""
    cases: frozenset[str] = project.fact("swift_cases")
    ours: set[str] = {case.split(".", 1)[0] for case in cases}
    for switch in source.nodes("switch_statement"):
        entries: list[SgNode] = children_of_kind(switch, "switch_entry")
        fallback: SgNode | None = next((entry for entry in entries if child_of_kind(entry, "default_keyword") is not None), None)
        if fallback is None or "@unknown" in fallback.text().split(":", 1)[0]:
            continue
        written: list[str] = [
            pattern.text()
            for entry in entries
            for pattern in children_of_kind(entry, "switch_pattern")
            if pattern.text() != "nil"
        ]
        matches: list[re.Match[str]] = [match for text in written if (match := _CASE.match(text)) is not None]
        subject: str | None = _subject_type(source, switch)
        if subject is None or not matches or len(matches) != len(written):
            continue
        owners: set[str] = {match[1] for match in matches if match[1]} or ({subject} if subject else set())
        names: set[str] = {match[2] for match in matches}
        bodies: list[str] = [re.split(r":\s*(?:return\s+)?", entry.text())[-1].strip() for entry in entries]
        if len(owners) == 1 and (owner := min(owners)) in ours:
            if not all(f"{owner}.{name}" in cases for name in names):
                continue
            if all(body in ("true", "false") for body in bodies):
                yield Hit(
                    "SW004", line_of(fallback), f"confirm a new case of {owner} may take this answer unseen", is_review=True
                )
            else:
                yield Hit(
                    "SW004", line_of(fallback), f"list the cases of {owner} instead of default, so a new one fails to compile"
                )
        elif not owners and len(names) > 1 and any(all(f"{enum}.{name}" in cases for name in names) for enum in ours):
            yield Hit("SW004", line_of(fallback), "if this enum is ours, list its cases instead of default", is_review=True)


def check_absence(source: Source, _project: Project) -> Iterator[Hit]:
    """SW005: presence is established, not forced."""
    if source.is_test:
        return
    for expression in source.nodes("postfix_expression"):
        if child_of_kind(expression, "bang") is not None:
            line: int = expression.range().end.line + 1
            yield Hit("SW005", line, "use guard let, if let or a real fallback instead of a force unwrap")
    for holder in source.nodes("type_annotation", "parameter", "function_declaration"):
        if not has_token(holder, "!"):
            continue
        declaration: SgNode = nearest(holder, "property_declaration", "function_declaration", "init_declaration") or holder
        is_native: bool = "override" in _modifiers(declaration) or any(
            text.startswith("@IB") for text in _attributes(declaration)
        )
        if not is_native and "override" not in _modifiers(holder):
            yield Hit("SW005", line_of(holder), "use an ordinary optional, or a value that is set at once, instead of T!")


def check_scalars(source: Source, _project: Project) -> Iterator[Hit]:
    """SW006: no alias that only renames a scalar. An alias inside a conforming type may be what its protocol asks for."""
    for alias in source.nodes("typealias_declaration"):
        name: SgNode | None = alias.field("name")
        target: SgNode | None = alias.field("value")
        owner: SgNode | None = nearest(alias, "class_declaration", "protocol_declaration")
        if owner is not None and (child_of_kind(owner, "inheritance_specifier") is not None or has_token(owner, "extension")):
            continue
        if name is not None and target is not None and _SCALAR.match(target.text()):
            yield Hit("SW006", line_of(alias), f"{name.text()} only renames {target.text()}; use {target.text()}")


def _is_discarded(attempt: SgNode) -> bool:
    """Whether nothing reads the result of a `try?`."""
    parent: SgNode | None = attempt.parent()
    if parent is not None and parent.kind() == "assignment":
        target: SgNode | None = parent.children()[0] if parent.children() else None
        return target is not None and target.text() == "_"
    if parent is None or parent.kind() != "statements":
        return False
    following: SgNode | None = attempt.next()
    # The last expression of a body may be its result.
    return following is not None and following.is_named() and "comment" not in following.kind()


def check_failures(source: Source, _project: Project) -> Iterator[Hit]:
    """SW007, SW008 and SW009: failures are handled where they happen."""
    if source.is_test:
        return
    for cast in source.nodes("as_expression"):
        operator: SgNode | None = child_of_kind(cast, "as_operator")
        target: SgNode | None = cast.field("type")
        if operator is not None and operator.text() == "as!" and target is not None and not _FOUNDATION_TYPE.match(target.text()):
            yield Hit("SW007", line_of(operator), "cast with as? and handle the mismatch instead of as!")
    for attempt in source.nodes("try_expression"):
        mark: SgNode | None = child_of_kind(attempt, "try_operator")
        if mark is not None and mark.text() == "try!":
            yield Hit("SW007", line_of(attempt), "handle or propagate the failure instead of try!")
        elif mark is not None and mark.text() == "try?" and _is_discarded(attempt) and not _HARMLESS.search(attempt.text()):
            yield Hit("SW008", line_of(attempt), "confirm nobody needs to know that this failed", is_review=True)
    for call in source.nodes("call_expression"):
        name: str | None = _callee(call) if child_of_kind(call, "simple_identifier") is not None else None
        initializer: SgNode | None = nearest(call, "init_declaration")
        if name not in ("fatalError", "preconditionFailure") or (initializer is not None and "coder" in initializer.text()[:80]):
            continue
        yield Hit("SW009", line_of(call), f"confirm {name} marks a broken internal contract, not input or I/O", is_review=True)


def collect_erased(sources: list[Source]) -> frozenset[str]:
    """The members our protocols declare as AnyView, which a conforming type has to match."""
    names: set[str] = set()
    for source in sources:
        for member in (
            source.nodes("protocol_function_declaration", "protocol_property_declaration") if source.suffix == ".swift" else []
        ):
            if "AnyView" in member.text():
                names.update(re.findall(r"(?:func|var)\s+(\w+)", member.text()))
    return frozenset(names)


def check_views(source: Source, project: Project) -> Iterator[Hit]:
    """SW017, SW027 and SW028: native view types, stable identity and real controls."""
    required: frozenset[str] = project.fact("swift_erased")
    erased: set[NodeKey] = set()
    for member in source.nodes("function_declaration", "property_declaration"):
        name: SgNode | None = member.field("name")
        result: SgNode | None = member.field("return_type")
        if member.kind() == "property_declaration" and child_of_kind(member, "computed_property") is not None:
            annotation: SgNode | None = child_of_kind(member, "type_annotation")
            result = annotation.field("type") if annotation is not None else None
        if name is None or result is None or result.text() != "AnyView":
            continue
        erased.add(node_key(member))
        if name.text() not in required and "override" not in _modifiers(member):
            yield Hit("SW017", line_of(name), f"return some View from {name.text()} instead of AnyView")
    for call in source.nodes("call_expression"):
        callee: str | None = _callee(call)
        if callee == "AnyView":
            if not any(node_key(ancestor) in erased for ancestor in call.ancestors()):
                yield Hit(
                    "SW017", line_of(call), "confirm these views really have no common type; else keep some View", is_review=True
                )
        elif callee == "UUID" and call.text() == "UUID()" and _is_remade(call):
            yield Hit("SW027", line_of(call), "store the identifier; a computed property makes a new one on every read")
        elif callee == "onTapGesture" and _is_bare_tap(call):
            target: SgNode | None = child_of_kind(call, "navigation_expression")
            yield Hit(
                "SW028",
                (target or call).range().end.line + 1,
                "use a Button, or add the button trait and an accessibility action",
            )


def _is_remade(call: SgNode) -> bool:
    """Whether a UUID() runs on every read of a computed property, not in an action a view stores."""
    argument: SgNode | None = call.parent()
    receiver: SgNode | None = nearest(call, "call_expression")
    is_view_identity: bool = (
        argument is not None and argument.kind() == "value_argument" and receiver is not None and _callee(receiver) == "id"
    )
    for ancestor in call.ancestors():
        if ancestor.kind() in ("function_declaration", "computed_setter", "willset_didset_block"):
            return False
        if ancestor.kind() == "lambda_literal" and not (is_view_identity and _is_builder(ancestor)):
            return False
        if ancestor.kind() == "computed_property":
            return True
    return False


def _is_bare_tap(call: SgNode) -> bool:
    """Whether a tap handler is the only thing that makes a plain view act like a button."""
    suffix: SgNode | None = child_of_kind(call, "call_suffix")
    if suffix is None or re.match(r"\(\s*count:\s*[2-9]", suffix.text()) or _DISMISSES.search(suffix.text()):
        return False
    if any(
        (_callee(ancestor) or "").startswith("accessibility")
        for ancestor in call.ancestors()
        if ancestor.kind() == "call_expression"
    ):
        return False
    link: SgNode = call
    while (target := child_of_kind(link, "navigation_expression")) is not None:
        receiver: SgNode | None = child_of_kind(target, "call_expression")
        if receiver is None or (_callee(receiver) or "").startswith("accessibility"):
            return False
        link = receiver
    base: str = _callee(link) or ""
    return base[:1].isupper() and base not in _CONTROLS


def check_concurrency(source: Source, _project: Project) -> Iterator[Hit]:
    """SW015, SW019, SW021 and SW022: owned state, owned tasks and explained isolation claims."""
    for declaration in source.nodes("property_declaration"):
        name: SgNode | None = _bound_name(declaration)
        modifiers: str = _modifiers(declaration)
        if name is not None and name.text() == "shared" and "static" in modifiers:
            yield Hit(
                "SW015", line_of(name), "confirm this belongs to the whole application, not a way past passing it", is_review=True
            )
        is_claim: bool = re.search(r"nonisolated\s*\(\s*unsafe\s*\)", modifiers) is not None and not source.is_test
        if is_claim and not has_comment_beside(source, line_of(declaration)):
            yield Hit("SW021", line_of(declaration), "say in a comment what keeps this safe across threads, or isolate it")
    for attribute in source.nodes("attribute") if not source.is_test else []:
        conformance: SgNode | None = attribute.next()
        if attribute.text() != "@unchecked" or conformance is None or "Sendable" not in conformance.text():
            continue
        owner: SgNode | None = nearest(attribute, "class_declaration")
        if not has_comment_beside(source, line_of(attribute)) and not has_comment_beside(source, line_of(owner or attribute)):
            yield Hit("SW022", line_of(attribute), "say in a comment what guards the shared state behind @unchecked Sendable")
    for expression in source.nodes("navigation_expression"):
        if expression.text() == "Task.detached":
            yield Hit(
                "SW019", line_of(expression), "confirm this work must not inherit the caller's actor and priority", is_review=True
            )


def check_type_names(source: Source, _project: Project) -> Iterator[Hit]:
    """SW032: type names, vague owners and bucket folders."""
    silo: str | None = silo_folder(source.path)
    if silo is not None:
        yield Hit("SW032", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)
    for declaration in source.nodes("class_declaration", "protocol_declaration", "typealias_declaration"):
        name: SgNode | None = declaration.field("name")
        if name is None or has_token(declaration, "extension") or "`" in name.text():
            continue
        category: str | None = category_name(name.text(), interfaces=declaration.kind() == "protocol_declaration")
        vague: str | None = None if source.is_test or declaration.kind() != "class_declaration" else vague_owner(name.text())
        if not PASCAL.match(name.text()) and not _PLATFORM.match(name.text()):
            yield Hit("SW032", line_of(name), f"name {name.text()} in PascalCase")
        elif category is not None:
            yield Hit("SW032", line_of(name), category)
        elif vague is not None:
            yield Hit("SW032", line_of(name), vague, is_review=True)


def _breaks_camel_case(name: str) -> bool:
    """Whether a name is clearly not camelCase. Short capitals, as in formulas, are left alone."""
    return "_" in name.strip("_") or re.match(r"^_?[A-Z]\w*[a-z]\w*$", name) is not None and len(name) > 2


def check_member_names(source: Source, _project: Project) -> Iterator[Hit]:
    """SW032: functions, values and enum cases. Serialized and Objective-C names are left alone."""
    for function in source.nodes("function_declaration", "protocol_function_declaration"):
        name: SgNode | None = function.field("name")
        is_native: bool = "override" in _modifiers(function) or any(
            re.match(r"@(?:objc|_|IB)", text) for text in _attributes(function)
        )
        if name is None or source.is_test or is_native or name.kind() != "simple_identifier" or "`" in name.text():
            continue
        if _breaks_camel_case(name.text()):
            yield Hit("SW032", line_of(name), f"name {name.text()} in camelCase")
    values: list[SgNode | None] = [_bound_name(declaration) for declaration in source.nodes("property_declaration")]
    values.extend(case for entry in source.nodes("enum_entry") for case in children_of_kind(entry, "simple_identifier"))
    for value in values:
        if value is None or "`" in value.text() or not _breaks_camel_case(value.text()):
            continue
        owner: SgNode | None = nearest(value, "class_declaration", "function_body")
        inherited: str = (
            " ".join(child.text() for child in children_of_kind(owner, "inheritance_specifier")) if owner is not None else ""
        )
        if not _CODED.search(inherited):
            yield Hit("SW032", line_of(value), f"name {value.text()} in camelCase")


def check_access(source: Source, _project: Project) -> Iterator[Hit]:
    """SW031: fileprivate is for a relationship inside the file."""
    for modifier in source.nodes("visibility_modifier"):
        if modifier.text().startswith("fileprivate"):
            yield Hit("SW031", line_of(modifier), "confirm another type in this file needs it; else use private", is_review=True)


def check_form(source: Source, _project: Project) -> Iterator[Hit]:
    """SW033: four spaces of indentation."""
    literals: list[SgNode] = source.nodes(
        "line_string_literal", "multi_line_string_literal", "raw_string_literal", "multiline_comment"
    )
    inside: set[int] = {line for node in literals for line in range(line_of(node) + 1, node.range().end.line + 2)}
    for number, line in enumerate(source.lines, 1):
        if re.match(r"\s*\t", line) and number not in inside:
            yield Hit("SW033", number, "indent with four spaces, not tabs")
    declarations: list[SgNode] = source.nodes("class_declaration", "protocol_declaration")
    off: tuple[int, int] | None = first_member_indent(source, declarations, ("class_body", "enum_class_body", "protocol_body"))
    if off is not None:
        yield Hit("SW033", off[0], f"indent by four spaces, not {off[1]}")


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_switches,
    check_absence,
    check_scalars,
    check_failures,
    check_views,
    check_concurrency,
    check_type_names,
    check_member_names,
    check_access,
    check_form,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {"swift_cases": collect_cases, "swift_erased": collect_erased}
