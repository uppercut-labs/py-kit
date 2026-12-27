"""Two published APKs, built and signed by Android's own build tools, with what aapt and apksigner say of them.

They come from the npm package of Appium's UiAutomator2 server (Apache-2.0), pinned by its hash.
Skipped without a network.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import IO, Final

import pytest
from uppercut_apk_release_check import ApkFacts, Expected, check_apk, read_apk

URL: Final[str] = (
    "https://registry.npmjs.org/appium-uiautomator2-server/-/appium-uiautomator2-server-11.10.1.tgz"
)
SHA256: Final[str] = "66c582b29f9f30d3503f2598aee9deb7f323f70173a115ac0d56ab011be43e62"
SERVER: Final[str] = "appium-uiautomator2-server-v11.10.1.apk"
TESTS: Final[str] = "appium-uiautomator2-server-debug-androidTest.apk"
CERTIFICATE: Final[str] = "a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc"


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    try:
        with urllib.request.urlopen(URL, timeout=60) as answer:
            content: bytes = answer.read()
    except (urllib.error.URLError, TimeoutError) as error:
        pytest.skip(f"npm could not be reached: {error}")
    assert hashlib.sha256(content).hexdigest() == SHA256
    target: Path = tmp_path_factory.mktemp("apks")
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        for member in archive:
            name: str = Path(member.name).name
            if name in (SERVER, TESTS):
                file: IO[bytes] | None = archive.extractfile(member)
                assert file is not None
                (target / name).write_bytes(file.read())
    return target


def test_reads_what_the_android_tools_read(folder: Path) -> None:
    facts: ApkFacts = read_apk(folder / SERVER)
    assert facts.manifest.package == "io.appium.uiautomator2.server"
    assert (facts.manifest.version_code, facts.manifest.version_name) == (355, "11.10.1")
    assert (facts.manifest.min_sdk, facts.manifest.target_sdk) == (26, 34)
    assert facts.manifest.is_debuggable
    assert len(facts.manifest.permissions) == 9
    assert "android.permission.QUERY_ALL_PACKAGES" in facts.manifest.permissions
    assert facts.certificates == (CERTIFICATE,)
    assert {signer.scheme for signer in facts.signatures.signers} == {"v2", "v3"}
    assert facts.signatures.problems == ()


def test_only_the_debuggable_build_stands_in_the_way(folder: Path) -> None:
    wanted: Expected = Expected("io.appium.uiautomator2.server", (CERTIFICATE,), newer_than=354)
    failed: list[str] = [
        finding.subject
        for finding in check_apk(read_apk(folder / SERVER), wanted)
        if finding.verdict == "FAIL"
    ]
    assert failed == ["build"]


def test_one_changed_byte(folder: Path, tmp_path: Path) -> None:
    content: bytearray = bytearray((folder / SERVER).read_bytes())
    content[3_000_000] ^= 1
    changed: Path = tmp_path / "changed.apk"
    changed.write_bytes(content)
    problems: tuple[str, ...] = read_apk(changed).signatures.problems
    assert problems == tuple(
        f"{scheme}: the file was changed after it was signed" for scheme in ("v2", "v3")
    )


def test_an_apk_without_a_version(folder: Path) -> None:
    facts: ApkFacts = read_apk(folder / TESTS)
    assert facts.manifest.package == "io.appium.uiautomator2.server.test"
    assert (facts.manifest.version_code, facts.manifest.version_name) == (None, "")
