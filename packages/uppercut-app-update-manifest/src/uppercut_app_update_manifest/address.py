"""Where a file may be downloaded from: no escapes, no `..`, no user name, no query."""

import re
from collections.abc import Sequence
from typing import Final

_SEGMENTS: Final[str] = r"[A-Za-z0-9._~+@=-]+(?:/[A-Za-z0-9._~+@=-]+)*"
_HOST: Final[str] = r"[a-z0-9]+(?:[.-]+[a-z0-9]+)*(?::[0-9]{1,5})?"
_PLACE: Final[re.Pattern[str]] = re.compile(rf"/?{_SEGMENTS}")
_FILE_ADDRESS: Final[re.Pattern[str]] = re.compile(rf"(https?://{_HOST})/{_SEGMENTS}")
_PAGE: Final[re.Pattern[str]] = re.compile(rf"https://{_HOST}(?:[/?#][!#-;=?-\[\]-~]*)?")
_MANIFEST: Final[re.Pattern[str]] = re.compile(rf"(https?://{_HOST})(/[^?#]*)?(?:[?#].*)?")
# This computer, and the name an Android emulator has for the computer it runs on.
_LOOPBACK: Final[re.Pattern[str]] = re.compile(r"http://(?:localhost|127\.0\.0\.1|10\.0\.2\.2)(?::[0-9]{1,5})?")


def is_page(value: str) -> bool:
    """Text that may be shown as a link: https only."""
    return _PAGE.fullmatch(value) is not None


def origin_of(manifest_url: str) -> str:
    """`https://host/`, or plain http on this computer. Raises ValueError for anything else."""
    match: re.Match[str] | None = _MANIFEST.fullmatch(manifest_url)
    if match is None or not _is_safe_origin(match[1]):
        raise ValueError(f"not an https address: {manifest_url}")
    return f"{match[1]}/"


def file_address(place: str, manifest_url: str, allowed: Sequence[str]) -> str | None:
    """The full address of a file, or None when it is none that the app downloads from.

    `place` is a full address, a path from the root of the manifest's own host, or a name beside the manifest.
    """
    address: str = place
    if not place.startswith(("https:", "http:")):
        if _PLACE.fullmatch(place) is None:
            return None
        manifest: re.Match[str] | None = _MANIFEST.fullmatch(manifest_url)
        path: str = (manifest[2] if manifest else None) or "/"
        folder: str = "/" if place.startswith("/") else path[: path.rindex("/") + 1]
        address = origin_of(manifest_url) + folder.removeprefix("/") + place.removeprefix("/")
    match: re.Match[str] | None = _FILE_ADDRESS.fullmatch(address)
    if match is None or not _is_safe_origin(match[1]):
        return None
    if {".", ".."} & set(address.split("/")):
        return None
    return address if address.startswith(tuple(allowed)) else None


def _is_safe_origin(origin: str) -> bool:
    return origin.startswith("https://") or _LOOPBACK.fullmatch(origin) is not None
