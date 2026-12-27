"""Reading Mach-O files, compared with what otool says about the same files."""

from __future__ import annotations

from pathlib import Path

import pytest
from uppercut_mac_app_bundle import BundleError, MachO, read_macho

from .conftest import Built
from .machos import link, links_seen_by_otool, universal


def read(path: Path) -> MachO:
    found: MachO | None = read_macho(path)
    assert found is not None
    return found


def test_a_program(built: Built, shared_build: Path) -> None:
    program: MachO = read(built.program)
    assert (program.kind, program.architectures, program.minimum_macos) == ("executable", ("arm64",), (13, 0, 0))
    assert program.search_paths == (str(shared_build / "opt"), "@executable_path/../Frameworks")
    assert list(program.libraries) == links_seen_by_otool(built.program)
    assert program.install_name is None


def test_a_library_does_not_list_itself(built: Built) -> None:
    library: MachO = read(built.wave)
    assert (library.kind, library.install_name) == ("library", str(built.wave))
    assert [library.install_name, *library.libraries] == links_seen_by_otool(built.wave)


def test_a_universal_file_needs_the_newest_macos_of_its_parts(tmp_path: Path) -> None:
    parts: list[Path] = [
        link(tmp_path / "arm", "int main(void) { return 0; }", macos="12.0"),
        link(tmp_path / "intel", "int main(void) { return 0; }", macos="13.3", architecture="x86_64"),
    ]
    found: MachO = read(universal(tmp_path / "both", parts))
    assert (set(found.architectures), found.minimum_macos) == ({"arm64", "x86_64"}, (13, 3, 0))


def test_the_first_macos_of_apples_chips_does_not_shut_out_older_intel_macs(tmp_path: Path) -> None:
    code: str = "int main(void) { return 0; }"
    arm: Path = link(tmp_path / "arm", code, macos="11.0")
    intel: Path = link(tmp_path / "intel", code, macos="10.15", architecture="x86_64")
    assert read(universal(tmp_path / "both", [arm, intel])).minimum_macos == (10, 15, 0)
    assert read(arm).minimum_macos == (11, 0, 0)


@pytest.mark.parametrize("kept", [6, 20, 40, 300])
def test_an_unfinished_file_is_an_error(built: Built, tmp_path: Path, kept: int) -> None:
    broken: Path = tmp_path / "broken"
    broken.write_bytes(built.program.read_bytes()[:kept])
    with pytest.raises(BundleError, match="damaged or unfinished"):
        read_macho(broken)


@pytest.mark.parametrize("data", [b"", b"#!/bin/sh\n", b"\xca\xfe\xba\xbe\x00\x00\x00\x41" + b"\x00" * 40])
def test_anything_else_is_not_mach_o(tmp_path: Path, data: bytes) -> None:
    other: Path = tmp_path / "other"  # the last one is a Java class, which starts like a universal file
    other.write_bytes(data)
    assert read_macho(other) is None


@pytest.mark.parametrize(("number", "name"), [(0, "arm64"), (2, "arm64e"), (12, "arm64e.x1"), (19, "arm64-type-19")])
def test_newer_kinds_of_arm64_are_not_taken_for_plain_arm64(built: Built, tmp_path: Path, number: int, name: str) -> None:
    changed: bytearray = bytearray(built.program.read_bytes())
    changed[8:12] = (0x80000000 | number).to_bytes(4, "little")
    (tmp_path / "changed").write_bytes(changed)
    assert read(tmp_path / "changed").architectures == (name,)
