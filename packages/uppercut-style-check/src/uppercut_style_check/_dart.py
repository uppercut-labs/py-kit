"""Dart and Flutter: rules DF001 to DF035."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Final

from ast_grep_py import SgNode

from ._model import Check, Hit, Source, child_of_kind, children_of_kind, has_token, line_of, nearest
from ._names import CAMEL, PASCAL, silo_folder, vague_owner
from ._project import Project

_SCALAR: Final[re.Pattern[str]] = re.compile(r"^(?:String|int|double|num|bool)\??$")
_DART_FILE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_]+(?:\.[a-z0-9_]+)*\.dart$")
_DECODER: Final[re.Pattern[str]] = re.compile(r"^(?:\w+\.)?(?:jsonDecode|json\.decode)$")
# What a JSON decoder really returns, before anyone has checked it.
_RAW_JSON: Final[re.Pattern[str]] = re.compile(
    r"^(?:Object|dynamic|Map(?:<String,(?:dynamic|Object\??)>)?|List(?:<(?:dynamic|Object\??)>)?)\??$"
)
_OWNERS: Final[tuple[str, ...]] = (
    "class_declaration",
    "mixin_declaration",
    "enum_declaration",
    "extension_declaration",
    "extension_type_declaration",
)
_SIGNATURES: Final[tuple[str, ...]] = ("function_signature", "getter_signature", "operator_signature")
_HANDLES_FAILURE: Final[re.Pattern[str]] = re.compile(r"\btry\b|\bcatchError\b|\bonError\b")
_PASSES_FAILURE_ON: Final[re.Pattern[str]] = re.compile(
    r"\brethrow\b|\bthrow\b|throwWithStackTrace|completeError|addError|reportError"
)
_EFFECT: Final[re.Pattern[str]] = re.compile(
    r"\bawait\b|\+\+|--|[^=!<>]=[^=>]|\.(?:add|remove|insert|clear|write\w*|save|delete)\("
)
_READS_INPUT: Final[re.Pattern[str]] = re.compile(r"[Jj]son|[Pp]arse|[Dd]ecod|[Ii]mport|[Cc]onfig|[Pp]ayload|[Rr]esponse")
_FRESH_KEY: Final[re.Pattern[str]] = re.compile(r"^(?:const |new )?(UniqueKey|GlobalKey)(?:<[^()]*>)?\(")
# A tap that only closes something or drops the keyboard repeats what another control already does.
_DISMISSES: Final[re.Pattern[str]] = re.compile(r"unfocus|\bpop\b|[Dd]ismiss|[Cc]lose|[Hh]ide")
_IGNORE: Final[re.Pattern[str]] = re.compile(r"^//\s*ignore(_for_file)?:\s*[\w/.]+(?:\s*,\s*[\w/.]+)*(.*)$")


def _function_name(call: SgNode) -> str:
    """What a call names, such as jsonDecode or widget.onTap."""
    function: SgNode | None = call.field("function")
    if function is not None and function.kind() == "instantiation_expression":
        function = function.field("function")
    return "" if function is None else function.text()


def _named_argument(call: SgNode, label: str) -> SgNode | None:
    """The argument passed under a name, such as `onTap: ...`."""
    arguments: SgNode | None = call.field("arguments")
    for argument in children_of_kind(arguments, "named_argument") if arguments is not None else []:
        written: SgNode | None = child_of_kind(argument, "label")
        if written is not None and written.text().rstrip(": ") == label:
            return argument
    return None


def _is_builder(closure: SgNode) -> bool:
    """Whether an anonymous function is a framework builder: `itemBuilder: ...` or `SliverChildBuilderDelegate(...)`."""
    argument: SgNode | None = closure.parent()
    if argument is not None and argument.kind() == "arguments":
        call: SgNode | None = argument.parent()
        return call is not None and re.match(r"[A-Z]\w*Builder", _function_name(call)) is not None
    label: SgNode | None = (
        child_of_kind(argument, "label") if argument is not None and argument.kind() == "named_argument" else None
    )
    return label is not None and label.text().rstrip(": ").lower().endswith("builder")


def _owner_name(node: SgNode) -> str:
    """The name of the class, enum or extension around a member, without type parameters."""
    owner: SgNode | None = nearest(node, *_OWNERS)
    name: SgNode | None = owner.field("name") if owner is not None else None
    return "" if name is None else re.split(r"\W", name.text(), maxsplit=1)[0]


def _is_override(node: SgNode) -> bool:
    member: SgNode | None = (
        node if node.kind() == "method_declaration" else nearest(node, "method_declaration", "member_declaration")
    )
    return member is not None and any(annotation.text() == "@override" for annotation in children_of_kind(member, "annotation"))


def _bindings(source: Source) -> Iterator[tuple[SgNode, list[SgNode]]]:
    """Each variable declaration with the names it declares."""
    for declaration in source.nodes("top_level_variable_declaration", "declaration"):
        names: SgNode | None = child_of_kind(declaration, "initialized_identifier_list", "static_final_declaration_list")
        entries: list[SgNode] = names.children() if names is not None else []
        found: list[SgNode] = [name for entry in entries if entry.is_named() and (name := entry.field("name")) is not None]
        if found:
            yield declaration, found
    for declaration in source.nodes("initialized_variable_declaration"):
        local: SgNode | None = declaration.field("name")
        if local is not None:
            yield declaration, [local]


def _methods_without_result(source: Source) -> Iterator[SgNode]:
    """Names of methods that give no result type. The grammar reads `foo() { }` in a class as a constructor."""
    for signature in source.nodes("constructor_signature"):
        name: SgNode | None = signature.field("name")
        owner: str = _owner_name(signature)
        if name is not None and len(children_of_kind(signature, "identifier")) == 1 and owner and name.text() != owner:
            yield name


def check_contracts(source: Source, _project: Project) -> Iterator[Hit]:
    """DF001 and DF015: a type on every simple binding and parameter, and a result on every function."""
    for declaration, names in _bindings(source):
        if child_of_kind(declaration, "type") is None:
            yield Hit("DF001", line_of(names[0]), f"write the type of {names[0].text()}")
    for signature in source.nodes(*_SIGNATURES):
        name: SgNode | None = signature.field("name") or signature.field("operator")
        if signature.field("return_type") is None and name is not None:
            yield Hit("DF001", line_of(name), f"write the result of {name.text()}, void when there is none")
    for name in _methods_without_result(source):
        yield Hit("DF001", line_of(name), f"write the result of {name.text()}, void when there is none")
    for parameter in source.nodes("formal_parameter"):
        identifier: SgNode | None = child_of_kind(parameter, "identifier")
        if (
            identifier is None
            or child_of_kind(parameter, "type", "formal_parameter_list") is not None
            or not identifier.text().strip("_")
        ):
            continue
        holder: SgNode | None = nearest(
            parameter, "function_expression", "setter_signature", "constructor_signature", *_SIGNATURES
        )
        if holder is None or holder.kind() != "function_expression":
            yield Hit("DF001", line_of(parameter), f"write the type of the parameter {identifier.text()}")
        elif not _is_builder(holder):
            yield Hit("DF015", line_of(parameter), f"write the type of the callback parameter {identifier.text()}")


def _extends_nothing(declaration: SgNode) -> bool:
    return child_of_kind(declaration, "superclass", "interfaces", "mixins") is None


def collect_enums(sources: list[Source]) -> frozenset[str]:
    """The enums we declare. One with an interface is left out: a switch may be over the wider type."""
    return frozenset(
        name.text()
        for source in sources
        if source.suffix == ".dart"
        for declaration in source.nodes("enum_declaration")
        if _extends_nothing(declaration) and (name := declaration.field("name")) is not None
    )


def collect_variants(sources: list[Source]) -> frozenset[str]:
    """The classes that extend one of our sealed classes and share their name with no other class."""
    declarations: list[SgNode] = [
        declaration for source in sources if source.suffix == ".dart" for declaration in source.nodes("class_declaration")
    ]
    names: list[str] = [name.text() for declaration in declarations if (name := declaration.field("name")) is not None]
    declared: Counter[str] = Counter(names)
    closed: set[str] = {
        name.text()
        for declaration in declarations
        if has_token(declaration, "sealed") and _extends_nothing(declaration) and (name := declaration.field("name")) is not None
    }
    variants: set[str] = set()
    for declaration in declarations:
        own_name: SgNode | None = declaration.field("name")
        parents: list[SgNode] = children_of_kind(declaration, "superclass", "interfaces")
        written: set[str] = {word for parent in parents for word in re.findall(r"\w+", parent.text())}
        if own_name is not None and written & closed and declared[own_name.text()] == 1:
            variants.add(own_name.text())
    return frozenset(variants)


def _patterns(entry: SgNode) -> list[SgNode]:
    return [child for child in entry.children() if child.kind().endswith("_pattern")]


def _is_catch_all(entry: SgNode) -> bool:
    """Whether a switch entry takes every value that is left: `default`, or `_` without a guard."""
    if entry.kind() == "switch_statement_default":
        return True
    return [pattern.text() for pattern in _patterns(entry)] == ["_"] and not has_token(entry, "when")


def _names_variant(pattern: SgNode, enums: frozenset[str], variants: frozenset[str]) -> bool:
    """Whether a pattern is a value of one of our enums or a class of one of our sealed types."""
    owner: str = re.split(r"\W", pattern.text().removeprefix("final "), maxsplit=1)[0]
    if pattern.kind() == "constant_pattern":
        return "." in pattern.text() and owner in enums
    return pattern.kind() in ("object_pattern", "variable_pattern") and owner in variants


def check_switches(source: Source, project: Project) -> Iterator[Hit]:
    """DF006: a switch over one of our closed types lists every variant."""
    enums: frozenset[str] = project.fact("dart_enums")
    variants: frozenset[str] = project.fact("dart_variants")
    for switch in source.nodes("switch_statement", "switch_expression"):
        block: SgNode = child_of_kind(switch, "switch_block") or switch
        entries: list[SgNode] = children_of_kind(
            block, "switch_statement_case", "switch_expression_case", "switch_statement_default"
        )
        fallback: SgNode | None = None
        listed: list[SgNode] = []
        for entry in entries:
            if _is_catch_all(entry):
                fallback = entry
            else:
                listed.extend(pattern for pattern in _patterns(entry) if pattern.text() not in ("null", "_"))
        if fallback is None or not listed or not all(_names_variant(pattern, enums, variants) for pattern in listed):
            continue
        answers: list[str] = [re.sub(r"^(?:return\s+)?(.*?);?$", r"\1", entry.children()[-1].text()) for entry in entries]
        if all(answer in ("true", "false") for answer in answers) or answers[-1] in (
            "null",
            "break",
            "return",
            "const SizedBox.shrink()",
        ):
            yield Hit(
                "DF006",
                line_of(fallback),
                "confirm a new variant may take this answer unseen; if not, list the variants",
                is_review=True,
            )
        else:
            yield Hit(
                "DF006", line_of(fallback), "list the remaining variants instead of a catch-all, so a new one fails to compile"
            )


def check_types(source: Source, _project: Project) -> Iterator[Hit]:
    """DF005: scalars keep their own name, and owners own something."""
    for alias in source.nodes("type_alias"):
        target: SgNode | None = child_of_kind(alias, "type")
        name: SgNode | None = child_of_kind(alias, "type_identifier")
        if has_token(alias, "=") and target is not None and name is not None and _SCALAR.match(target.text()):
            message: str = f"confirm {name.text()} says more than {target.text()} does; an alias checks nothing"
            yield Hit("DF005", line_of(alias), message, is_review=True)
    for declaration in source.nodes("class_declaration") if not source.is_test else []:
        owner: SgNode | None = declaration.field("name")
        vague: str | None = vague_owner(owner.text()) if owner is not None else None
        if owner is not None and vague is not None:
            yield Hit("DF005", line_of(owner), vague, is_review=True)


def check_absence(source: Source, _project: Project) -> Iterator[Hit]:
    """DF008 and DF009: presence is established, and late has a proven order."""
    if source.is_test:
        return
    for assertion in source.nodes("null_assertion_expression"):
        yield Hit("DF008", assertion.range().end.line + 1, "check for null, or promote a local, instead of a postfix !")
    for declaration, names in _bindings(source):
        if not has_token(declaration, "late") or "=" in re.sub(r"[<>=]=", "", declaration.text()):
            continue
        owner: SgNode | None = nearest(declaration, "class_declaration")
        parent: SgNode | None = owner.field("superclass") if owner is not None else None
        is_state: bool = parent is not None and re.search(r"\b\w*State<", parent.text()) is not None
        if owner is not None and is_state and (has_token(declaration, "final") or _is_set_in_init_state(owner, names[0].text())):
            continue
        message: str = f"confirm {names[0].text()} is always set before the first read"
        yield Hit("DF009", line_of(names[0]), message, is_review=True)


def _is_set_in_init_state(state: SgNode, field: str) -> bool:
    """Whether a State's initState gives a field its value, which is before the first build."""
    match: re.Match[str] | None = re.search(r"void initState\(\) \{.*?\n  \}", state.text(), re.DOTALL)
    return match is not None and re.search(rf"\b{re.escape(field)}\s*=[^=]", match[0]) is not None


def check_dynamic(source: Source, _project: Project) -> Iterator[Hit]:
    """DF010: untyped input is held as Object? or raw JSON until something checks it."""
    for written in source.nodes("type"):
        parent: SgNode | None = written.parent()
        if written.text() != "dynamic" or parent is None or parent.kind() == "type_arguments" or _is_override(written):
            continue
        yield Hit("DF010", line_of(written), "use Object? and check it, or the real type, instead of dynamic")
    for call in source.nodes("call_expression"):
        if not _DECODER.match(_function_name(call)):
            continue
        holder: SgNode | None = call.parent()
        while holder is not None and holder.kind() == "parenthesized_expression":
            holder = holder.parent()
        if holder is None:
            continue
        if holder.kind() in ("index_expression", "member_expression", "null_aware_member_expression"):
            yield Hit("DF010", line_of(call), "check the decoded value before reading into it")
            continue
        declared: SgNode | None = None
        if holder.kind() == "type_cast_expression":
            cast: SgNode | None = child_of_kind(holder, "type_cast")
            declared = child_of_kind(cast, "type") if cast is not None else None
        elif holder.kind() == "initialized_variable_declaration":
            declared = child_of_kind(holder, "type")
        elif holder.kind() in ("initialized_identifier", "static_final_declaration"):
            outer: SgNode | None = nearest(holder, "declaration", "top_level_variable_declaration")
            declared = child_of_kind(outer, "type") if outer is not None else None
        if declared is not None and not _RAW_JSON.match(re.sub(r"\s+", "", declared.text())):
            yield Hit(
                "DF010", line_of(call), f"hold the decoded value as Object? and check it before calling it {declared.text()}"
            )


def check_failures(source: Source, _project: Project) -> Iterator[Hit]:
    """DF011 and DF012: a catch names what it expects, and an assert is not the only guard."""
    if source.is_test:
        return
    for attempt in source.nodes("try_statement"):
        children: list[SgNode] = attempt.children()
        for index, clause in enumerate(children):
            if clause.kind() != "catch_clause" or (index > 0 and children[index - 1].kind() == "type"):
                continue
            body: SgNode | None = next((child for child in children[index + 1 :] if child.kind() == "block"), None)
            if body is None or _PASSES_FAILURE_ON.search(body.text()):
                continue
            caught: list[str] = [name.text() for name in children_of_kind(clause, "identifier")]
            is_forwarded: bool = len(caught) == 2 and re.search(rf"\b{caught[0]},\s*{caught[1]}\b", body.text()) is not None
            is_deliberate: bool = "avoid_catches_without_on_clauses" in "".join(
                source.lines[max(0, line_of(clause) - 2) : line_of(clause)]
            )
            if not is_forwarded and not is_deliberate:
                yield Hit("DF011", line_of(clause), "name the failure you expect: on SomeException catch (error)")
    for statement in source.nodes("assert_statement"):
        function: SgNode | None = _enclosing_function(statement)
        header: str = re.split(r"\{|=>", function.text(), maxsplit=1)[0] if function is not None else ""
        if _EFFECT.search(statement.text()):
            yield Hit("DF012", line_of(statement), "confirm nothing depends on this work where asserts are off", is_review=True)
        elif _READS_INPUT.search(header):
            yield Hit("DF012", line_of(statement), "confirm this input is also checked where asserts are off", is_review=True)


def _enclosing_function(node: SgNode) -> SgNode | None:
    """The named function whose body runs this code directly or through a framework builder, or None inside another callback."""
    for ancestor in node.ancestors():
        if ancestor.kind() == "function_expression" and not _is_builder(ancestor):
            return None
        if ancestor.kind() in ("function_declaration", "method_declaration", "local_function_declaration"):
            return ancestor
    return None


def _declared_name(function: SgNode) -> SgNode | None:
    """The name of a function, method or local function."""
    holder: SgNode = child_of_kind(function, "method_signature") or function
    signature: SgNode | None = child_of_kind(holder, "function_signature")
    return signature.field("name") if signature is not None else None


def _runs_in_build(node: SgNode) -> bool:
    """Whether a widget's build method runs this code."""
    function: SgNode | None = _enclosing_function(node)
    if function is None or "BuildContext" not in function.text().split("{", 1)[0]:
        return False
    name: SgNode | None = _declared_name(function)
    return name is not None and name.text() == "build"


def check_widgets(source: Source, _project: Project) -> Iterator[Hit]:
    """DF020, DF022 and DF030: stable keys, synchronous state changes and real controls."""
    for call in source.nodes("call_expression", "new_expression", "constructor_invocation"):
        key: re.Match[str] | None = _FRESH_KEY.match(call.text())
        if key is not None and _runs_in_build(call):
            yield Hit("DF020", line_of(call), f"keep the {key[1]} in a field; build makes a new one every time")
        if call.kind() != "call_expression":
            continue
        called: str = _function_name(call)
        arguments: SgNode | None = call.field("arguments")
        if re.search(r"(?:^|\.)setState$", called) and arguments is not None:
            closure: SgNode | None = child_of_kind(arguments, "function_expression")
            body: SgNode | None = closure.field("body") if closure is not None else None
            if body is not None and has_token(body, "async"):
                yield Hit("DF022", line_of(call), "await the work first, then call setState with a synchronous callback")
        tap: SgNode | None = _named_argument(call, "onTap") if called == "GestureDetector" else None
        if tap is not None and not _DISMISSES.search(tap.text()) and not _has_semantics(call):
            yield Hit("DF030", line_of(call), "use a button or InkWell, or wrap it in Semantics with button: true")


def _has_semantics(call: SgNode) -> bool:
    if re.search(r"\bSemantics\(", call.text()):
        return True
    return any(
        re.search(r"Semantics$", _function_name(ancestor)) is not None
        for ancestor in call.ancestors()
        if ancestor.kind() == "call_expression"
    )


def check_futures(source: Source, _project: Project) -> Iterator[Hit]:
    """DF024 and DF025: async work says what it returns, and detached work handles its own failure."""
    bodies: dict[str, list[str]] = {}
    for function in source.nodes("function_declaration", "method_declaration", "local_function_declaration"):
        name: SgNode | None = _declared_name(function)
        body: SgNode | None = child_of_kind(function, "function_body")
        if name is None or body is None:
            continue
        bodies.setdefault(name.text(), []).append(body.text())
        signature: SgNode | None = name.parent()
        result: SgNode | None = signature.field("return_type") if signature is not None else None
        if result is not None and result.text() == "void" and has_token(body, "async") and not _is_override(function):
            yield Hit("DF024", line_of(name), f"return Future<void> from {name.text()}, so a caller can await it")
    for written in source.nodes("type"):
        parent: SgNode | None = written.parent()
        if written.text().rstrip("?") == "Future" and parent is not None and parent.kind() not in ("type_test", "type_cast"):
            yield Hit("DF024", line_of(written), "say what the Future gives: Future<T>, or Future<void>")
    for call in source.nodes("call_expression"):
        function_node: SgNode | None = call.field("function")
        arguments: SgNode | None = call.field("arguments")
        if function_node is None or arguments is None or source.is_test:
            continue
        if function_node.text() == "unawaited" and not _HANDLES_FAILURE.search(arguments.text()):
            called: re.Match[str] | None = re.match(r"\(\s*(?:this\.)?(\w+)\(", arguments.text())
            known: list[str] = bodies.get(called[1], []) if called is not None else []
            if not known:
                yield Hit("DF025", line_of(call), "confirm this work reports its own failure", is_review=True)
            elif not any(_HANDLES_FAILURE.search(text) for text in known):
                yield Hit("DF025", line_of(call), "handle the failure in the detached work; unawaited does not catch it")
        receiver: SgNode | None = function_node.field("object") if function_node.kind() == "member_expression" else None
        is_dropped: bool = function_node.text().endswith(".ignore") and arguments.text() == "()"
        if is_dropped and receiver is not None and receiver.kind() == "call_expression":
            yield Hit("DF025", call.range().end.line + 1, "handle the failure instead of dropping it with ignore()")


def check_names(source: Source, _project: Project) -> Iterator[Hit]:
    """DF031 and DF032: file, type and member names. Serialized and native names are left alone."""
    if not _DART_FILE.match(source.name):
        yield Hit("DF031", 1, f"name the file in lower_snake_case, not {source.name}")
    silo: str | None = silo_folder(source.path)
    if silo is not None:
        yield Hit("DF032", 1, f"confirm {silo}/ is not a bucket for unrelated code", is_review=True)
    for declaration in source.nodes(*_OWNERS, "type_alias"):
        name: SgNode | None = declaration.field("name") or child_of_kind(declaration, "type_identifier")
        text: str = re.split(r"[<(\s]", name.text(), maxsplit=1)[0] if name is not None else ""
        if name is not None and text and "$" not in text and not PASCAL.match(text):
            yield Hit("DF031", line_of(name), f"name {text} in UpperCamelCase")
    if re.search(r"dart:ffi|dart:js_interop|package:js/", source.text):
        return
    members: list[SgNode] = [
        name for declaration, names in _bindings(source) if not _is_wire_field(declaration) for name in names
    ]
    members.extend(name for entry in source.nodes("enum_entry") if (name := entry.field("name")) is not None)
    for signature in source.nodes("function_signature", "getter_signature"):
        declared: SgNode | None = signature.field("name")
        if declared is not None and not _is_override(signature):
            members.append(declared)
    members.extend(_methods_without_result(source))
    for member in members:
        if not CAMEL.match(member.text().rstrip("_") or "_") and "$" not in member.text():
            yield Hit("DF031", line_of(member), f"name {member.text()} in lowerCamelCase")


def _is_wire_field(declaration: SgNode) -> bool:
    """Whether a field may carry the spelling of a wire format: its class reads or writes JSON."""
    owner: SgNode | None = nearest(declaration, "class_declaration") if declaration.kind() == "declaration" else None
    return owner is not None and re.search(r"\b(?:fromJson|toJson|fromMap|toMap)\b", owner.text()) is not None


def check_suppressions(source: Source, _project: Project) -> Iterator[Hit]:
    """DF033: a suppression covers one line, and says why."""
    for comment in source.nodes("comment"):
        match: re.Match[str] | None = _IGNORE.match(comment.text())
        if match is None or len(re.findall(r"\w+", match[2])) > 1:
            continue
        line: int = line_of(comment)
        above: str = source.lines[line - 2].strip() if line > 1 else ""
        if above.startswith("//") and _IGNORE.match(above) is None:
            continue
        if match[1]:
            yield Hit("DF033", line, "ignore the one line that needs it, or say why the whole file does")
        else:
            yield Hit("DF033", line, "say in a comment why the analyzer is wrong here, or fix the line", is_review=True)


CHECKS: Final[tuple[Check, ...]] = (
    check_contracts,
    check_switches,
    check_types,
    check_absence,
    check_dynamic,
    check_failures,
    check_widgets,
    check_futures,
    check_names,
    check_suppressions,
)

FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    "dart_enums": collect_enums,
    "dart_variants": collect_variants,
}
