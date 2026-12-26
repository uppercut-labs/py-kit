"""A workflow file as plain values that remember their line.

PyYAML's own loader would drop the lines and read the key `on` as the boolean true, so this reads its node tree.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import TypeAlias

import yaml


class WorkflowError(Exception):
    """The file is not a workflow that can be checked."""

    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line: int = line


@dataclass(frozen=True)
class Scalar:
    text: str
    line: int


@dataclass(frozen=True)
class Sequence:
    items: tuple[Value, ...]
    line: int


@dataclass(frozen=True)
class Mapping:
    entries: tuple[tuple[Scalar, Value], ...]
    line: int

    def get(self, key: str) -> Value | None:
        return next((value for name, value in self.entries if name.text == key), None)


Value: TypeAlias = Scalar | Sequence | Mapping


def read_workflow(text: str) -> Mapping:
    """The workflow's top level. Raises WorkflowError for a file that GitHub would not run either."""
    try:
        node: yaml.Node | None = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as error:
        line: int = error.problem_mark.line + 1 if error.problem_mark else 1
        raise WorkflowError(f"not valid YAML: {error.problem}", line) from error
    except yaml.YAMLError as error:
        raise WorkflowError(f"not valid YAML: {error}", 1) from error
    workflow: Value | None = _convert(node, ()) if node is not None else None
    if not isinstance(workflow, Mapping):
        raise WorkflowError("not a workflow: the top level is not a mapping", 1)
    return workflow


def scalars(value: Value) -> Iterator[Scalar]:
    """Every scalar inside a value, keys left out."""
    if isinstance(value, Scalar):
        yield value
    elif isinstance(value, Sequence):
        for item in value.items:
            yield from scalars(item)
    else:
        for _, entry in value.entries:
            yield from scalars(entry)


def names(value: Value | None) -> tuple[str, ...]:
    """The names in a value that YAML lets people write as one word, a list or a mapping, as `on` and `needs` are."""
    if value is None:
        return ()
    if isinstance(value, Scalar):
        return (value.text,)
    if isinstance(value, Sequence):
        return tuple(item.text for item in value.items if isinstance(item, Scalar))
    return tuple(key.text for key, _ in value.entries)


def _convert(node: yaml.Node, parents: tuple[yaml.Node, ...]) -> Value:
    line: int = node.start_mark.line + 1
    if node in parents:
        raise WorkflowError("an anchor contains itself", line)
    inside: tuple[yaml.Node, ...] = (*parents, node)
    if isinstance(node, yaml.ScalarNode):
        return Scalar(str(node.value), line)
    if isinstance(node, yaml.SequenceNode):
        return Sequence(tuple(_convert(item, inside) for item in node.value), line)
    assert isinstance(node, yaml.MappingNode)
    entries: list[tuple[Scalar, Value]] = []
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode):
            raise WorkflowError("a key is not a word", key.start_mark.line + 1)
        if any(name.text == key.value for name, _ in entries):
            raise WorkflowError(f"the key '{key.value}' is there twice", key.start_mark.line + 1)
        entries.append((Scalar(str(key.value), key.start_mark.line + 1), _convert(value, inside)))
    return Mapping(tuple(entries), line)
