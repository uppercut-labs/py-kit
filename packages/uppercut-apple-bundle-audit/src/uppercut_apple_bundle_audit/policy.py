"""The policy file: what a project says its app has to be."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

APP_KEYS: Final[frozenset[str]] = frozenset({"release", "contents", "forbiddenFiles", "requiredFiles", "forbiddenText", "purposesByFramework", "items"})
ITEM_KEYS: Final[frozenset[str]] = frozenset(
    {
        *("info", "infoPresent", "infoAbsent", "purposes", "privacy", "entitlements", "architectures"),
        *("minimumOS", "frameworks", "forbiddenFrameworks", "signature", "hardenedRuntime", "icon"),
    }
)
PRIVACY_KEYS: Final[frozenset[str]] = frozenset({"apis", "collected", "domains", "tracking"})
SIGNATURES: Final[frozenset[str]] = frozenset({"team", "ad hoc", "none"})


class PolicyError(ValueError):
    """The policy cannot be read, or says something that this tool does not know."""


@dataclass(frozen=True)
class PrivacyRule:
    """What the privacy manifest has to declare, no more and no less. Names are without Apple's long beginnings."""

    apis: Mapping[str, tuple[str, ...]]
    collected: Mapping[str, Mapping[str, object]]
    domains: tuple[str, ...]
    tracking: bool


@dataclass(frozen=True)
class ItemRule:
    """What has to be true for one part of the app. None means that the policy says nothing about it."""

    info: Mapping[str, object]
    info_present: tuple[str, ...]
    info_absent: tuple[str, ...]
    purposes: tuple[str, ...] | None
    privacy: PrivacyRule | None
    entitlements: Mapping[str, object] | None
    architectures: tuple[str, ...] | None
    minimum_os: str | None
    frameworks: tuple[str, ...] | None
    forbidden_frameworks: tuple[str, ...]
    signature: str | None
    hardened_runtime: bool
    icon: bool


@dataclass(frozen=True)
class Policy:
    """The whole policy. `items` has a pattern for the place in the app with its rules."""

    release: bool
    contents: tuple[str, ...] | None
    forbidden_files: tuple[str, ...]
    required_files: tuple[str, ...]
    forbidden_text: tuple[re.Pattern[bytes], ...]
    purposes_by_framework: Mapping[str, tuple[str, ...]]
    items: Mapping[str, ItemRule]


def read_policy(path: Path) -> Policy:
    """The policy in a JSON file. A key that is not known is an error, so that a typing mistake switches no check off."""
    try:
        document: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PolicyError(f"cannot read {path}: {error}") from error
    policy: Mapping[str, object] = _object(document, "the policy", APP_KEYS)
    items: Mapping[str, object] = _object(policy.get("items", {}), "items")
    try:
        patterns: tuple[re.Pattern[bytes], ...] = tuple(re.compile(text.encode()) for text in _texts(policy, "forbiddenText") or ())
    except re.error as error:
        raise PolicyError(f"forbiddenText has a wrong expression: {error}") from error
    by_framework: Mapping[str, object] = _object(policy.get("purposesByFramework", {}), "purposesByFramework")
    return Policy(
        release=_flag(policy, "release"),
        contents=_texts(policy, "contents"),
        forbidden_files=_texts(policy, "forbiddenFiles") or (),
        required_files=_texts(policy, "requiredFiles") or (),
        forbidden_text=patterns,
        purposes_by_framework={name: _texts(by_framework, name) or () for name in by_framework},
        items={pattern: _item_rule(rule, f'items["{pattern}"]') for pattern, rule in items.items()},
    )


def _item_rule(value: object, where: str) -> ItemRule:
    rule: Mapping[str, object] = _object(value, where, ITEM_KEYS)
    entitlements: object = rule.get("entitlements")
    signature: str | None = _text(rule, "signature")
    if signature is not None and signature not in SIGNATURES:
        raise PolicyError(f"{where}: signature is one of {', '.join(sorted(SIGNATURES))}")
    return ItemRule(
        info=_object(rule.get("info", {}), f"{where}.info"),
        info_present=_texts(rule, "infoPresent") or (),
        info_absent=_texts(rule, "infoAbsent") or (),
        purposes=_texts(rule, "purposes"),
        privacy=_privacy_rule(rule["privacy"], f"{where}.privacy") if "privacy" in rule else None,
        entitlements=_object(entitlements, f"{where}.entitlements") if entitlements is not None else None,
        architectures=_texts(rule, "architectures"),
        minimum_os=_text(rule, "minimumOS"),
        frameworks=_texts(rule, "frameworks"),
        forbidden_frameworks=_texts(rule, "forbiddenFrameworks") or (),
        signature=signature,
        hardened_runtime=_flag(rule, "hardenedRuntime"),
        icon=_flag(rule, "icon"),
    )


def _privacy_rule(value: object, where: str) -> PrivacyRule:
    rule: Mapping[str, object] = _object(value, where, PRIVACY_KEYS)
    apis: Mapping[str, object] = _object(rule.get("apis", {}), f"{where}.apis")
    collected: Mapping[str, object] = _object(rule.get("collected", {}), f"{where}.collected")
    return PrivacyRule(
        apis={name: _texts(apis, name) or () for name in apis},
        collected={name: _object(use, f"{where}.collected.{name}", frozenset({"linked", "tracking", "purposes"})) for name, use in collected.items()},
        domains=_texts(rule, "domains") or (),
        tracking=_flag(rule, "tracking"),
    )


def _object(value: object, where: str, known: frozenset[str] | None = None) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise PolicyError(f"{where} should be an object")
    unknown: set[str] = set(value) - known if known is not None else set()
    if unknown:
        raise PolicyError(f"{where} has an unknown key: {', '.join(sorted(unknown))}")
    return value


def _texts(source: Mapping[str, object], key: str) -> tuple[str, ...] | None:
    value: object = source.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise PolicyError(f"{key} should be a list of texts")
    entries: Sequence[str] = value
    return tuple(entries)


def _text(source: Mapping[str, object], key: str) -> str | None:
    value: object = source.get(key)
    if value is not None and not isinstance(value, str):
        raise PolicyError(f"{key} should be a text")
    return value


def _flag(source: Mapping[str, object], key: str) -> bool:
    value: object = source.get(key, False)
    if not isinstance(value, bool):
        raise PolicyError(f"{key} should be true or false")
    return value
