import os
import subprocess
import sys
from pathlib import Path

RUN = """
import os, subprocess, sys, time
from uppercut_beat_grid import prepare_numba_cache
prepare_numba_cache()
prepare_numba_cache()
folder = os.environ["NUMBA_CACHE_DIR"]
print(folder, flush=True)
if sys.argv[1] == "parent":
    subprocess.run([sys.executable, "-c", sys.argv[3], "child", "0", ""], check=True)
elif sys.argv[1] != "idle":
    open(os.path.join(folder, "compiled-" + sys.argv[1]), "w").close()
time.sleep(float(sys.argv[2]))
"""


def start(home, name, wait="0", **extra):
    env = {k: v for k, v in os.environ.items() if k not in ("NUMBA_CACHE_DIR", "UPPERCUT_NUMBA_CACHE_OWNER")}
    env |= {"HOME": str(home), "USERPROFILE": str(home), **extra}
    return subprocess.Popen([sys.executable, "-c", RUN, name, wait, RUN], env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")


def folders(process):
    out = process.communicate()[0].split()
    assert process.returncode == 0
    return out


def store(home):
    return next(Path(home, ".cache", "uppercut-beat-grid").iterdir())


def test_no_two_runs_share_a_folder_and_what_one_compiled_reaches_the_next(tmp_path):
    first = folders(start(tmp_path, "a"))
    pair = [start(tmp_path, n, "1") for n in ("b", "c")]
    assert len({*first, *folders(pair[0]), *folders(pair[1])}) == 3
    kept = sorted(p.name for p in store(tmp_path).iterdir())  # two that end together may both leave theirs
    assert kept and all(n.startswith("done-") for n in kept)
    newest = os.listdir(store(tmp_path) / kept[-1])
    assert "compiled-a" in newest
    assert len(newest) == 2


def test_a_run_that_compiled_nothing_leaves_nothing(tmp_path):
    folders(start(tmp_path, "idle"))
    assert list(store(tmp_path).iterdir()) == []


def test_a_child_process_does_not_share_its_parents_folder(tmp_path):
    parent, child = folders(start(tmp_path, "parent"))
    assert parent != child


def test_a_folder_you_set_is_used_as_it_is(tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    assert folders(start(tmp_path, "a", NUMBA_CACHE_DIR=str(mine))) == [str(mine)]
    assert os.listdir(mine) == ["compiled-a"]
    assert not (tmp_path / ".cache").exists()


def test_a_home_that_cannot_be_written_does_not_stop_the_run(tmp_path):
    blocked = tmp_path / "home"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    (tmp_path / "temp").mkdir()
    spare = {k: str(tmp_path / "temp") for k in ("TMPDIR", "TEMP", "TMP")}
    (used,) = folders(start(blocked, "a", **spare))
    assert used.startswith(str(tmp_path / "temp"))
