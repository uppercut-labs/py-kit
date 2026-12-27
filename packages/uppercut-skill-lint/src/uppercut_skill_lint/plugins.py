"""The plugin manifests beside the skills: do they list what is there, and do they agree with each other?

What a manifest may hold is left to the hosts' own checkers (`claude plugin validate`). They look at one manifest and
do not compare it with the skill folders or with the manifest for the next host.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

from .report import Finding
from .skills import is_skipped, walk_files

MANIFESTS: Final[tuple[str, ...]] = (".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json", "plugin.json")
_SHARED_KEYS: Final[tuple[str, ...]] = ("name", "version")


def _read(path: Path) -> dict[str, object] | None:
    value: object = json.loads(path.read_text(encoding="utf-8-sig"))
    return {str(key): item for key, item in value.items()} if isinstance(value, dict) else None


def _is_agent_plugin(fields: dict[str, object]) -> bool:
    """A root plugin.json is any project's file until its schema says that it is a plugin."""
    schema: object = fields.get("$schema")
    return isinstance(schema, str) and "agent-plugins.org" in schema


def _listed(fields: dict[str, object]) -> tuple[str, ...]:
    value: object = fields.get("skills")
    if isinstance(value, str):
        return (value,)
    return tuple(item for item in value if isinstance(item, str)) if isinstance(value, list) else ()


def _list_findings(manifest: Path, plugin: Path, listed: Sequence[str], skills: Sequence[Path]) -> Iterator[Finding]:
    folders: list[Path] = [(plugin / item).resolve() for item in listed]
    for item, folder in zip(listed, folders, strict=True):
        if not any(skill == folder or skill.parent == folder for skill in skills):
            yield Finding("plugin", manifest, f"skills lists {item}, where there is no skill")
    # A manifest that names skills one by one has to name all of them. One that names their folder does already.
    parents: frozenset[Path] = frozenset(folder.parent for folder in folders if folder in skills)
    for skill in skills:
        if skill.parent in parents and skill not in folders and skill.parent not in folders:
            yield Finding("plugin", manifest, f"skills leaves out {Path(os.path.relpath(skill, plugin)).as_posix()}")


def _plugin_findings(plugin: Path, skills: Sequence[Path]) -> Iterator[Finding]:
    read: list[tuple[Path, dict[str, object]]] = []
    for name in MANIFESTS:
        path: Path = plugin / name
        if not path.is_file():
            continue
        try:
            fields: dict[str, object] | None = _read(path)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            yield Finding("plugin", path, f"not valid JSON: {error}")
            continue
        if fields is None:
            yield Finding("plugin", path, "not a JSON object")
        elif name != "plugin.json" or _is_agent_plugin(fields):
            read.append((path, fields))
            yield from _list_findings(path, plugin, _listed(fields), skills)
    for path, fields in read[1:]:
        first_path, first = read[0]
        for key in _SHARED_KEYS:
            if fields.get(key) != first.get(key):
                other: str = first_path.relative_to(plugin).as_posix()
                yield Finding("plugin", path, f"{key} is {json.dumps(fields.get(key))}, and {json.dumps(first.get(key))} in {other}")


def check_plugins(root: Path, skills: Sequence[Path], skip: Sequence[str] = ()) -> Iterator[Finding]:
    """Compare the manifests of every plugin under a path with its skill folders and with each other."""
    plugins: dict[Path, None] = {}
    for file in walk_files(root):
        if file.name == "plugin.json" and not is_skipped(file, root, skip):
            is_dotted: bool = file.parent.name in {".claude-plugin", ".codex-plugin", ".cursor-plugin"}
            plugins.setdefault(file.parent.parent if is_dotted else file.parent)
    for plugin in plugins:
        yield from _plugin_findings(plugin, skills)
