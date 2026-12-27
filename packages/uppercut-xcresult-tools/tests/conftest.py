"""A stand-in for `xcrun`, for the calls to xcresulttool and sips that need a Mac."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import Final

import pytest

DATA: Final[Path] = Path(__file__).parent / "data"
PNG: Final[bytes] = b"\x89PNG\r\n\x1a\n" + b"pixels" + b"\x00\x00\x00\x00IEND\xaeB`\x82"

# Answers like xcresulttool: the JSON files are kept in the bundle, the attachments in its folder `attachments`.
XCRUN: Final[str] = """\
import pathlib, shutil, sys
words = sys.argv[1:]
bundle = pathlib.Path(words[words.index("--path") + 1])
if words[:3] == ["xcresulttool", "get", "test-results"]:
    file = bundle / (words[3] + ".json")
    if not file.exists():
        sys.exit("Error: The operation couldn't be completed. File not found at path.")
    print(file.read_text(encoding="utf-8"))
elif words[:3] == ["xcresulttool", "export", "attachments"]:
    shutil.copytree(bundle / "attachments", words[words.index("--output-path") + 1])
else:
    sys.exit("error: Unknown subcommand")
"""
SIPS: Final[str] = f"""\
import pathlib, sys
pathlib.Path(sys.argv[sys.argv.index("--out") + 1]).write_bytes(bytes.fromhex("{PNG.hex()}"))
"""


@pytest.fixture
def mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Puts the stand-ins first on PATH."""
    if sys.platform == "win32":
        pytest.skip("the stand-ins need a system that runs scripts by their first line")
    folder: Path = tmp_path / "bin"
    folder.mkdir()
    for name, body in {"xcrun": XCRUN, "sips": SIPS}.items():
        program: Path = folder / name
        program.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(folder), prepend=":")


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    """An empty result bundle for the stand-in."""
    folder: Path = tmp_path / "run.xcresult"
    folder.mkdir()
    (folder / "Info.plist").write_text("<plist/>", encoding="utf-8")
    return folder
