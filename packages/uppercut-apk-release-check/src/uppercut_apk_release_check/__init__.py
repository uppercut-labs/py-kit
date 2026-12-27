"""Checks that an Android app file (APK) is the release you meant to ship."""

from uppercut_apk_release_check.archive import ApkUnreadable
from uppercut_apk_release_check.check import ApkFacts, Expected, Finding, check_apk, read_apk
from uppercut_apk_release_check.manifest import Manifest
from uppercut_apk_release_check.native import Library
from uppercut_apk_release_check.signature import Signatures, Signer

__all__: list[str] = [
    "ApkFacts",
    "ApkUnreadable",
    "Expected",
    "Finding",
    "Library",
    "Manifest",
    "Signatures",
    "Signer",
    "check_apk",
    "read_apk",
]
