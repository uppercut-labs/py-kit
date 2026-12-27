"""Checks an app: first what is wrong in any app, then what the project's policy says."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from .bundle import BundleError, Item, files_in, missing_libraries
from .icons import icon_problem
from .macho import Slice, architectures
from .policy import ItemRule, Policy, PrivacyRule

PURPOSE: Final[re.Pattern[str]] = re.compile(r"NS\w+UsageDescription")
UNFILLED: Final[re.Pattern[str]] = re.compile(r"\$[({]\w+")
FRAMEWORK: Final[re.Pattern[str]] = re.compile(r"/System/(?:iOSSupport/System/)?Library/(Private)?Frameworks/([^/]+)\.framework/")
SYSTEM_FOLDERS: Final[tuple[str, ...]] = ("/System/", "/usr/lib/")
DEBUG_RIGHTS: Final[frozenset[str]] = frozenset({"get-task-allow", "com.apple.security.get-task-allow"})
# Signing adds these by itself. They say who signed, not what the app may do.
IDENTITY_RIGHTS: Final[frozenset[str]] = frozenset(
    {"application-identifier", "com.apple.application-identifier", "com.apple.developer.team-identifier", *DEBUG_RIGHTS}
)
# The first Macs with Apple's own chips came with macOS 11, so that half of a universal program always says 11 or later.
# Watches run arm64 since watchOS 26, and simulators since the systems below. The compiler never writes less.
OLDEST: Final[Mapping[tuple[str, str], tuple[int, ...]]] = {
    **{("macOS", "arm64"): (11, 0), ("macOS", "arm64e"): (11, 0), ("watchOS", "arm64"): (26, 0), ("watchOS", "arm64e"): (26, 0)},
    **{("iOS", "arm64e"): (14, 0), ("iOS simulator", "arm64"): (14, 0), ("tvOS simulator", "arm64"): (14, 0), ("watchOS simulator", "arm64"): (7, 0)},
}
# On a Mac, the rights of the sandbox and the hardened runtime need no profile (Apple's technote TN3125).
MAC_PLATFORMS: Final[frozenset[str]] = frozenset({"macOS", "macCatalyst"})
FREE_ON_A_MAC: Final[str] = "com.apple.security."
COLLECTED: Final[tuple[str, str]] = ("NSPrivacyCollectedDataType", "NSPrivacyCollectedDataType")
READ_AT_ONCE: Final[int] = 1 << 22
MOST_TEXT: Final[int] = 4096


def frameworks_of(item: Item) -> dict[str, bool]:
    """The system frameworks an item links, and whether each one is private."""
    found: dict[str, bool] = {}
    for part in item.slices:
        for library in part.libraries:
            match: re.Match[str] | None = FRAMEWORK.match(library.path)
            if match is not None:
                found[match.group(2)] = match.group(1) is not None
    return found


def purposes_of(item: Item) -> dict[str, object]:
    """The purpose texts in an Info.plist: what the system shows when it asks for the camera, the photos and so on."""
    return {key: value for key, value in (item.info or {}).items() if PURPOSE.fullmatch(key)}


def rights_of(item: Item) -> dict[str, object]:
    """The entitlements without the ones that signing adds."""
    return {key: value for key, value in item.entitlements.items() if key not in IDENTITY_RIGHTS}


def minimum_of(item: Item) -> str | None:
    """The oldest system the Info.plist allows."""
    info: Mapping[str, object] = item.info or {}
    value: object = info.get("MinimumOSVersion", info.get("LSMinimumSystemVersion"))
    return value if isinstance(value, str) else None


def problems_of(app: Path, items: Sequence[Item], policy: Policy | None, now: datetime) -> list[str]:
    """Everything that is wrong, one line each."""
    main: Item = items[0]
    found: list[str] = []
    for item in items:
        found += [f"{item.path}: {problem}" for problem in _always(app, item, main, _program_of(item, items), now)]
    if policy is not None:
        found += _whole_app(app, items, policy)
        for pattern, rule in policy.items.items():
            matching: list[Item] = [item for item in items if fnmatchcase(item.path, pattern)]
            if not matching:
                found.append(f"{pattern}: the policy has rules for this, but the app has no such part")
            found += [f"{item.path}: {problem}" for item in matching for problem in _ruled(item, rule)]
    return found


def _program_of(item: Item, items: Sequence[Item]) -> Item:
    """What runs when the item is loaded: itself, or the app or extension around a framework or library."""
    if item.is_whole or item.kind == "program":
        return item
    around: list[Item] = [other for other in items if other.is_whole and other.folder in (item.folder, *item.folder.parents)]
    return max(around, key=lambda other: len(other.folder.parts), default=items[0])


def _always(app: Path, item: Item, main: Item, program: Item, now: datetime) -> Iterator[str]:
    if item.is_whole and item.info is None:
        yield "has no Info.plist"
    if item.is_whole and item.binary is None:
        yield "has no program, or it is not a Mach-O file"
    for key, value in (item.info or {}).items():
        if isinstance(value, str) and UNFILLED.search(value):
            yield f"{key} still has a build setting in it: {value}"
        elif PURPOSE.fullmatch(key) and (not isinstance(value, str) or not value.strip()):
            yield f"{key} has no text"
    yield from _binary_problems(item)
    yield from _fit_problems(item, main)
    yield from (f"loads {path}, which is not in the app" for path in missing_libraries(item, program))
    if item.profile is not None:
        if item.profile.expires <= now:
            yield f'the profile "{item.profile.name}" ended on {item.profile.expires:%Y-%m-%d}'
        on_a_mac: bool = any(part.platform in MAC_PLATFORMS for part in item.slices)
        needing: dict[str, object] = {key: value for key, value in item.entitlements.items() if not (on_a_mac and key.startswith(FREE_ON_A_MAC))}
        yield from _profile_problems(needing, item.profile.entitlements)


def _binary_problems(item: Item) -> Iterator[str]:
    outside: set[str] = {
        library.path for part in item.slices for library in part.libraries if library.path.startswith("/") and not library.path.startswith(SYSTEM_FOLDERS)
    }
    yield from (f"loads {path}, which is only on the Mac that built it" for path in sorted(outside))
    searched: set[str] = {path for part in item.slices for path in part.search_paths if path.startswith("/") and not path.startswith(SYSTEM_FOLDERS)}
    yield from (f"looks for libraries in {path}, a folder of the Mac that built it" for path in sorted(searched))
    yield from (f"links the private framework {name}" for name, private in sorted(frameworks_of(item).items()) if private)


def _fit_problems(item: Item, main: Item) -> Iterator[str]:
    """Whether the parts belong together."""
    promised: str | None = minimum_of(item) if item.is_whole else None
    if promised is not None:
        for part in item.slices:
            if part.platform == "macCatalyst":
                continue  # The program counts in iOS versions, and Info.plist in those of macOS.
            if part.minimum_os > max(_version(promised), OLDEST.get((part.platform, part.architecture), (0, 0))):
                yield f"Info.plist allows {part.platform} {promised}, but the {part.architecture} program needs {_dotted(part.minimum_os)}"
    if item is main or not item.slices or not main.slices:
        return
    simulator: bool = _is_simulator(main.slices)
    if _is_simulator(item.slices) != simulator:
        yield f"is built for {item.slices[0].platform}, but the app for {main.slices[0].platform}"
    elif item.slices[0].platform == main.slices[0].platform:
        lacking: list[str] = sorted(set(architectures(main.slices)) - set(architectures(item.slices)))
        if lacking:
            yield f"has no {' and '.join(lacking)}, but the app does"


def _is_simulator(slices: Sequence[Slice]) -> bool:
    return any(part.platform.endswith("simulator") for part in slices)


def _profile_problems(signed: Mapping[str, object], granted: Mapping[str, object]) -> Iterator[str]:
    """What the signature claims and the profile does not grant. A phone refuses to install such an app."""
    for key, value in sorted(signed.items()):
        if value is False:
            continue
        if key not in granted:
            yield f"is signed with {key}, which the profile does not grant"
        elif not _grants(granted[key], value):
            yield f"is signed with another {key} than the profile grants"


def _grants(granted: object, wanted: object) -> bool:
    if isinstance(wanted, list):
        return all(_grants(granted, entry) for entry in wanted)
    if isinstance(granted, list):
        return any(_grants(entry, wanted) for entry in granted)
    if isinstance(granted, str) and granted.endswith("*"):
        return isinstance(wanted, str) and wanted.startswith(granted[:-1])
    return granted == wanted


def _whole_app(app: Path, items: Sequence[Item], policy: Policy) -> Iterator[str]:
    inside: list[str] = [item.path for item in items[1:]]
    if policy.contents is not None:
        yield from (f"{path}: is in the app, but not in the policy's contents" for path in inside if not _matches(path, policy.contents))
        yield from (f"{pattern}: is in the policy's contents, but not in the app" for pattern in policy.contents if not _any_match(inside, pattern))
    names: list[str] = [file.relative_to(app).as_posix() for file in files_in(app) if file.is_file()]
    if not names:
        raise BundleError("the app has no files")
    yield from (f"{name}: is a file that may not be in the app" for name in names if _matches(name, policy.forbidden_files))
    yield from (f"{pattern}: no such file is in the app" for pattern in policy.required_files if not _any_match(names, pattern))
    for name in names if policy.forbidden_text else ():
        for number, pattern in enumerate(policy.forbidden_text, 1):
            if _has_text(app / name, pattern):
                yield f"{name}: has text that may not be in the app (forbiddenText {number})"
    if policy.release:
        for item in items:
            if DEBUG_RIGHTS & {key for key, value in item.entitlements.items() if value is True}:
                yield f"{item.path}: may be debugged (get-task-allow), so it is no release build"
            if item.slices and _is_simulator(item.slices):
                yield f"{item.path}: is built for the simulator, so it is no release build"
    for item in items:
        if item.is_whole:
            wanted: set[str] = {key for name in frameworks_of(item) for key in policy.purposes_by_framework.get(name, ())}
            yield from (f"{item.path}: links a framework that needs {key}, which Info.plist lacks" for key in sorted(wanted - set(purposes_of(item))))


def _matches(path: str, patterns: Sequence[str]) -> bool:
    """A pattern without a slash is for the name alone."""
    return any(fnmatchcase(path if "/" in pattern else path.rsplit("/", 1)[-1], pattern) for pattern in patterns)


def _any_match(paths: Sequence[str], pattern: str) -> bool:
    return any(_matches(path, [pattern]) for path in paths)


def _has_text(file: Path, pattern: re.Pattern[bytes]) -> bool:
    """Searches a file piece by piece. Pieces overlap, so a match up to 4 KB long is never cut in two."""
    kept: bytes = b""
    with file.open("rb") as stream:
        while piece := stream.read(READ_AT_ONCE):
            if pattern.search(kept + piece):
                return True
            kept = piece[-MOST_TEXT:]
    return False


def _ruled(item: Item, rule: ItemRule) -> Iterator[str]:
    info: Mapping[str, object] = item.info or {}
    for key, value in rule.info.items():
        if info.get(key) != value:
            yield f"{key} is {info.get(key)!r}, not {value!r}"
    yield from (f"Info.plist has no {key}" for key in rule.info_present if key not in info)
    yield from (f"Info.plist has {key}, which it should not" for key in rule.info_absent if key in info)
    if rule.purposes is not None:
        yield from _differences("purpose text", purposes_of(item), rule.purposes)
    if rule.privacy is not None:
        yield from _privacy_problems(item.privacy, rule.privacy)
    if rule.entitlements is not None:
        rights: dict[str, object] = rights_of(item)
        yield from _differences("entitlement", rights, tuple(rule.entitlements))
        for key, value in rule.entitlements.items():
            if key in rights and value is not None and rights[key] != value:
                yield f"the entitlement {key} is {rights[key]!r}, not {value!r}"
    yield from _binary_rules(item, rule)
    problem: str | None = icon_problem(item) if rule.icon else None
    if problem is not None:
        yield problem


def _binary_rules(item: Item, rule: ItemRule) -> Iterator[str]:
    if rule.architectures is not None and architectures(item.slices) != tuple(sorted(rule.architectures)):
        yield f"is built for {', '.join(architectures(item.slices)) or 'nothing'}, not {', '.join(sorted(rule.architectures))}"
    if rule.minimum_os is not None:
        promised: str | None = minimum_of(item)
        shown: str = promised if promised is not None else _dotted(max((part.minimum_os for part in item.slices), default=()))
        if _version(shown) != _version(rule.minimum_os):
            yield f"needs {shown or 'no known system'}, not {rule.minimum_os}"
    linked: list[str] = sorted(frameworks_of(item))
    if rule.frameworks is not None:
        # A private one is reported in any app, with or without a policy.
        private: dict[str, bool] = frameworks_of(item)
        yield from (f"links {name}, which the policy does not allow" for name in linked if name not in rule.frameworks and not private[name])
    yield from (f"links {name}, which the policy forbids" for name in linked if name in rule.forbidden_frameworks)
    kinds: set[str] = {part.signature.kind if part.signature is not None else "none" for part in item.slices} or {"none"}
    if rule.signature is not None and kinds != {rule.signature}:
        yield f"its signature is {' and '.join(sorted(kinds))}, not {rule.signature}"
    if rule.hardened_runtime and not (item.slices and all(part.signature is not None and part.signature.hardened_runtime for part in item.slices)):
        yield "is signed without the hardened runtime, which notarizing needs"


def _privacy_problems(manifest: Mapping[str, object] | None, rule: PrivacyRule) -> Iterator[str]:
    if manifest is None:
        yield "has no PrivacyInfo.xcprivacy"
        return
    if manifest.get("NSPrivacyTracking", False) is not rule.tracking:
        yield f"the privacy manifest says tracking is {manifest.get('NSPrivacyTracking', False)}"
    if sorted(_list(manifest, "NSPrivacyTrackingDomains"), key=str) != sorted(rule.domains):
        yield "the privacy manifest names other tracking domains"
    apis: dict[str, object] = {}
    for entry in _records(manifest, "NSPrivacyAccessedAPITypes"):
        name: str = short(entry, "NSPrivacyAccessedAPIType", "NSPrivacyAccessedAPICategory")
        if name in apis:
            yield f"the privacy manifest declares {name} twice"
        apis[name] = sorted(_list(entry, "NSPrivacyAccessedAPITypeReasons"), key=str)
    yield from _differences("reason for using", apis, tuple(rule.apis))
    for name, reasons in rule.apis.items():
        if name in apis and apis[name] != sorted(reasons):
            yield f"the reasons for using {name} are {apis[name]}, not {sorted(reasons)}"
    uses: dict[str, object] = {short(entry, *COLLECTED): collected_use(entry) for entry in _records(manifest, "NSPrivacyCollectedDataTypes")}
    yield from _differences("collected data", uses, tuple(rule.collected))
    for name, wanted in rule.collected.items():
        use: object = uses.get(name)
        if isinstance(use, dict):
            yield from (f"collected data {name}: {key} is {use.get(key)}, not {value}" for key, value in wanted.items() if use.get(key) != _sorted(value))


def collected_use(entry: Mapping[str, object]) -> dict[str, object]:
    """How a kind of collected data is used, in the policy's words."""
    purposes: list[str] = [str(value).replace("NSPrivacyCollectedDataTypePurpose", "") for value in _list(entry, "NSPrivacyCollectedDataTypePurposes")]
    return {
        "linked": entry.get("NSPrivacyCollectedDataTypeLinked"),
        "tracking": entry.get("NSPrivacyCollectedDataTypeTracking"),
        "purposes": sorted(purposes),
    }


def short(entry: Mapping[str, object], key: str, beginning: str) -> str:
    """Apple's name without its long beginning: UserDefaults for NSPrivacyAccessedAPICategoryUserDefaults."""
    name: str = str(entry.get(key, ""))
    return name[len(beginning) :] if name.startswith(beginning) else name


def _sorted(value: object) -> object:
    return sorted(value, key=str) if isinstance(value, list) else value


def _list(source: Mapping[str, object], key: str) -> Sequence[object]:
    value: object = source.get(key, [])
    return value if isinstance(value, list) else [value]


def _records(source: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    return [entry for entry in _list(source, key) if isinstance(entry, dict)]


def _differences(what: str, present: Mapping[str, object], wanted: Sequence[str]) -> Iterator[str]:
    yield from (f"has no {what} {key}" for key in wanted if key not in present)
    yield from (f"has the {what} {key}, which the policy does not name" for key in sorted(present) if key not in wanted)


def _version(text: str) -> tuple[int, ...]:
    """A version as at least two numbers, so 17 and 17.0 are the same."""
    parts: list[int] = [int(part) for part in text.split(".") if part.isdigit()]
    while len(parts) > 2 and parts[-1] == 0:
        parts.pop()
    return tuple(parts + [0] * (2 - len(parts)))


def _dotted(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)
