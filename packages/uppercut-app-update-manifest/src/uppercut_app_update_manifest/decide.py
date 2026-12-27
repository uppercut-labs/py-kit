"""What an app does with a manifest it has read."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

from uppercut_app_update_manifest.reader import Update, UpdateFile
from uppercut_app_update_manifest.versions import compare_systems, compare_versions, is_version


@dataclass(frozen=True)
class Installed:
    version: str
    targets: Sequence[str]
    """What this computer can install, best first, such as `["linux-x64-deb", "linux-x64-tar"]`. Empty: only a page."""
    version_code: int | None = None
    """Android's number for this build. When both sides have one, it decides."""
    system: str | None = None
    """This system's own version, when the app knows it: an Android API level, `14.2`, `10.0.26100`."""


@dataclass(frozen=True)
class Offer:
    version: str
    file: UpdateFile | None = None
    """The file to install. None when there is only a page to open."""


@dataclass(frozen=True)
class AlreadyCurrent:
    """This version is the newest, or newer than the manifest says. Never offer an older one."""


@dataclass(frozen=True)
class SystemTooOld:
    min_system: str


@dataclass(frozen=True)
class NoFile:
    """There is a newer version, but nothing for this computer, and no page."""


@dataclass(frozen=True)
class CannotCompare:
    """Neither side can be told to be newer, such as `Winter release` without a version code."""


Decision: TypeAlias = Offer | AlreadyCurrent | SystemTooOld | NoFile | CannotCompare


def decide_update(update: Update, installed: Installed) -> Decision:
    order: int | None = _compare_with_installed(update, installed)
    if order is None:
        return CannotCompare()
    if order <= 0:
        return AlreadyCurrent()
    fitting: list[UpdateFile] = [
        file for target in installed.targets for file in update.files if file.target == target
    ]
    if not fitting:
        return NoFile() if update.page is None else Offer(update.version)
    for file in fitting:
        if file.min_system is None or installed.system is None:
            return Offer(update.version, file)
        if compare_systems(installed.system, file.min_system) >= 0:
            return Offer(update.version, file)
    return SystemTooOld(fitting[0].min_system or "")


def is_check_due(last_attempt_ms: int | None, now_ms: int, interval_ms: int) -> bool:
    """Whether it is time to ask again. Keep the time of each attempt, not only of the ones that worked.

    A clock that was set back counts as due.
    """
    return last_attempt_ms is None or now_ms < last_attempt_ms or now_ms - last_attempt_ms >= interval_ms


def _compare_with_installed(update: Update, installed: Installed) -> int | None:
    if update.version_code is not None and installed.version_code is not None:
        return update.version_code - installed.version_code
    if not is_version(update.version) or not is_version(installed.version):
        return None
    return compare_versions(update.version, installed.version)
