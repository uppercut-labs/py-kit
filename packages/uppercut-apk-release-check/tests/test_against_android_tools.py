"""The package held against Android's own tools: aapt, apksigner and zipalign.

Skipped where they are not installed. On Ubuntu: `apt-get install aapt apksigner zipalign`. With
FRAMEWORK_RES naming a framework-res.apk or android.jar, aapt also builds the APKs from a written
manifest. With APK_SAMPLES naming a folder, every APK in it is compared too.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Final

import pytest
from uppercut_apk_release_check import read_apk
from uppercut_apk_release_check.check import ApkFacts

from .apk_builder import (
    App,
    File,
    Signing,
    app_files,
    identity,
    library,
    pack,
    sign,
)

SAMPLES: Final[str] = os.environ.get("APK_SAMPLES", "")
FRAMEWORK: Final[str] = os.environ.get("FRAMEWORK_RES", "")

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("aapt", "apksigner", "zipalign", "keytool")),
    reason="aapt, apksigner, zipalign and keytool are not all installed",
)


def tool(*command: str | Path) -> str:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [str(part) for part in command],
        capture_output=True,
        text=True,
        check=False,
        timeout=200,
    )
    assert done.returncode == 0, f"{command}: {done.stdout}{done.stderr}"
    return done.stdout


def has_newer_signature(facts: ApkFacts) -> bool:
    return bool(facts.signatures.signers or facts.signatures.problems)


def compare(path: Path) -> ApkFacts:
    """Reads one APK both ways and requires the same answers."""
    facts: ApkFacts = read_apk(path)
    badging: str = tool("aapt", "dump", "badging", path)
    first: re.Match[str] | None = re.search(
        r"^package: name='([^']*)' versionCode='(\d*)' versionName='([^']*)'", badging, re.MULTILINE
    )
    assert first is not None
    code: int | None = facts.manifest.version_code
    assert first.groups() == (
        facts.manifest.package,
        "" if code is None else str(code & 0xFFFFFFFF),
        facts.manifest.version_name,
    )
    assert re.findall(r"^sdkVersion:'(\d+)'", badging, re.MULTILINE) == [
        str(facts.manifest.min_sdk)
    ]
    target: list[str] = re.findall(r"^targetSdkVersion:'(\d+)'", badging, re.MULTILINE)
    assert (target or [str(facts.manifest.min_sdk)]) == [str(facts.manifest.target_sdk)]
    assert ("application-debuggable" in badging) == facts.manifest.is_debuggable
    assert ("testOnly='-1'" in badging) == facts.manifest.is_test_only
    # aapt also lists what Android adds by itself, which the manifest does not say.
    implied: set[str] = set(
        re.findall(r"^\s*uses-implied-permission: name='([^']+)'", badging, re.MULTILINE)
    )
    permissions: set[str] = set(
        re.findall(r"^uses-permission(?:-sdk-23)?: name='([^']+)'", badging, re.MULTILINE)
    )
    assert permissions - implied == set(facts.manifest.permissions) - implied
    code_line: re.Match[str] | None = re.search(r"^native-code: (.*)$", badging, re.MULTILINE)
    abis: set[str] = set() if code_line is None else set(re.findall(r"'([^']+)'", code_line[1]))
    assert abis - {""} == set(facts.abis)

    verified: subprocess.CompletedProcess[str] = subprocess.run(
        ["apksigner", "verify", "--verbose", "--print-certs", str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=200,
    )
    ours: bool = bool(facts.signatures.signers) and not facts.signatures.problems
    uses_v1_alone: bool = facts.signatures.has_v1 and not has_newer_signature(facts)
    if uses_v1_alone:
        assert re.findall(r"using v[23](?:\.1)? scheme .*: true", verified.stdout) == []
        return facts
    assert ours == (verified.returncode == 0), verified.stdout + verified.stderr
    if ours:
        schemes: set[str] = set(re.findall(r"using (v[23](?:\.1)?) scheme .*: true", verified.stdout))
        assert schemes == {signer.scheme for signer in facts.signatures.signers}
        digests: set[str] = set(
            re.findall(
                r"^(?:V[\d.]+ )?Signer\b.* certificate SHA-256 digest: (\w+)", verified.stdout, re.MULTILINE
            )
        )
        assert digests <= set(facts.certificates)
        assert digests
    return facts


@pytest.fixture(scope="module")
def keys(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder: Path = tmp_path_factory.mktemp("keys")
    made: dict[str, Path] = {}
    for name, algorithm, size in (
        ("rsa", "RSA", "2048"),
        ("rsa4096", "RSA", "4096"),
        ("p256", "EC", "256"),
        ("p384", "EC", "384"),
        ("p521", "EC", "521"),
    ):
        made[name] = folder / f"{name}.p12"
        command: list[str | Path] = ["keytool", "-genkeypair", "-keystore", made[name]]
        command += ["-storetype", "PKCS12", "-storepass", "for-tests", "-alias", name]
        command += ["-keyalg", algorithm, "-keysize", size, "-dname", f"CN={name}"]
        tool(*command, "-validity", "10000")
    return made


def apksign(source: Path, target: Path, *keystores: Path, options: tuple[str, ...] = ()) -> None:
    command: list[str | Path] = ["apksigner", "sign", *options, "--out", target]
    for index, keystore in enumerate(keystores):
        command += ["--next-signer"] if index else []
        command += [
            "--ks",
            keystore,
            "--ks-key-alias",
            keystore.stem,
            "--ks-pass",
            "pass:for-tests",
        ]
    tool(*command, source)


@pytest.mark.parametrize("key", ["rsa", "rsa4096", "p256", "p384", "p521"])
def test_apksigner_made_it_and_we_agree(tmp_path: Path, keys: dict[str, Path], key: str) -> None:
    source: Path = tmp_path / "unsigned.apk"
    source.write_bytes(pack([*app_files(App()), File("assets/big", os.urandom(1_300_000), True)]))
    signed: Path = tmp_path / "signed.apk"
    apksign(source, signed, keys[key])
    facts: ApkFacts = compare(signed)
    assert {signer.scheme for signer in facts.signatures.signers} >= {"v2"}

    altered: bytearray = bytearray(signed.read_bytes())
    altered[700_000] ^= 1
    broken: Path = tmp_path / "altered.apk"
    broken.write_bytes(altered)
    assert compare(broken).signatures.problems != ()


def test_two_signers_and_the_old_scheme(tmp_path: Path, keys: dict[str, Path]) -> None:
    source: Path = tmp_path / "unsigned.apk"
    source.write_bytes(pack(app_files(App(min_sdk=21))))
    both: Path = tmp_path / "both.apk"
    apksign(source, both, keys["rsa"], keys["p256"], options=("--v3-signing-enabled", "false"))
    facts: ApkFacts = compare(both)
    assert len(facts.certificates) == 2
    assert facts.signatures.has_v1

    old: Path = tmp_path / "old.apk"
    only_v1: tuple[str, ...] = ("--v2-signing-enabled", "false", "--v3-signing-enabled", "false")
    apksign(source, old, keys["rsa"], options=only_v1)
    facts = read_apk(old)
    assert facts.signatures.has_v1
    assert facts.signatures.signers == ()


def test_a_rotated_key(tmp_path: Path, keys: dict[str, Path]) -> None:
    lineage: Path = tmp_path / "lineage"
    command: list[str | Path] = ["apksigner", "rotate", "--out", lineage]
    for flag, key in (("--old-signer", "rsa"), ("--new-signer", "p256")):
        command += [flag, "--ks", keys[key], "--ks-key-alias", key, "--ks-pass", "pass:for-tests"]
    tool(*command)
    source: Path = tmp_path / "unsigned.apk"
    source.write_bytes(pack(app_files(App())))
    signed: Path = tmp_path / "signed.apk"
    apksign(source, signed, keys["rsa"], keys["p256"], options=("--lineage", str(lineage)))
    facts: ApkFacts = compare(signed)
    assert len(facts.certificates) == 2


@pytest.mark.parametrize("utf8", [False, True])
def test_android_reads_what_our_builder_writes(tmp_path: Path, utf8: bool) -> None:
    app: App = App(
        debuggable=True,
        permissions=("android.permission.CAMERA", "android.permission.INTERNET"),
        features=("android.hardware.camera",),
        utf8=utf8,
    )
    files: list[File] = [*app_files(app), File("lib/arm64-v8a/liba.so", library(), True, 16384)]
    path: Path = tmp_path / "app.apk"
    path.write_bytes(sign(pack(files), Signing((identity(),)), Signing((identity(),), "v3")))
    facts: ApkFacts = compare(path)
    assert facts.abis == ("arm64-v8a",)


def test_zipalign_agrees_about_where_files_start(tmp_path: Path) -> None:
    askew: list[File] = app_files(App())
    askew[2] = replace(askew[2], shift=2)
    path: Path = tmp_path / "askew.apk"
    path.write_bytes(pack(askew))
    assert not read_apk(path).is_resource_table_mappable
    fixed: Path = tmp_path / "fixed.apk"
    tool("zipalign", "4", path, fixed)
    assert read_apk(fixed).is_resource_table_mappable


@pytest.mark.skipif(not FRAMEWORK, reason="FRAMEWORK_RES is not set")
def test_an_apk_that_aapt_built(tmp_path: Path, keys: dict[str, Path]) -> None:
    manifest: Path = tmp_path / "AndroidManifest.xml"
    manifest.write_text(
        """<manifest xmlns:android="http://schemas.android.com/apk/res/android"
            package="com.example.built" android:versionCode="7" android:versionName="0.7">
          <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="33"/>
          <uses-permission android:name="android.permission.INTERNET"/>
          <uses-permission-sdk-23 android:name="android.permission.CAMERA"/>
          <uses-feature android:name="android.hardware.camera" android:required="false"/>
          <application android:debuggable="true" android:testOnly="true"
            android:extractNativeLibs="false" android:hasCode="false"/>
        </manifest>""",
        encoding="utf-8",
    )
    source: Path = tmp_path / "unsigned.apk"
    tool("aapt", "package", "-M", manifest, "-I", FRAMEWORK, "-F", source)
    signed: Path = tmp_path / "signed.apk"
    apksign(source, signed, keys["p256"])
    facts: ApkFacts = compare(signed)
    assert facts.manifest.permissions == (
        "android.permission.CAMERA",
        "android.permission.INTERNET",
    )
    assert facts.manifest.features == ("android.hardware.camera",)
    assert facts.manifest.is_test_only
    assert facts.manifest.is_debuggable
    assert not facts.manifest.extracts_native_libs
    assert facts.manifest.version_code == 7


@pytest.mark.skipif(not SAMPLES, reason="APK_SAMPLES is not set")
def test_every_sample() -> None:
    samples: list[Path] = sorted(Path(SAMPLES).rglob("*.apk"))
    assert samples
    for sample in samples:
        compare(sample)
