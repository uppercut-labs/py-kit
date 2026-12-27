"""The only place that starts another program. Everything here needs a Mac; the tests put stand-ins on PATH."""

from __future__ import annotations

import stat
import subprocess
import time
from pathlib import Path
from typing import Final

from .errors import BundleError

AD_HOC: Final[str] = "-"
_LONGEST_SECONDS: Final[int] = 600
_NOTARY_SECONDS: Final[int] = 7200
_DISK_IMAGE_TRIES: Final[int] = 5


def run_tool(*command: str | Path, timeout_seconds: int = _LONGEST_SECONDS) -> str:
    """Everything the tool printed, standard error included, because codesign prints its answers there."""
    words: list[str] = [str(word) for word in command]
    try:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            words,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError as error:
        raise BundleError(
            f"there is no {words[0]} here. This step needs a Mac with Apple's Command Line Tools"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise BundleError(
            f"{words[0]} gave no answer in {timeout_seconds} seconds. A signing step that hangs is usually waiting for "
            "the keychain's password dialog"
        ) from error
    if done.returncode != 0:
        said: str = done.stdout.strip()
        hint: str = ""
        if "errSecInternalComponent" in said:
            hint = ". The login keychain is locked in this session, as it is over ssh. Run this in the desktop session"
        raise BundleError(f"{' '.join(words[:2])} failed with exit status {done.returncode}: {said}{hint}")
    return done.stdout


def sign(
    path: Path,
    identity: str,
    *,
    hardened: bool = False,
    entitlements: Path | None = None,
    identifier: str | None = None,
) -> None:
    """Sign one item. Never with --deep, which Apple advises against: it gives every item the same options."""
    options: list[str | Path] = ["--timestamp=none" if identity == AD_HOC else "--timestamp"]
    if hardened:
        options += ["--options", "runtime"]
    if entitlements is not None:
        options += ["--entitlements", entitlements]
    if identifier is not None:
        options += ["--identifier", identifier]
    run_tool("codesign", "--force", "--sign", identity, *options, path)


def verify_signature(app: Path) -> None:
    run_tool("codesign", "--verify", "--deep", "--strict", "--verbose=2", app)


def describe_signature(path: Path) -> str:
    return run_tool("codesign", "--display", "--verbose=4", path)


def make_writable(app: Path) -> None:
    """Libraries and resources are often read-only where they come from, and xattr and codesign refuse such a file."""
    for path in (app, *app.rglob("*")):
        if not path.is_symlink():
            mode: int = stat.S_IMODE(path.stat().st_mode)
            if not mode & stat.S_IWUSR:
                path.chmod(mode | stat.S_IWUSR)


def clear_attributes(app: Path) -> None:
    """Take off the quarantine mark and Finder details that came along with copied files. codesign refuses the latter."""
    run_tool("xattr", "-cr", app)


def edit_links(binary: Path, *edits: str) -> None:
    run_tool("install_name_tool", *edits, binary)


def resize_png(source: Path, pixels: int, destination: Path) -> None:
    run_tool("sips", "-s", "format", "png", "-z", str(pixels), str(pixels), source, "--out", destination)


def pack_iconset(folder: Path, icon: Path) -> None:
    run_tool("iconutil", "--convert", "icns", "--output", icon, folder)


def copy_tree(source: Path, destination: Path) -> None:
    run_tool("ditto", source, destination)


def zip_app(app: Path, archive: Path) -> None:
    run_tool("ditto", "-c", "-k", "--keepParent", app, archive)


def create_disk_image(folder: Path, volume: str, image: Path) -> None:
    """Never with -quiet, which hides the reason of a failure too. "Resource busy" goes away by itself: a scanner or
    Spotlight still holds the image that hdiutil has mounted to fill it."""
    options: tuple[str | Path, ...] = ("-volname", volume, "-srcfolder", folder, "-fs", "HFS+", "-format", "UDZO")
    for left in reversed(range(_DISK_IMAGE_TRIES)):
        try:
            run_tool("hdiutil", "create", *options, image)
            run_tool("hdiutil", "verify", image)
            return
        except BundleError as error:
            image.unlink(missing_ok=True)
            if left == 0 or "Resource busy" not in str(error):
                raise
            time.sleep(2)


def submit_to_notary(archive: Path, profile: str) -> str:
    """The answer as JSON text. The credentials stay in the keychain, under the profile's name."""
    return run_tool(
        "xcrun", "notarytool", "submit", archive, "--keychain-profile", profile, "--wait", "--output-format", "json",
        timeout_seconds=_NOTARY_SECONDS,
    )  # fmt: skip


def notary_log(submission: str, profile: str) -> str:
    return run_tool("xcrun", "notarytool", "log", submission, "--keychain-profile", profile)


def staple(path: Path) -> None:
    run_tool("xcrun", "stapler", "staple", path)
    run_tool("xcrun", "stapler", "validate", path)
