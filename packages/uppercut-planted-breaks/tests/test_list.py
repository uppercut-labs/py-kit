"""What a list may say, and what is refused before anything runs."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from uppercut_planted_breaks import BreakList, ListError, read_break_list
from uppercut_planted_breaks.breaklist import SYSTEMS, Replace

EDIT: Final[str] = '[[break.edit]]\nfile = "a.txt"\nold = "x"\nnew = "y"\n'
WHOLE: Final[str] = f'check = ["true"]\n[[break]]\nname = "n"\nexpect = "e"\n{EDIT}'


def read(folder: Path, text: str) -> BreakList:
    path: Path = folder / "planted-breaks.toml"
    path.write_text(text, encoding="utf-8")
    return read_break_list(path)


def test_defaults_come_from_the_top_and_a_break_can_replace_them(tmp_path: Path) -> None:
    second: str = f'[[break]]\nname = "m"\nexpect = "e"\ncheck = ["false"]\ntimeout = 5\n{EDIT}'
    listed: BreakList = read(tmp_path, f'timeout = 60\nenv = {{ A = "1" }}\n{WHOLE}{second}')
    assert listed.root == tmp_path.resolve()
    assert [planted.check.command for planted in listed.breaks] == [("true",), ("false",)]
    assert [planted.check.timeout_seconds for planted in listed.breaks] == [60.0, 5.0]
    assert listed.breaks[1].check.env == (("A", "1"),)
    assert listed.breaks[0].systems == SYSTEMS
    assert listed.breaks[0].edits == (Replace("a.txt", "x", "y", every=False),)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("", "nothing to prove"),
        ("check = [", "planted-breaks.toml"),
        (WHOLE + WHOLE.removeprefix('check = ["true"]\n'), "two breaks are called n"),
        (WHOLE.replace('check = ["true"]\n', ""), "no check"),
        (WHOLE.replace('["true"]', '"true"'), "check must be a list of texts"),
        (WHOLE.replace('expect = "e"\n', ""), "expect must be a text"),
        (WHOLE.replace('"e"', '"("'), "not a regular expression"),
        (WHOLE.replace('"e"', '"e*"'), "matches empty text"),
        (WHOLE.replace(EDIT, ""), "nothing would be broken"),
        (WHOLE.replace('new = "y"', 'new = "x"'), "old and new are the same"),
        (WHOLE.replace('new = "y"', ""), "needs old and new"),
        (WHOLE.replace('new = "y"', 'nwe = "y"'), "unknown key nwe"),
        (WHOLE.replace("a.txt", "../a.txt"), "inside the project"),
        (WHOLE.replace("a.txt", "/etc/hosts"), "inside the project"),
        (WHOLE.replace("a.txt", "C:/a.txt"), "inside the project"),
        ('link = ["deps"]\n' + WHOLE.replace("a.txt", "deps/a.txt"), "is in a linked folder"),
        ("timeout = 0\n" + WHOLE, "timeout must be"),
        ('setup = ["make"]\n' + WHOLE, "setup must be a list of commands"),
        ("env = { A = 1 }\n" + WHOLE, "env must be"),
        ('root = "nowhere"\n' + WHOLE, "is not a folder"),
        (WHOLE.replace('expect = "e"\n', 'expect = "e"\non = ["mac"]\n'), "not mac"),
    ],
)
def test_a_wrong_list_is_refused_with_the_reason(tmp_path: Path, text: str, said: str) -> None:
    with pytest.raises(ListError) as caught:
        read(tmp_path, text)
    assert said in str(caught.value)


def test_a_missing_list_is_said_so(tmp_path: Path) -> None:
    with pytest.raises(ListError, match="no such file"):
        read_break_list(tmp_path / "none.toml")
