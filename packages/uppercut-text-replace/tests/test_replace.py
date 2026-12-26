import io
import os
import subprocess
import sys

import pytest

from uppercut_text_replace import Edit, ReplaceError, apply_edits, parse_script, replace_in
from uppercut_text_replace.cli import main


def block(old, new, times=""):
    return f"<<<<<<< OLD{times}\n{old}\n======= NEW\n{new}{chr(10) if new else ''}>>>>>>> END\n"


def run(monkeypatch, script, *args):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(script.encode())))
    return main([str(a) for a in args])


@pytest.mark.parametrize(
    ("data", "old", "new", "expected"),
    [
        (b"a\nb\nc\n", "b", "B", b"a\nB\nc\n"),
        (b"a\r\nb\r\nc\r\n", "a\nb", "x\ny\nz", b"x\r\ny\r\nz\r\nc\r\n"),
        (b"a\r\nb\r\n", "b", "b\nc", b"a\r\nb\r\nc\r\n"),
        (b"a\r\nb\r\nc\nd\n", "c\nd", "c\nD\ne", b"a\r\nb\r\nc\nD\ne\n"),
        (b"a\r\nb\r\n", "a\r\nb", "x", b"x\r\n"),
        (b"\xef\xbb\xbfa\n", "a", "b", b"\xef\xbb\xbfb\n"),
        (b"\xff\xfe raw z", "z", "\u00e9", b"\xff\xfe raw \xc3\xa9"),
        (b"no newline", "newline", "end", b"no end"),
        (b"a.c abc", "a.c", r"\1 \g<0>", rb"\1 \g<0> abc"),
        (b"a\r\nb", "\nb", "\nc", b"a\r\nc"),
        (b"a\nb\nc\n", "b", "", b"a\n\nc\n"),
    ],
)
def test_bytes_around_the_edit_are_kept(data, old, new, expected):
    assert replace_in(data, Edit("f", old, new)) == expected


@pytest.mark.parametrize(
    ("data", "old", "expected"),
    [
        (b"a\nb\nc\n", "b", b"a\nc\n"),
        (b"a\r\nb\r\nc\r\n", "a\nb", b"c\r\n"),
        (b"a\nb", "b", b"a\n"),
        (b"keep drop\nnext\n", " drop", b"keep\nnext\n"),
        (b"drop keep\nnext\n", "drop ", b"keep\nnext\n"),
    ],
)
def test_dropping_removes_whole_lines_but_not_part_of_one(data, old, expected):
    assert replace_in(data, Edit("f", old, "", drop_lines=True)) == expected


def test_a_wrong_count_is_an_error():
    with pytest.raises(ReplaceError, match="occurs 2 times, expected once"):
        replace_in(b"a a", Edit("f", "a", "b"))
    with pytest.raises(ReplaceError, match="occurs 2 times, expected 3 times"):
        replace_in(b"a a", Edit("f", "a", "b", 3))
    assert replace_in(b"a a", Edit("f", "a", "b", 2)) == b"b b"
    with pytest.raises(ReplaceError, match="old text is empty"):
        replace_in(b"a", Edit("f", "", "b"))


def test_a_miss_names_the_closest_line():
    with pytest.raises(ReplaceError, match=r"closest line is 2: total = price \* count"):
        replace_in(b"x\n  total = price * count\n", Edit("f", "total = price + count", "y"))
    with pytest.raises(ReplaceError, match="first line is line 1"):
        replace_in(b"def f():\n    return 1\n", Edit("f", "def f():\n  return 1", "y"))


def test_nothing_is_written_when_any_edit_misses(tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.write_bytes(b"a\n")
    two.write_bytes(b"b\n")
    with pytest.raises(ReplaceError, match="edit 2"):
        apply_edits([Edit(str(one), "a", "A"), Edit(str(two), "missing", "B")])
    assert (one.read_bytes(), two.read_bytes()) == (b"a\n", b"b\n")
    with pytest.raises(ReplaceError, match="edit 2: .*absent"):
        apply_edits([Edit(str(one), "a", "A"), Edit(str(tmp_path / "absent"), "x", "y")])
    assert one.read_bytes() == b"a\n"


def test_edits_run_in_order_and_report_only_changed_files(tmp_path):
    file = tmp_path / "f"
    file.write_bytes(b"a")
    assert apply_edits([Edit(str(file), "a", "b"), Edit(str(file), "b", "c")]) == [file.resolve()]
    assert file.read_bytes() == b"c"
    assert apply_edits([Edit(str(file), "c", "c")]) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes and links")
def test_mode_and_symlink_are_kept(tmp_path):
    file, link = tmp_path / "f", tmp_path / "link"
    file.write_bytes(b"a")
    file.chmod(0o755)
    link.symlink_to(file)
    apply_edits([Edit(str(link), "a", "b")])
    assert link.is_symlink() and file.read_bytes() == b"b" and file.stat().st_mode & 0o777 == 0o755


def test_script_with_several_files_and_counts():
    script = block("a", "b") + "\n*** FILE two.md\n" + block("c\n\nd", "", " x2")
    assert parse_script(script, "one.md") == [Edit("one.md", "a", "b"), Edit("two.md", "c\n\nd", "", 2, drop_lines=True)]
    assert parse_script(script.replace("\n", "\r\n"), "one.md") == parse_script(script, "one.md")


def test_text_that_looks_like_a_conflict_or_heading_is_content():
    old = "<<<<<<< HEAD\nTitle\n=======\n>>>>>>> main"
    assert parse_script(block(old, "Title"), "f") == [Edit("f", old, "Title")]


@pytest.mark.parametrize(
    ("script", "message"),
    [
        (block("a", "b"), "no file is named"),
        ("*** FILE f\n<<<<<<< OLD\na\n", "no '======= NEW'"),
        ("*** FILE f\n<<<<<<< OLD\na\n======= NEW\nb\n", "no '>>>>>>> END'"),
        ("hello\n", "expected '<<<<<<< OLD'"),
        ("*** FILE f\n<<<<<<< OLD\na\n======= NEW\nA\n" + block("b", "B"), "line 6: found '<<<<<<< OLD'"),
        ("*** FILE f\n<<<<<<< OLD\na\n>>>>>>> END\n", "found '>>>>>>> END'"),
    ],
)
def test_a_malformed_script_is_an_error(script, message):
    with pytest.raises(ReplaceError, match=message):
        parse_script(script)


def test_a_blank_line_is_not_a_deletion():
    script = "<<<<<<< OLD\nb\n======= NEW\n\n>>>>>>> END\n"
    assert replace_in(b"a\nb\nc\n", parse_script(script, "f")[0]) == b"a\n\nc\n"
    assert replace_in(b"a\nb\nc\n", parse_script(script.replace("NEW\n\n", "NEW\n"), "f")[0]) == b"a\nc\n"


def test_two_names_for_one_file_are_one_file(tmp_path):
    file, link = tmp_path / "f", tmp_path / "link"
    file.write_bytes(b"one\ntwo\n")
    os.link(file, link)
    apply_edits([Edit(str(file), "one", "ONE"), Edit(str(link), "two", "TWO")])
    assert file.read_bytes() == b"ONE\nTWO\n"


def test_runs_at_the_same_time_all_count(tmp_path):
    file = tmp_path / "f"
    words = [f"word{n}." for n in range(8)]
    file.write_text(" ".join(words))
    code = "import sys; from uppercut_text_replace.cli import main; sys.exit(main())"
    runs = [
        subprocess.Popen([sys.executable, "-c", code, str(file), "--old", word, "--new", word.upper()]) for word in words
    ]
    assert [run.wait() for run in runs] == [0] * 8
    assert file.read_text() == " ".join(words).upper()


def test_command_line(tmp_path, monkeypatch, capsys):
    file = tmp_path / "f.txt"
    file.write_bytes("caf\u00e9 one\r\ntwo\r\n".encode())
    assert run(monkeypatch, block("caf\u00e9 one", "tea"), "--dry-run", file) == 0
    assert "+tea" in capsys.readouterr().out
    assert file.read_bytes().startswith("caf\u00e9".encode())
    assert run(monkeypatch, block("caf\u00e9 one", "tea"), file) == 0
    assert file.read_bytes() == b"tea\r\ntwo\r\n"
    assert run(monkeypatch, block("absent", "x"), file) == 1
    assert "Nothing was written" in capsys.readouterr().err
    assert run(monkeypatch, "", file) == 1
    assert run(monkeypatch, "", file, "--old", "two", "--new", "2") == 0
    assert file.read_bytes() == b"tea\r\n2\r\n"
    with pytest.raises(SystemExit) as error:
        run(monkeypatch, "", file, "--old", "two")
    assert error.value.code == 2


def test_runs_as_an_installed_command(tmp_path):
    file = tmp_path / "f"
    file.write_bytes(b"a\n")
    code = "import sys; from uppercut_text_replace.cli import main; sys.exit(main())"
    done = subprocess.run([sys.executable, "-c", code, str(file)], input=block("a", "b").encode(), capture_output=True)
    assert (done.returncode, file.read_bytes()) == (0, b"b\n"), done.stderr
