"""The contents of Info.plist."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, Union

from .errors import BundleError

if TYPE_CHECKING:
    from typing import TypeAlias

PlistValue: TypeAlias = Union[str, int, float, bool, list["PlistValue"], dict[str, "PlistValue"]]

_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_VERSION: Final[re.Pattern[str]] = re.compile(r"(\d+(\.\d+){0,2})(-[0-9A-Za-z.-]+)?")


def info_plist(
    *,
    name: str,
    identifier: str,
    version: str,
    build: str | None,
    executable: str,
    minimum_macos: str,
    icon: str | None,
    extra: Mapping[str, PlistValue],
) -> dict[str, PlistValue]:
    """The standard keys, then `extra`, which may not repeat one of them.

    macOS takes only numbers as a version, so `1.2.0-beta.1` becomes 1.2.0. The build number is the version unless
    one is given.
    """
    if not name or "/" in name or ":" in name or name.startswith("."):
        raise BundleError(f"{name!r} cannot be the name of an app")
    if _IDENTIFIER.fullmatch(identifier) is None:
        raise BundleError(f"{identifier!r} is not a bundle ID such as com.example.app")
    matched: re.Match[str] | None = _VERSION.fullmatch(version)
    if matched is None:
        raise BundleError(f"{version!r} is not a version such as 1.2.0")
    if build is not None and re.fullmatch(r"\d+(\.\d+){0,2}", build) is None:
        raise BundleError(f"{build!r} is not a build number such as 42 or 1.2.0")
    if re.fullmatch(r"\d+(\.\d+){0,2}", minimum_macos) is None:
        raise BundleError(f"{minimum_macos!r} is not a macOS version such as 13.0")
    info: dict[str, PlistValue] = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": name,
        "CFBundleExecutable": executable,
        "CFBundleIdentifier": identifier,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": matched.group(1),
        "CFBundleVersion": build or matched.group(1),
        "LSMinimumSystemVersion": minimum_macos,
        "NSHighResolutionCapable": True,
    }
    if icon is not None:
        info["CFBundleIconFile"] = icon
    repeated: list[str] = sorted(info.keys() & extra.keys())
    if repeated:
        raise BundleError(f"{repeated[0]} has an option of its own")
    return {**info, **extra}
