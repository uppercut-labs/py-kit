"""tests/mac.sh against stand-ins: what they write has the shapes of Xcode 26's answers."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from .conftest import PNG
from .test_perf import metrics
from .test_shots import UUID, attachments
from .test_tests import case, tree

XCODEBUILD: Final[str] = """\
import pathlib, shutil, sys
if sys.argv[1] == "-version":
    print("Xcode 26.0")
else:
    shutil.copytree(pathlib.Path(__file__).parent.parent / "run.xcresult", sys.argv[sys.argv.index("-resultBundlePath") + 1])
    sys.exit(65)
"""
SWIFT: Final[str] = """\
print("Test Case '-[ShopTests.CartTests testSpeed]' measured [Clock Monotonic Time, s] average: 0.001, values: [0.001, 0.001]")
"""


@pytest.mark.usefixtures("mac")
def test_the_script_for_a_real_mac_passes_here_too(bundle: Path, tmp_path: Path) -> None:
    for name, body in {"xcodebuild": XCODEBUILD, "swift": SWIFT, "sw_vers": "print('26.0')"}.items():
        (tmp_path / "bin" / name).write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        (tmp_path / "bin" / name).chmod(0o755)
    wrong: dict[str, object] = {"nodeType": "Failure Message", "name": "CartTests.swift:3: XCTAssertEqual failed - the total is missing"}
    once: dict[str, object] = {"nodeType": "Failure Message", "name": "CartTests.swift:7: XCTAssertTrue failed - not the first time"}
    first: dict[str, object] = {"nodeType": "Repetition", "name": "First Run", "result": "Failed", "children": [once]}
    cases: list[dict[str, object]] = [case("testPay()", "Failed", wrong), case("testFlaky()", "Passed", first), case("testShot()", "Passed")]
    suite: dict[str, object] = {"nodeType": "Test Suite", "name": "CartTests", "children": [*cases, case("testSpeed()", "Passed")]}
    tests: dict[str, object] = tree({"nodeType": "Unit test bundle", "name": "ShopTests", "children": [suite]}, result="Failed")
    (bundle / "tests.json").write_text(json.dumps(tests), encoding="utf-8")
    numbers: Path = metrics(bundle, [0.001] * 5)
    numbers.write_text(numbers.read_text(encoding="utf-8").replace("SearchUITests/testTyping()", "CartTests/testSpeed()"), encoding="utf-8")
    attachments(bundle / "attachments", f"cart_0_{UUID}.png", data=PNG)
    done: subprocess.CompletedProcess[str] = subprocess.run(
        ["bash", str(Path(__file__).with_name("mac.sh"))], env={**os.environ, "PYTHON": sys.executable}, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "all passed on macOS 26.0, Xcode 26.0" in done.stdout
