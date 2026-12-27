"""Each rule of the check, on an APK that breaks that rule and nothing else."""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from uppercut_apk_release_check import ApkUnreadable, Expected, Finding, check_apk, read_apk
from uppercut_apk_release_check.check import ApkFacts

from .apk_builder import (
    PACKAGE,
    App,
    File,
    Identity,
    OtherKind,
    Reference,
    Signing,
    app_files,
    binary_manifest,
    build,
    identity,
    library,
    pack,
    sign,
    with_block,
)


def expected(**changes: object) -> Expected:
    base: Expected = Expected(package=PACKAGE, certificates=(identity().sha256,), newer_than=11)
    return replace(base, **changes)  # type: ignore[arg-type]  # a test names real fields


def read(folder: Path, content: bytes) -> ApkFacts:
    path: Path = folder / "app.apk"
    path.write_bytes(content)
    return read_apk(path)


def failures(folder: Path, content: bytes, wanted: Expected | None = None) -> dict[str, str]:
    findings: tuple[Finding, ...] = check_apk(read(folder, content), wanted or expected())
    return {finding.subject: finding.detail for finding in findings if finding.verdict == "FAIL"}


def test_a_good_release_passes_every_check(tmp_path: Path) -> None:
    wanted: Expected = expected(
        min_sdk=26,
        target_sdk=35,
        permissions=("android.permission.INTERNET",),
        features=("android.hardware.vr.headtracking",),
        abis=("arm64-v8a",),
        max_bytes=100_000,
    )
    apk: bytes = build(
        App(features=("android.hardware.vr.headtracking",)),
        (File("lib/arm64-v8a/libgame.so", library(), is_stored=True, alignment=16384),),
    )
    assert failures(tmp_path, apk, wanted) == {}
    subjects: list[str] = [finding.subject for finding in check_apk(read(tmp_path, apk), wanted)]
    assert len(subjects) == 13
    assert len(set(subjects)) == 13


@pytest.mark.parametrize("utf8", [False, True])
def test_reads_the_manifest_in_both_text_forms(tmp_path: Path, utf8: bool) -> None:
    long_name: str = "1.2.0-" + "x" * 200 + "\u00e9\U0001f600"
    facts: ApkFacts = read(tmp_path, build(utf8=utf8, version_name=long_name))
    assert facts.manifest.package == PACKAGE
    assert facts.manifest.version_code == 12
    assert facts.manifest.version_name == long_name
    assert facts.manifest.permissions == ("android.permission.INTERNET",)
    assert (facts.manifest.min_sdk, facts.manifest.target_sdk) == (26, 35)


def test_another_package(tmp_path: Path) -> None:
    found: dict[str, str] = failures(tmp_path, build(package=f"{PACKAGE}.debug"))
    assert found == {"package": f"{PACKAGE}.debug, not {PACKAGE}"}


@pytest.mark.parametrize("newer_than", [12, 13])
def test_a_version_that_is_not_newer(tmp_path: Path, newer_than: int) -> None:
    found: dict[str, str] = failures(tmp_path, build(), expected(newer_than=newer_than))
    assert found == {"version": f"12 (1.2.0) is not newer than {newer_than}"}


def test_the_first_release_has_nothing_to_be_newer_than(tmp_path: Path) -> None:
    assert failures(tmp_path, build(), expected(newer_than=None)) == {}


def test_a_long_version_code_uses_both_halves(tmp_path: Path) -> None:
    facts: ApkFacts = read(tmp_path, build(version_code=1, version_code_major=2))
    assert facts.manifest.version_code == 2 * 2**32 + 1


def test_a_missing_version(tmp_path: Path) -> None:
    assert "no version code" in failures(tmp_path, build(version_code=None))["version"]
    assert "no version name" in failures(tmp_path, build(version_name=None))["version"]


def test_a_debuggable_build(tmp_path: Path) -> None:
    apk: bytes = build(debuggable=True)
    assert list(failures(tmp_path, apk)) == ["build"]
    assert failures(tmp_path, apk, expected(allow_debuggable=True)) == {}


def test_a_test_only_build_and_a_split(tmp_path: Path) -> None:
    allowed: Expected = expected(allow_debuggable=True)
    assert "tests only" in failures(tmp_path, build(test_only=True), allowed)["build"]
    assert "config.arm64_v8a" in failures(tmp_path, build(split="config.arm64_v8a"))["build"]


@pytest.mark.parametrize(
    "app", [App(split_required=True), App(required_split_types="base__abi,base__density")]
)
def test_the_first_part_of_a_split_app(tmp_path: Path, app: App) -> None:
    assert "without the others" in failures(tmp_path, build(app))["build"]


def test_sdk_levels(tmp_path: Path) -> None:
    found: dict[str, str] = failures(tmp_path, build(), expected(min_sdk=29, target_sdk=36))
    assert found == {"min SDK": "26, not 29", "target SDK": "35, not 36"}


def test_permissions_that_came_or_went(tmp_path: Path) -> None:
    wanted: Expected = expected(permissions=("android.permission.CAMERA",))
    assert failures(tmp_path, build(), wanted) == {
        "permissions": "not expected: android.permission.INTERNET;"
        " missing: android.permission.CAMERA"
    }
    assert "not expected" in failures(tmp_path, build(), expected(permissions=()))["permissions"]


def test_a_permission_under_the_older_tag_name(tmp_path: Path) -> None:
    apk: bytes = build(App(permissions_from_sdk_23=("android.permission.CAMERA",)))
    wanted: Expected = expected(permissions=("android.permission.INTERNET",))
    assert failures(tmp_path, apk, wanted) == {
        "permissions": "not expected: android.permission.CAMERA"
    }


def test_a_missing_feature(tmp_path: Path) -> None:
    wanted: Expected = expected(features=("android.hardware.vr.headtracking",))
    assert list(failures(tmp_path, build(), wanted)) == ["features"]


def test_processors(tmp_path: Path) -> None:
    files: tuple[File, ...] = (
        File("lib/arm64-v8a/liba.so", library(), is_stored=True, alignment=16384),
        File("lib/x86_64/liba.so", library(), is_stored=True, alignment=16384),
    )
    apk: bytes = build(extra=files)
    assert failures(tmp_path, apk, expected(abis=("arm64-v8a",))) == {
        "processors": "arm64-v8a, x86_64, not arm64-v8a"
    }
    assert failures(tmp_path, apk, expected(abis=("x86_64", "arm64-v8a"))) == {}
    assert failures(tmp_path, build(), expected(abis=("arm64-v8a",))) == {
        "processors": "none, not arm64-v8a"
    }


def test_size(tmp_path: Path) -> None:
    apk: bytes = build()
    assert failures(tmp_path, apk, expected(max_bytes=len(apk))) == {}
    assert list(failures(tmp_path, apk, expected(max_bytes=len(apk) - 1))) == ["size"]


def test_a_library_at_the_wrong_place_for_large_pages(tmp_path: Path) -> None:
    files: tuple[File, ...] = (
        File("assets/filler", bytes(5000), is_stored=True),
        File("lib/arm64-v8a/libgame.so", library(), is_stored=True, alignment=4096),
    )
    apk: bytes = build(extra=files)
    assert failures(tmp_path, apk) == {
        "pages": "lib/arm64-v8a/libgame.so does not start at a multiple of 16384 bytes"
    }
    assert failures(tmp_path, apk, expected(page_size=4096)) == {}


def test_a_library_linked_for_small_pages(tmp_path: Path) -> None:
    file: File = File("lib/arm64-v8a/libgame.so", library(4096), is_stored=True, alignment=16384)
    found: dict[str, str] = failures(tmp_path, build(extra=(file,)))
    assert found == {
        "pages": "lib/arm64-v8a/libgame.so was linked for pages of 4096 bytes, not 16384"
    }
    packed: File = replace(file, is_stored=False)
    assert (
        "linked for" in failures(tmp_path, build(App(extract_native_libs=True), (packed,)))["pages"]
    )


def test_a_library_that_names_no_alignment(tmp_path: Path) -> None:
    file: File = File("lib/arm64-v8a/libgame.so", library(0), is_stored=True, alignment=16384)
    assert "pages of 0 bytes" in failures(tmp_path, build(extra=(file,)))["pages"]


def test_a_32_bit_library_needs_small_pages_only(tmp_path: Path) -> None:
    file: File = File(
        "lib/armeabi-v7a/libgame.so", library(4096, is_64_bit=False), is_stored=True, alignment=4096
    )
    assert failures(tmp_path, build(extra=(file,))) == {}
    askew: File = replace(file, alignment=4, name="lib/armeabi-v7a/libgame2.so")
    assert "multiple of 4096" in failures(tmp_path, build(extra=(file, askew)))["pages"]


def test_a_compressed_library_that_android_may_not_unpack(tmp_path: Path) -> None:
    file: File = File("lib/arm64-v8a/libgame.so", library())
    assert "forbids unpacking" in failures(tmp_path, build(extra=(file,)))["pages"]
    assert failures(tmp_path, build(App(extract_native_libs=None), (file,))) == {}


def test_a_resource_table_android_cannot_map(tmp_path: Path) -> None:
    good: list[File] = app_files(App())
    for table in (replace(good[2], is_stored=False), replace(good[2], shift=2)):
        apk: bytes = sign(pack([*good[:2], table]), Signing((identity(),)))
        assert list(failures(tmp_path, apk)) == ["resources"]


def test_an_older_target_may_compress_its_resource_table(tmp_path: Path) -> None:
    files: list[File] = app_files(App(target_sdk=29))
    files[2] = replace(files[2], is_stored=False)
    assert failures(tmp_path, sign(pack(files), Signing((identity(),)))) == {}


# Signatures


@pytest.mark.parametrize(
    ("kind", "algorithm"),
    [
        ("rsa", 0x0101),
        ("rsa", 0x0102),
        ("rsa", 0x0103),
        ("rsa-4096", 0x0104),
        ("p256", 0x0201),
        ("p384", 0x0202),
        ("p521", 0x0202),
        ("p256", 0x0202),
    ],
)
@pytest.mark.parametrize("scheme", ["v2", "v3"])
def test_every_way_of_signing_is_checked(
    tmp_path: Path, kind: str, algorithm: int, scheme: str
) -> None:
    signer: Identity = identity(kind)
    app: App = App(min_sdk=28)
    unsigned: bytes = pack([*app_files(app), File("assets/big", bytes(2_500_000), True)])
    apk: bytes = sign(unsigned, Signing((signer,), scheme, algorithm))
    wanted: Expected = expected(certificates=(signer.sha256,))
    assert failures(tmp_path, apk, wanted) == {}

    changed: bytearray = bytearray(apk)
    changed[1_500_000] ^= 1
    found: dict[str, str] = failures(tmp_path, bytes(changed), wanted)
    assert found["signature"] == f"{scheme}: the file was changed after it was signed"
    assert found["certificate"] == "no signature proves a certificate"


def test_a_signature_made_by_someone_else(tmp_path: Path) -> None:
    for kind in ("rsa", "p256"):
        signer: Identity = identity(kind)
        apk: bytearray = bytearray(sign(pack(app_files(App())), Signing((signer,))))
        # The certificate is signed data too, so one changed letter breaks the signature.
        apk[apk.index(b"release")] ^= 1
        found: dict[str, str] = failures(
            tmp_path, bytes(apk), expected(certificates=(signer.sha256,))
        )
        assert found["signature"] == "v2: the signature does not match its key"


def test_the_right_certificate_with_another_key(tmp_path: Path) -> None:
    thief: Identity = identity("rsa", "thief")
    apk: bytes = sign(pack(app_files(App())), Signing((thief,), certificate_of=identity()))
    assert failures(tmp_path, apk)["signature"] == "v2: its certificate belongs to another key"


def test_another_certificate(tmp_path: Path) -> None:
    other: Identity = identity("rsa", "Android Debug")
    apk: bytes = sign(pack(app_files(App())), Signing((other,)))
    assert failures(tmp_path, apk) == {
        "certificate": f"signed by {other.sha256}, which is not the release key"
    }


def test_two_signers(tmp_path: Path) -> None:
    other: Identity = identity("p256", "other")
    apk: bytes = sign(pack(app_files(App())), Signing((identity(), other)))
    found: dict[str, str] = failures(tmp_path, apk)
    assert found["signature"] == "2 signers, not 1"
    assert other.sha256 in found["certificate"]


def test_v3_signed_by_a_stranger_beside_a_good_v2(tmp_path: Path) -> None:
    other: Identity = identity("p256", "other")
    apk: bytes = sign(pack(app_files(App())), Signing((identity(),)), Signing((other,), "v3"))
    assert list(failures(tmp_path, apk)) == ["certificate"]


def test_a_newer_signature_that_was_taken_out(tmp_path: Path) -> None:
    v2: Signing = Signing((identity(),), attributes=((0xBEEFF00D, struct.pack("<I", 3)),))
    v3: Signing = Signing((identity(),), "v3")
    unsigned: bytes = pack(app_files(App()))
    assert failures(tmp_path, sign(unsigned, v2, v3)) == {}
    assert "v3 as well" in failures(tmp_path, sign(unsigned, v2))["signature"]
    rotated: Signing = replace(v3, attributes=((0x559F8B02, struct.pack("<I", 33)),))
    assert "v3.1 as well" in failures(tmp_path, sign(unsigned, rotated))["signature"]


def test_a_v3_signature_alone_does_not_install_on_android_8(tmp_path: Path) -> None:
    v3: Signing = Signing((identity(),), "v3")
    old: bytes = sign(pack(app_files(App(min_sdk=26))), v3)
    assert "below API 28" in failures(tmp_path, old)["signature"]
    assert failures(tmp_path, sign(pack(app_files(App(min_sdk=28))), v3)) == {}


def test_android_versions_changed_outside_the_signature(tmp_path: Path) -> None:
    signing: Signing = Signing((identity(),), "v3", sdk_range_outside=(1, 2))
    apk: bytes = sign(pack(app_files(App())), signing)
    assert "Android versions" in failures(tmp_path, apk)["signature"]


def test_an_algorithm_nobody_knows_is_not_a_pass(tmp_path: Path) -> None:
    apk: bytes = sign(pack(app_files(App())), Signing((identity(),), algorithm=0x0421))
    assert "0x0421" in failures(tmp_path, apk)["signature"]


def test_unsigned_and_v1_only(tmp_path: Path) -> None:
    files: list[File] = app_files(App())
    assert failures(tmp_path, pack(files))["signature"] == "it is not signed"
    files.append(File("META-INF/CERT.RSA", b"x"))
    assert "old v1" in failures(tmp_path, pack(files))["signature"]
    # A folder further down may hold a file of that name, and it signs nothing.
    files[-1] = File("META-INF/services/CERT.RSA", b"x")
    assert failures(tmp_path, pack(files))["signature"] == "it is not signed"


def test_an_old_phone_needs_the_v1_signature_too(tmp_path: Path) -> None:
    assert "API 24" in failures(tmp_path, build(min_sdk=23))["signature"]
    assert failures(tmp_path, build(App(min_sdk=23), (File("META-INF/CERT.RSA", b"x"),))) == {}


@pytest.mark.parametrize("cut", [1, 5, 40, 200])
def test_a_damaged_signature_value(tmp_path: Path, cut: int) -> None:
    good: bytes = sign(pack(app_files(App())), Signing((identity(),)))
    block: int = good.index(struct.pack("<I", 0x7109871A)) + 4
    size: int = struct.unpack_from("<Q", good, block - 12)[0] - 4
    value: bytes = good[block : block + size - cut]
    pair: bytes = struct.pack("<QI", len(value) + 4, 0x7109871A) + value
    apk: bytes = with_block(pack(app_files(App())), pair)
    assert failures(tmp_path, apk)["signature"].startswith("v2: ")


# Files that are no APK


def test_a_file_cut_short_anywhere_is_never_a_pass(tmp_path: Path) -> None:
    apk: bytes = build()
    for size in range(0, len(apk), 97):
        with pytest.raises(ApkUnreadable):
            read(tmp_path, apk[:size])


def test_bytes_after_the_end(tmp_path: Path) -> None:
    with pytest.raises(ApkUnreadable):
        read(tmp_path, build() + b"more")


def test_a_zip_comment_is_signed_as_well(tmp_path: Path) -> None:
    apk: bytes = sign(pack(app_files(App()), comment=b"built by hand"), Signing((identity(),)))
    assert failures(tmp_path, apk) == {}
    assert "changed" in failures(tmp_path, apk.replace(b"by hand", b"by HAND"))["signature"]


def test_two_files_of_one_name(tmp_path: Path) -> None:
    with pytest.raises(ApkUnreadable, match="both named classes.dex"):
        read(tmp_path, build(extra=(File("classes.dex", b"other code"),)))


def test_a_zip_that_is_no_app(tmp_path: Path) -> None:
    with pytest.raises(ApkUnreadable, match="AndroidManifest.xml"):
        read(tmp_path, pack([File("readme.txt", b"hello")]))
    with pytest.raises(ApkUnreadable, match="binary form"):
        read(tmp_path, pack([File("AndroidManifest.xml", b"<manifest package='a'/>")]))


def test_a_zip_directory_no_program_can_read(tmp_path: Path) -> None:
    good: bytes = build()
    entry: int = good.index(b"PK\x01\x02")
    # A version of the zip format that does not exist, and a UTF-8 name that is none.
    for offset, value in ((6, b"\xff\x00"), (8, b"\x00\x08")):
        broken: bytearray = bytearray(good)
        broken[entry + offset : entry + offset + 2] = value
        broken[entry + 46] = 0xFF
        with pytest.raises(ApkUnreadable, match="directory is damaged"):
            read(tmp_path, bytes(broken))


def test_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ApkUnreadable, match="No such file"):
        read_apk(tmp_path / "nothing.apk")
    with pytest.raises(ApkUnreadable):
        read_apk(tmp_path)


def test_a_value_kept_in_the_resources_is_not_guessed(tmp_path: Path) -> None:
    for changes in (
        {"version_name": Reference(0x7F0E0001)},
        {"debuggable": Reference(0x7F050001)},
        {"min_sdk": "CodeName"},
        # A theme's attribute, a reference looked up at run time, and a colour.
        {"debuggable": OtherKind(0x02)},
        {"debuggable": OtherKind(0x07)},
        {"debuggable": OtherKind(0x1C)},
        {"version_name": OtherKind(0x04)},
    ):
        with pytest.raises(ApkUnreadable, match="in AndroidManifest.xml is"):
            read(tmp_path, build(App(**changes)))


def test_a_damaged_library(tmp_path: Path) -> None:
    for content in (b"not a library", library()[:70], b""):
        with pytest.raises(ApkUnreadable):
            read(tmp_path, build(extra=(File("lib/arm64-v8a/liba.so", content),)))


def test_a_manifest_damaged_anywhere_never_crashes(tmp_path: Path) -> None:
    good: bytes = binary_manifest(App())
    for position in range(0, len(good), 5):
        content: bytearray = bytearray(good)
        content[position] ^= 0xFF
        apk: bytes = pack([File("AndroidManifest.xml", bytes(content))])
        try:
            read(tmp_path, apk)
        except ApkUnreadable:
            pass


@pytest.mark.skipif(sys.platform != "linux" or shutil.which("gcc") is None, reason="needs gcc on Linux, which makes ELF files")
@pytest.mark.parametrize("page", [4096, 16384])
def test_a_library_from_a_real_linker(tmp_path: Path, page: int) -> None:
    source: Path = tmp_path / "game.c"
    source.write_text("int score(void) { static int now; return ++now; }\n", encoding="utf-8")
    built: Path = tmp_path / "libgame.so"
    options: tuple[str, ...] = ("-shared", "-fPIC", f"-Wl,-z,max-page-size={page}")
    subprocess.run(["gcc", *options, "-o", built, source], check=True, timeout=60)
    file: File = File("lib/x86_64/libgame.so", built.read_bytes(), True, 16384)
    apk: bytes = build(extra=(file,))
    assert ("pages" in failures(tmp_path, apk)) == (page == 4096)
    assert failures(tmp_path, apk, expected(page_size=4096)) == {}
