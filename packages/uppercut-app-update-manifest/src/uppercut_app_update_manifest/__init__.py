"""Reads the manifest that tells an app about a new version, and decides whether to offer it.

The rule is in the README. The cases in the tests are what this reader and the TypeScript one, @uppercut-labs/app-update-manifest,
must both answer the same.
"""

from uppercut_app_update_manifest.decide import (
    AlreadyCurrent,
    CannotCompare,
    Decision,
    Installed,
    NoFile,
    Offer,
    SystemTooOld,
    decide_update,
    is_check_due,
)
from uppercut_app_update_manifest.reader import (
    MAX_MANIFEST_BYTES,
    NoUpdate,
    RefusedManifest,
    RefusedRule,
    Shape,
    Update,
    UpdateFile,
    is_intact,
    read_update,
)
from uppercut_app_update_manifest.versions import compare_systems, compare_versions, is_version

__all__ = [
    "MAX_MANIFEST_BYTES",
    "AlreadyCurrent",
    "CannotCompare",
    "Decision",
    "Installed",
    "NoFile",
    "NoUpdate",
    "Offer",
    "RefusedManifest",
    "RefusedRule",
    "Shape",
    "SystemTooOld",
    "Update",
    "UpdateFile",
    "compare_systems",
    "compare_versions",
    "decide_update",
    "is_check_due",
    "is_intact",
    "is_version",
    "read_update",
]
