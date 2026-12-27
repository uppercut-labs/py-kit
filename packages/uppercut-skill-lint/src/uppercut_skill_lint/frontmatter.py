"""Front matter and YAML settings, read as strictly as the strictest host reads them."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import yaml

_FRONT_MATTER: Final[re.Pattern[str]] = re.compile(r"\A---[ \t]*\n(.*?)(?:\n)?^---[ \t]*(?:\n|\Z)", re.DOTALL | re.MULTILINE)


class FrontMatterError(ValueError):
    """The front matter is missing, never closed, or not a YAML mapping."""


@dataclass(frozen=True)
class Document:
    """A Markdown file: its front matter and what follows it."""

    fields: Mapping[str, object]
    body: str


class _StrictLoader(yaml.SafeLoader):
    """YAML 1.2 booleans only, dates as text, and no key twice.

    PyYAML reads `no`, `off` and `yes` as booleans. The hosts do not: to them `disable-model-invocation: no` is the text
    "no". A repeated key is an error in most of them, and PyYAML would keep the last one in silence.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[object, object]:
        seen: set[object] = set()
        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                raise yaml.constructor.ConstructorError(None, None, "a key is not a text", key_node.start_mark)
            key: object = key_node.value
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"the key {key!r} is there twice", key_node.start_mark)
            seen.add(key)
        mapping: dict[object, object] = super().construct_mapping(node, deep=deep)
        return mapping


_BOOLEAN: Final[str] = "tag:yaml.org,2002:bool"
_DATE: Final[str] = "tag:yaml.org,2002:timestamp"
_StrictLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag not in {_BOOLEAN, _DATE}]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_StrictLoader.add_implicit_resolver(_BOOLEAN, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF"))


def read_mapping(text: str) -> dict[str, object]:
    """Read a YAML mapping. An empty text is an empty mapping."""
    try:
        value: object = yaml.load(text, Loader=_StrictLoader)
    except yaml.YAMLError as error:
        raise FrontMatterError("not valid YAML: " + " ".join(str(error).split())) from error
    except (ValueError, RecursionError) as error:
        # What a tag such as !!int cannot convert, and lists inside lists without end.
        raise FrontMatterError(f"not usable YAML: {error}") from error
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise FrontMatterError("not a mapping of names to values")
    return {str(key): item for key, item in value.items()}


def read_document(text: str) -> Document:
    """Split a Markdown file into its front matter and its body."""
    plain: str = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if not plain.startswith("---"):
        raise FrontMatterError("there is no front matter")
    match: re.Match[str] | None = _FRONT_MATTER.match(plain)
    if match is None:
        raise FrontMatterError("the front matter is never closed")
    return Document(fields=read_mapping(match.group(1)), body=plain[match.end() :])
