"""Writes down what an app is: as facts to read, or as a policy that it passes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from .bundle import Item
from .check import COLLECTED, collected_use, frameworks_of, minimum_of, purposes_of, rights_of, short
from .icons import icon_problem
from .macho import Slice, architectures


def facts_of(item: Item) -> dict[str, object]:
    """One part of the app, for `inspect`."""
    info: Mapping[str, object] = item.info or {}
    found: dict[str, object] = {"path": item.path, "kind": item.kind}
    if item.info is not None:
        found["identifier"] = info.get("CFBundleIdentifier")
        found["version"] = f"{info.get('CFBundleShortVersionString')} ({info.get('CFBundleVersion')})"
        found["purposes"] = purposes_of(item)
    if item.slices:
        found["frameworks"] = {name: "private" if private else "public" for name, private in sorted(frameworks_of(item).items())}
        found["entitlements"] = item.entitlements
        found["programs"] = [_slice_facts(part) for part in item.slices]
    if item.privacy is not None:
        found["privacy"] = _privacy_policy(item.privacy)
    if item.profile is not None:
        found["profile"] = {"name": item.profile.name, "expires": item.profile.expires.isoformat()}
    return found


def _slice_facts(part: Slice) -> dict[str, object]:
    signature: dict[str, object] | None = None
    if part.signature is not None:
        signature = {"kind": part.signature.kind, "identifier": part.signature.identifier, "team": part.signature.team}
        signature["hardenedRuntime"] = part.signature.hardened_runtime
    return {
        "architecture": part.architecture,
        "platform": part.platform,
        "minimumOS": _dotted(part.minimum_os),
        "sdk": _dotted(part.sdk),
        "libraries": [library.path + (" (weak)" if library.weak else "") for library in part.libraries],
        "searchPaths": list(part.search_paths),
        "signature": signature,
    }


def policy_of(items: Sequence[Item]) -> dict[str, object]:
    """A policy that says the app has to stay as it is now. Read it before you keep it: a mistake in the app is in it too."""
    return {
        "release": False,
        "contents": [item.path for item in items[1:]],
        "forbiddenFiles": [".env*", "*.xcconfig", ".DS_Store"],
        "forbiddenText": ["/Users/[^/ ]+/"],
        "items": {item.path: _rules_of(item) for item in items if item.is_whole or item.kind == "program"},
    }


def _rules_of(item: Item) -> dict[str, object]:
    rules: dict[str, object] = {}
    minimum: str | None = minimum_of(item)
    if item.info is not None:
        rules["info"] = {"CFBundleIdentifier": item.info.get("CFBundleIdentifier")}
        rules["purposes"] = sorted(purposes_of(item))
    if minimum is not None:
        rules["minimumOS"] = minimum
    rules["architectures"] = list(architectures(item.slices))
    rules["frameworks"] = sorted(name for name, private in frameworks_of(item).items() if not private)
    rules["entitlements"] = rights_of(item)
    if item.privacy is not None:
        rules["privacy"] = _privacy_policy(item.privacy)
    if item.path == "." and icon_problem(item) is None:
        rules["icon"] = True
    return rules


def _privacy_policy(manifest: Mapping[str, object]) -> dict[str, object]:
    apis: list[Mapping[str, object]] = _records(manifest, "NSPrivacyAccessedAPITypes")
    collected: list[Mapping[str, object]] = _records(manifest, "NSPrivacyCollectedDataTypes")
    return {
        "tracking": manifest.get("NSPrivacyTracking", False),
        "domains": manifest.get("NSPrivacyTrackingDomains", []),
        "apis": {short(entry, "NSPrivacyAccessedAPIType", "NSPrivacyAccessedAPICategory"): entry.get("NSPrivacyAccessedAPITypeReasons", []) for entry in apis},
        "collected": {short(entry, *COLLECTED): collected_use(entry) for entry in collected},
    }


def _records(source: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    value: object = source.get(key, [])
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _dotted(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def as_json(value: object) -> str:
    """For the two types a property list has and JSON has not."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"{type(value).__name__} cannot be written as JSON")
