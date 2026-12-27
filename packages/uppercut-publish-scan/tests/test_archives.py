"""Packed files, and text that hides in the parts of a file a text search skips."""

from __future__ import annotations

import gzip
import io
import shutil
import sys
import tarfile
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

from .conftest import WORD, Outcome, Project, Scan


def zipped(files: dict[str, bytes], comment: bytes = b"") -> bytes:
    buffer: io.BytesIO = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.comment = comment
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def tarred(files: dict[str, bytes], owner: str = "", mode: str = "w:gz") -> bytes:
    buffer: io.BytesIO = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:  # type: ignore[call-overload]  # the mode comes from the caller
        for name, data in files.items():
            entry: tarfile.TarInfo = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.uname = owner
            archive.addfile(entry, io.BytesIO(data))
    return buffer.getvalue()


HIDDEN: Final[bytes] = f"a\n{WORD}\n".encode()


@pytest.mark.parametrize("name", ["pack-1.0.0.tgz", "pack-1.0.0-py3-none-any.whl", "pack-1.0.0.tar.gz", "Pack.1.0.0.nupkg", "pack.zip"])
def test_every_package_format_is_opened(scan: Scan, words: Path, tmp_path: Path, name: str) -> None:
    build: Callable[[dict[str, bytes]], bytes] = tarred if name.endswith("gz") else zipped
    path: Path = tmp_path / name
    path.write_bytes(build({"package/a.txt": b"fine\n", "package/b.bin": b"\0\1"}))
    outcome: Outcome = scan("--archive", path, "--words", words)
    assert (outcome.code, outcome.out) == (0, "publish-scan: clean (looked at 1 file, 2 files inside archives)\n")
    path.write_bytes(build({"package/a.txt": HIDDEN, "package/b.bin": b"\0\1" + WORD.encode()}))
    outcome = scan("--archive", path, "--words", words)
    assert f"{name}!package/a.txt:2: private-word" in outcome.out
    assert f"{name}!package/b.bin: private-word" in outcome.out


def test_the_name_of_a_packed_file_is_looked_at_and_hidden(scan: Scan, words: Path, tmp_path: Path) -> None:
    path: Path = tmp_path / "pack.zip"
    path.write_bytes(zipped({f"docs/{WORD}.md": b"fine"}))
    outcome: Outcome = scan("--archive", path, "--words", words)
    assert "pack.zip!docs/***.md: private-word: line 2 of the word list (in the name)" in outcome.out


def test_an_archive_inside_an_archive_inside_a_tree(project: Project, scan: Scan, words: Path) -> None:
    project.commit("fixtures/outer.bin", tarred({"inner.zip": zipped({"deep.txt": HIDDEN})}))
    for target in ("--tree", "--history"):
        assert "fixtures/outer.bin!inner.zip!deep.txt:2" in scan(target, "--words", words).out


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(zipped({"a": b"x"}, comment=WORD.encode()), id="zip comment"),
        pytest.param(b"\x7fELF\0\0" + WORD.encode() + b"\0" + zipped({"a": b"x"}), id="program before a zip"),
        pytest.param(b"\x7fELF\0\0" + zipped({"a": HIDDEN}), id="zip after a program"),
        pytest.param(tarred({"a": b"x"}, owner=WORD), id="tar owner"),
        pytest.param(tarred({"a": HIDDEN}, mode="w"), id="plain tar"),
        pytest.param(tarred({"a": HIDDEN}, mode="w:xz"), id="xz tar"),
        pytest.param(tarred({"a": HIDDEN}, mode="w:bz2"), id="bz2 tar"),
        pytest.param(gzip.compress(HIDDEN), id="gzip of one file"),
        pytest.param(b"\0\1" + WORD.encode("utf-16-le") + b"\1", id="UTF-16 in a program"),
        pytest.param(b"\0\1" + WORD.encode("utf-16-be") + b"\1", id="UTF-16 big-endian in a program"),
        pytest.param(b"\xff\xfe" + WORD.encode("utf-16-le"), id="UTF-16 text"),
        pytest.param(b"caf\xe9 " + WORD.encode(), id="Latin-1 text"),
        pytest.param(b"\xff\xfe\x00\xd8" + WORD.encode(), id="starts like UTF-16 and is not"),
    ],
)
def test_hidden_places(project: Project, scan: Scan, words: Path, data: bytes) -> None:
    project.write("file.dat", data)
    assert scan("--tree", "--words", words).code == 1


def png(*chunks: tuple[bytes, bytes]) -> bytes:
    parts: list[bytes] = [b"\x89PNG\r\n\x1a\n"]
    for kind, body in ((b"IHDR", b"\0" * 13), *chunks, (b"IEND", b"")):
        parts.append(len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big"))
    return b"".join(parts)


@pytest.mark.parametrize(
    "chunk",
    [
        (b"tEXt", b"Comment\0" + WORD.encode()),
        (b"zTXt", b"Comment\0\0" + zlib.compress(WORD.encode())),
        (b"iTXt", b"Comment\0\1\0en\0\0" + zlib.compress(WORD.encode())),
    ],
)
def test_text_in_a_png(project: Project, scan: Scan, words: Path, chunk: tuple[bytes, bytes]) -> None:
    project.write("a.png", png(chunk))
    assert scan("--tree", "--words", words).code == 1


def test_words_that_are_not_ascii(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("gr\u00fcnfeder\n", encoding="utf-8")
    project.write("a.txt", "Gr\u00dcnfeder\n")
    project.write("b.txt", "Gr\u00fcnfeder\n".encode("latin-1"))
    project.write("c.bin", b"\0\1" + "Gr\u00fcnfeder".encode() + b"\0")
    outcome: Outcome = scan("--tree", "--words", words)
    assert [name in outcome.out for name in ("a.txt", "b.txt", "c.bin")] == [True, True, True]


def test_noise_is_not_taken_for_a_short_word_or_an_email(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("oriv\n", encoding="utf-8")
    project.write("noise.bin", b"\0\xf3ORiv\x01\0a@b.cc\0")
    assert scan("--tree", "--words", words, "--preset", "emails").code == 0
    project.write("noise.bin", b"\0\xf3built for oriv by marrow@tidewick.io\0")
    assert "2 found" in scan("--tree", "--words", words, "--preset", "emails").out


def test_a_text_with_a_late_zero_byte_is_read_line_by_line(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("oriv\n", encoding="utf-8")
    project.write("a.txt", b"fine\n" * 1000 + b"oriv\n\0\n")
    assert "a.txt:1001: private-word" in scan("--tree", "--words", words).out


# What cannot be opened


def locked_zip() -> bytes:
    data: bytearray = bytearray(zipped({"a.txt": b"fine"}))
    data[6] |= 1  # the "encrypted" bit, in the member's header and in the directory
    data[data.index(b"PK\x01\x02") + 8] |= 1
    return bytes(data)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(tarred({"a.txt": b"fine\n" * 5000})[:-20], id="cut short"),
        pytest.param(zipped({"a.txt": b"fine"})[:-10], id="zip cut short"),
        pytest.param(locked_zip(), id="password"),
        pytest.param(b"7z\xbc\xaf\x27\x1c\0\4", id="7z"),
        pytest.param(b"\x28\xb5\x2f\xfd\0\0", id="zstd"),
        pytest.param(b"\x04\x22\x4d\x18\0\0", id="lz4"),
    ],
)
def test_what_cannot_be_opened_is_reported(project: Project, scan: Scan, words: Path, tmp_path: Path, data: bytes) -> None:
    project.write("file.dat", data)
    outcome: Outcome = scan("--tree", "--words", words)
    assert outcome.code == 1
    assert "file.dat: unread" in outcome.out
    allow: Path = tmp_path / "allow"
    allow.write_text("unread file.dat  # a broken archive on purpose\n", encoding="utf-8")
    assert scan("--tree", "--words", words, "--allow", allow).code == 0


def test_a_brotli_copy_beside_a_built_file_is_reported(project: Project, scan: Scan, words: Path) -> None:
    project.write("dist/app.js", "fine\n")
    project.write("dist/app.js.br", b"\x8b\x02\x80fine\n\x03")
    outcome: Outcome = scan("--folder", "dist", "--words", words)
    assert outcome.code == 1
    assert "app.js.br: unread: a Brotli file" in outcome.out
    assert scan("--folder", "dist", "--words", words, "--skip", "*.br").code == 0


@pytest.mark.parametrize("data", [b"plain text", zipped({})])
def test_an_archive_with_nothing_in_it_fails(scan: Scan, words: Path, tmp_path: Path, data: bytes) -> None:
    path: Path = tmp_path / "pack.zip"
    path.write_bytes(data)
    assert scan("--archive", path, "--words", words).code == 2


# gitleaks

needs_gitleaks: pytest.MarkDecorator = pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks is not installed")
TOKEN: Final[str] = "".join(("gh", "p_", "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3gH5"))  # with + the whole token would be in the compiled file


@needs_gitleaks
def test_gitleaks_runs_over_the_same_files(project: Project, scan: Scan, words: Path) -> None:
    project.commit(".gitignore", "local/\n")
    project.write("local/.env", f"TOKEN={TOKEN}\n")
    assert scan("--tree", "--history", "--words", words, "--gitleaks").code == 0
    project.write("a.txt", f"\ntoken = {TOKEN}\n")
    project.git("add", "a.txt")
    project.git("commit", "-q", "-m", "Add a token by mistake")
    commit: str = project.git("rev-parse", "HEAD")
    project.write("a.txt", "clean\n")
    project.git("commit", "-q", "-a", "-m", "Take it out")
    assert scan("--tree", "--words", words, "--gitleaks").code == 0
    outcome: Outcome = scan("--history", "--words", words, "--gitleaks")
    assert f"a.txt:2 (commit {commit[:10]}): gitleaks: github-pat" in outcome.out
    assert TOKEN not in outcome.out
    assert scan("--range", "HEAD~1..HEAD", "--words", words, "--gitleaks").code == 0


@needs_gitleaks
def test_gitleaks_looks_inside_a_packed_file(scan: Scan, words: Path, tmp_path: Path) -> None:
    leak: bytes = f"\ntoken = {TOKEN}\n".encode()
    for name, build in (("pack.tgz", tarred), ("pack.whl", zipped), ("pack.zip", zipped)):
        path: Path = tmp_path / name
        path.write_bytes(build({"package/a.txt": b"fine\n"}))
        assert scan("--archive", path, "--words", words, "--gitleaks").code == 0
        path.write_bytes(build({"package/a.txt": b"fine\n", "../out/dist/index.js": leak, "package/nul": leak}))
        outcome: Outcome = scan("--archive", path, "--words", words, "--gitleaks")
        assert f"{name}!../out/dist/index.js:2: gitleaks: github-pat" in outcome.out
        assert f"{name}!package/nul:2: gitleaks: github-pat" in outcome.out
        assert TOKEN not in outcome.out
    script: Path = tmp_path / "tool"
    script.write_bytes(leak)
    assert "tool:2: gitleaks: github-pat" in scan("--file", script, "--words", words, "--gitleaks").out


def test_a_missing_gitleaks_is_not_a_pass(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n")
    outcome: Outcome = scan("--tree", "--words", words, "--gitleaks", "/nowhere/gitleaks")
    assert outcome.code == 2
    assert "gitleaks" in outcome.err


@pytest.mark.parametrize("target", ["--staged", "--message"])
def test_gitleaks_alone_does_not_pass_what_it_never_reads(project: Project, scan: Scan, words: Path, tmp_path: Path, target: str) -> None:
    is_windows: bool = sys.platform == "win32"
    program: Path = tmp_path / ("gitleaks.cmd" if is_windows else "gitleaks")
    program.write_text("@exit /b 0\n" if is_windows else "#!/bin/sh\nexit 0\n", encoding="utf-8")
    program.chmod(0o755)
    project.commit("a.txt", "one\n")
    project.write("b.txt", f"token = {TOKEN}\n")
    project.git("add", "b.txt")
    message: Path = tmp_path / "message.txt"
    message.write_text("Add b\n", encoding="utf-8")
    arguments: tuple[str | Path, ...] = ("--message", message) if target == "--message" else (target,)
    alone: Outcome = scan(*arguments, "--gitleaks", program)
    assert alone.code == 2
    assert target in alone.err
    beside: Outcome = scan(*arguments, "--gitleaks", program, "--words", words)
    assert beside.code == 0
    assert f"note: gitleaks did not look at {target}" in beside.out
