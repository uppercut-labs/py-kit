"""A compiled-code cache for librosa that processes running at once cannot corrupt.

librosa's functions are compiled on first use and cached on disk, and two processes writing
one cache can crash either of them with a segmentation fault and no message. Here every
process works in its own copy of the newest finished cache, and one that compiled something
new leaves its copy as the next finished cache, whole.
"""

from __future__ import annotations

import atexit
import hashlib
import os
import shutil
import sys
import tempfile

_OWNER = "UPPERCUT_NUMBA_CACHE_OWNER"  # "process id:folder", so a child can tell its parent's folder from yours

def _files(folder: str) -> int:
    return sum(len(names) for _, _, names in os.walk(folder))


def _finished(home: str) -> list[str]:
    """The finished caches, newest first."""
    found = [os.path.join(home, n) for n in os.listdir(home) if n.startswith("done-")]
    return sorted((p for p in found if os.path.isdir(p)), key=os.path.basename, reverse=True)


def _new_folder() -> tuple[str, str] | None:
    """(the store of this Python environment, a new folder in it), in the temp folder when home cannot be written."""
    store = "numba-" + hashlib.sha256(os.path.realpath(sys.prefix).encode()).hexdigest()[:12]
    for base in (os.path.join(os.path.expanduser("~"), ".cache"), tempfile.gettempdir()):
        home = os.path.join(base, "uppercut-beat-grid", store)
        try:
            os.makedirs(home, exist_ok=True)
            return home, tempfile.mkdtemp(prefix="run-", dir=home)
        except OSError:
            continue
    return None


def prepare_numba_cache() -> None:
    """Give this process its own numba cache. Call it before the first import of librosa.

    A `NUMBA_CACHE_DIR` you set is left alone. One inherited from a parent process that called
    this function is the parent's folder, so it is replaced.
    """
    current = os.environ.get("NUMBA_CACHE_DIR")
    owner, _, given = os.environ.get(_OWNER, "").partition(":")
    if current and (current != given or owner == str(os.getpid())):
        return
    made = _new_folder()
    if made is None:
        return
    home, own = made
    for source in _finished(home):
        try:
            shutil.copytree(source, own, dirs_exist_ok=True)
            break
        except (OSError, shutil.Error):  # a newer one replaced it while it was being copied
            shutil.rmtree(own, ignore_errors=True)
            os.makedirs(own, exist_ok=True)
    had, pid = _files(own), os.getpid()
    os.environ["NUMBA_CACHE_DIR"] = own
    os.environ[_OWNER] = f"{pid}:{own}"

    def leave() -> None:
        if os.getpid() != pid:  # a fork of this process
            return
        try:
            older = _finished(home)
            if _files(own) <= max([had, *(_files(p) for p in older[:1])]):
                raise OSError("nothing new")
            number = int(os.path.basename(older[0]).split("-")[1]) + 1 if older else 1
            os.rename(own, os.path.join(home, f"done-{number:06d}-{pid}"))
            for path in older:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            shutil.rmtree(own, ignore_errors=True)

    atexit.register(leave)
