"""Settings that hide a skill from the model.

A skill only helps when the model can pick it up by itself, so any setting that leaves it to a person typing its name is
a finding, in any spelling, at the top level or inside one host's block. `user-invocable: false` is fine: it only takes
the skill out of the person's menu.

The rule is meant to be the same everywhere it is checked. `tests/cases/invocability.json` holds the examples every
implementation has to agree on.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Final

_MUST_BE_FALSE: Final[frozenset[str]] = frozenset({"disablemodelinvocation", "userinvocableonly", "manualonly", "useronly"})
_MUST_BE_TRUE: Final[frozenset[str]] = frozenset(
    {"modelinvocable", "modelinvocation", "allowmodelinvocation", "allowimplicitinvocation", "implicitinvocation"}
)
_MODE_KEYS: Final[frozenset[str]] = frozenset({"invocation", "invocable", "invocationmode", "invocationpolicy"})
_MODEL_MODES: Final[frozenset[str]] = frozenset({"auto", "automatic", "model", "implicit", "both", "any", "all"})
_HOST_BLOCKS: Final[frozenset[str]] = frozenset({"metadata", "policy", "claude", "codex", "openai", "agents"})


def _plain(key: str) -> str:
    return re.sub(r"[-_\s]", "", key).lower()


def _shows(name: str, value: object) -> bool:
    """Whether a setting leaves the skill visible to the model. Only a real true or false counts, not the text "false"."""
    if name in _MUST_BE_FALSE:
        return value is False
    if name in _MUST_BE_TRUE:
        return value is True
    if name in _MODE_KEYS:
        return value is True or (isinstance(value, str) and value.strip().lower() in _MODEL_MODES)
    return True


def hidden_settings(fields: Mapping[str, object]) -> tuple[str, ...]:
    """The settings in some front matter, or in a host's own settings file, that hide the skill from the model."""
    found: list[str] = []
    for key, value in fields.items():
        if not _shows(_plain(key), value):
            found.append(f"{key}: {_shown(value)}")
        elif _plain(key) in _HOST_BLOCKS and isinstance(value, dict):
            found.extend(f"{key}.{inner}: {_shown(setting)}" for inner, setting in value.items() if not _shows(_plain(str(inner)), setting))
    return tuple(found)


def _shown(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
