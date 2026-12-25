"""What a person or an agent sees from the command: exit codes, scope, allowances, settings and output."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from uppercut_style_check import Report, StyleCheckError, check_path
from uppercut_style_check.cli import main

BAD_LINE: Final[str] = "export const first: string = names[0]!;\n"
GOOD_LINE: Final[str] = "export const count: number = 3;\n"


def write(root: Path, **files: str) -> None:
    """Write files named with __ for a folder and _dot_ for a dot."""
    for name, text in files.items():
        path: Path = root / name.replace("__", "/").replace("_dot_", ".")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def rules(report: Report) -> list[tuple[int, str]]:
    return [(finding.line, finding.rule) for finding in report.findings]


def git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.com", *arguments],
        check=True,
        capture_output=True,
    )


def test_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(tmp_path)]) == 2
    assert "no source files" in capsys.readouterr().err
    write(tmp_path, src__good_dot_ts=GOOD_LINE)
    assert main(["--root", str(tmp_path)]) == 0
    write(tmp_path, src__bad_dot_ts=BAD_LINE)
    assert main(["--root", str(tmp_path)]) == 1
    assert "src/bad.ts:1: D017: " in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "src/good.ts"]) == 0
    assert main(["--root", str(tmp_path), "src/missing.ts"]) == 2


def test_an_allowance_covers_one_rule_on_one_line(tmp_path: Path) -> None:
    write(
        tmp_path,
        same_dot_ts=BAD_LINE.replace("\n", " // style-allow: D017 the list is never empty here\n") + BAD_LINE,
        above_dot_ts="// style-allow: D017 the list is never empty here\n// More detail.\n" + BAD_LINE + BAD_LINE,
        file_dot_ts="// style-allow-file: D017 generated test data proves presence\n" + BAD_LINE + BAD_LINE,
    )
    assert rules(check_path(tmp_path, ["same.ts"])) == [(2, "D017")]
    assert rules(check_path(tmp_path, ["above.ts"])) == [(4, "D017")]
    assert rules(check_path(tmp_path, ["file.ts"])) == []


def test_an_allowance_needs_a_reason_and_a_use(tmp_path: Path) -> None:
    write(
        tmp_path,
        bare_dot_ts="// style-allow: D017\n" + BAD_LINE,
        stale_dot_ts="// style-allow: D017 the list is never empty\n" + GOOD_LINE,
    )
    assert rules(check_path(tmp_path, ["bare.ts"])) == [(1, "style-allow")]
    assert rules(check_path(tmp_path, ["stale.ts"])) == [(1, "style-allow")]


def test_settings_turn_a_rule_off_only_with_a_reason(tmp_path: Path) -> None:
    settings: str = 'exclude = ["legacy/*"]\n[rules-off]\nD017 = "{}"\n'
    write(tmp_path, bad_dot_ts=BAD_LINE, legacy__old_dot_ts=BAD_LINE)
    assert rules(check_path(tmp_path)) == [(1, "D017"), (1, "D017")]
    (tmp_path / "uppercut-style-check.toml").write_text(settings.format("The framework proves presence first."), encoding="utf-8")
    assert rules(check_path(tmp_path)) == []
    (tmp_path / "uppercut-style-check.toml").write_text(settings.format("why"), encoding="utf-8")
    with pytest.raises(StyleCheckError, match="reason"):
        check_path(tmp_path)
    (tmp_path / "uppercut-style-check.toml").write_text("ignore = []\n", encoding="utf-8")
    with pytest.raises(StyleCheckError, match="unknown setting 'ignore'"):
        check_path(tmp_path)


def test_changed_reports_only_new_lines(tmp_path: Path) -> None:
    write(tmp_path, old_dot_ts=BAD_LINE + GOOD_LINE)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "Start")
    assert rules(check_path(tmp_path, changed_since="HEAD")) == []
    write(tmp_path, old_dot_ts=BAD_LINE + GOOD_LINE + BAD_LINE, new_dot_ts=BAD_LINE)
    changed: Report = check_path(tmp_path, changed_since="HEAD")
    assert [(finding.path, finding.line) for finding in changed.findings] == [("new.ts", 1), ("old.ts", 3)]
    with pytest.raises(StyleCheckError, match="nowhere"):
        check_path(tmp_path, changed_since="nowhere")


def test_changed_passes_over_a_repository_inside_this_one(tmp_path: Path) -> None:
    write(tmp_path, old_dot_ts=GOOD_LINE)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "Start")
    write(tmp_path, inner__other_dot_ts=BAD_LINE, logo_dot_png="not text", new_dot_ts=BAD_LINE)
    git(tmp_path / "inner", "init", "-q")
    git(tmp_path / "inner", "add", ".")
    git(tmp_path / "inner", "commit", "-q", "-m", "Start")
    assert [finding.path for finding in check_path(tmp_path, changed_since="HEAD").findings] == ["new.ts"]


def test_changed_still_knows_the_unchanged_files(tmp_path: Path) -> None:
    write(tmp_path, src__phase_dot_rs="pub enum Phase {\n    Queued,\n    Running,\n}\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "Start")
    label: str = "fn label(phase: Phase) -> u8 {\n    match phase {\n        Phase::Queued => 1,\n        _ => 0,\n    }\n}\n"
    write(tmp_path, src__label_dot_rs=label)
    report: Report = check_path(tmp_path, changed_since="HEAD")
    assert (report.checked, rules(report)) == (1, [(4, "RS006")])


def test_vendored_and_generated_code_is_left_alone(tmp_path: Path) -> None:
    write(
        tmp_path,
        node_modules__pkg__index_dot_ts=BAD_LINE,
        src__schema_dot_generated_dot_ts=BAD_LINE,
        src__api_dot_ts="// Generated by a tool. Do not edit.\n" + BAD_LINE,
        src__own_dot_ts=GOOD_LINE,
        web__bundle_dot_js=f"var a=1;{'a+=1;' * 1200}\n",
    )
    report: Report = check_path(tmp_path)
    assert (report.checked, report.skipped) == (1, 2)


def test_one_file_is_judged_by_the_project_settings(tmp_path: Path) -> None:
    write(tmp_path, pyproject_dot_toml="[tool.mypy]\nstrict = true\n", app_dot_py='"""An app."""\n')
    assert rules(check_path(tmp_path, ["app.py"])) == []
    write(tmp_path, pyproject_dot_toml="[tool.mypy]\n")
    assert rules(check_path(tmp_path)) == [(1, "PY002")]
    assert rules(check_path(tmp_path, ["app.py"])) == []


def test_a_file_the_parser_cannot_read_is_named(tmp_path: Path) -> None:
    write(tmp_path, old_dot_py='print "python 2"\n', broken_dot_ts="const = ;;\n", widget_dot_h="class Widget {\n};\n")
    report: Report = check_path(tmp_path)
    assert sorted(finding.path for finding in report.unread) == ["broken.ts", "old.py"]
    assert ("widget.h", "CPP024") in [(finding.path, finding.rule) for finding in report.findings]


@pytest.mark.parametrize(
    "text",
    ['"""An app."""\n\nname: "\\ud800" = 1\ncount = 2\n', '"""An app."""\rtitle: int = 1\r\u00e9: int = 2\rcount = 2\r'],
    ids=["a lone surrogate in an annotation", "lines that end in a carriage return"],
)
def test_odd_text_that_python_accepts_is_checked(tmp_path: Path, text: str) -> None:
    (tmp_path / "app.py").write_bytes(text.encode("utf-8"))
    report: Report = check_path(tmp_path, ["app.py"])
    assert report.unread == ()
    assert "PY001" in [finding.rule for finding in report.findings]


@pytest.mark.skipif(sys.version_info < (3, 11), reason="Python 3.11 added except*")
def test_a_file_closed_after_an_exception_group_is_closed(tmp_path: Path) -> None:
    body: str = "    file: TextIO = open(path)\n    try:\n        return file.read()\n    except* ValueError:\n        report()\n"
    write(tmp_path, app_dot_py=f"def load(path: Path) -> str:\n{body}    finally:\n        file.close()\n    return ''\n")
    assert "PY025" not in [finding.rule for finding in check_path(tmp_path).findings]


def test_configs_that_extend_each_other_are_reported(tmp_path: Path) -> None:
    write(tmp_path, app_dot_ts=GOOD_LINE)
    write(
        tmp_path, tsconfig_dot_json='{"extends": "./config/base.json"}', config__base_dot_json='{"extends": "../tsconfig.json"}'
    )
    assert ("tsconfig.json", "D003") in [(finding.path, finding.rule) for finding in check_path(tmp_path).reviews]


def test_long_output_is_cut_and_counted(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path, bad_dot_ts=BAD_LINE * 30)
    main(["--root", str(tmp_path)])
    output: str = capsys.readouterr().out
    assert output.count(": D017: ") == 20
    assert "D017: 10 more" in output
    assert "30 findings (D017 30)" in output
    main(["--root", str(tmp_path), "--rule", "D017", "--limit", "0"])
    assert capsys.readouterr().out.count(": D017: ") == 30


def test_json_holds_everything(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path, bad_dot_ts=BAD_LINE * 30)
    main(["--root", str(tmp_path), "--json"])
    record: dict[str, object] = json.loads(capsys.readouterr().out)
    assert record["ok"] is False
    assert record["guides"] == ["typescript"]
    findings: object = record["findings"]
    assert isinstance(findings, list)
    assert len(findings) == 30


def test_rules_lists_how_each_rule_is_checked(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--rules", "rust"]) == 0
    output: str = capsys.readouterr().out
    assert "RS006  Complete consumers must remain exhaustive. Checked by the style checker" in output
    assert output.count("\n") == 37
    assert main(["--rules", "cobol"]) == 2


def test_an_octal_constant_is_read_as_octal(tmp_path: Path) -> None:
    loop: str = (
        "static void slots_reset(void) {\n    for (i32 slot = 0; slot < SLOTS; ++slot) {\n        slot_reset(slot);\n    }\n}\n"
    )
    write(tmp_path, slots_dot_c=f"#define SLOTS 010\n{loop}")
    assert (3, "C006") in rules(check_path(tmp_path))
