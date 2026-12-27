"""Finding test files that a check never runs.

Every test file is replaced, in a scratch copy, with one that does nothing but fail and say its number. A file whose
number shows up in the check's output was run. Those are put back and the check runs again, until it passes. The files
that still hold a certain failure at that point are run by nothing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Final

from uppercut_planted_breaks.breaklist import Check
from uppercut_planted_breaks.process import half_of_memory
from uppercut_planted_breaks.runner import CleanCheckError, Ran, finished, run_check, stoppable_pool, tail
from uppercut_planted_breaks.scratch import Project, leads_outside, project_files, scratch_copy

SCRIPT_SUFFIXES: Final[tuple[str, ...]] = ("js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx")
TEST_PATTERNS: Final[tuple[str, ...]] = (
    *(f"*.{word}.{suffix}" for word in ("test", "spec") for suffix in SCRIPT_SUFFIXES),
    *(f"test-*.{suffix}" for suffix in SCRIPT_SUFFIXES),
    "test_*.py",
    "*_test.py",
    "*.test.sh",
    "test-*.sh",
    "test_*.sh",
)
FAILED_NUMBER: Final[re.Pattern[str]] = re.compile(r"planted-break-(\d+)\b")


class UnrunError(Exception):
    """The question cannot be answered for this project and check."""


@dataclass(frozen=True)
class UnrunReport:
    run: tuple[str, ...]
    unrun: tuple[str, ...]
    # Run, and failed for certain, while the check still passed: its exit code is being thrown away.
    ignored: tuple[str, ...]
    exempt: tuple[tuple[str, str], ...]


def find_unrun_tests(
    project: Project,
    check: Check,
    *,
    patterns: tuple[str, ...] = TEST_PATTERNS,
    exempt: Mapping[str, str] | None = None,
    memory_megabytes: int | None = None,
) -> UnrunReport:
    """Sorts the project's test files into run and unrun. Raises UnrunError when it cannot tell."""
    files: list[str] = [name for name in project_files(project) if _matches(name, patterns)]
    reasons: dict[str, str] = {}
    for pattern, reason in (exempt or {}).items():
        matching: list[str] = [name for name in files if fnmatch(name, pattern)]
        if not matching:
            raise UnrunError(f"the exemption {pattern} matches no test file; remove it")
        reasons.update(dict.fromkeys(matching, reason))
    tests: list[str] = [name for name in files if name not in reasons]
    if not tests:
        raise UnrunError(f"no test files under {project.root}, so there is nothing to look for")
    # Made before anything runs, so a file of an unknown kind is refused at once.
    failures: dict[str, bytes] = {
        name: _failing_file(name, (project.root / name).read_bytes(), number) for number, name in enumerate(tests)
    }
    memory: int = half_of_memory() if memory_megabytes is None else memory_megabytes
    with stoppable_pool(1) as (pool, stop):

        def run_with(planted: frozenset[str]) -> Ran:
            with scratch_copy(project) as folder:
                for name in planted:
                    if leads_outside(folder, name):
                        raise UnrunError(
                            f"{name} is a link to a file outside the scratch copy, so planting a failure there would "
                            f'change the real file. Leave it out with --except "{name}=REASON"'
                        )
                    (folder / name).write_bytes(failures[name])
                return run_check(check, folder, memory, stop)

        clean: Ran = finished(pool.submit(run_with, frozenset()))
        if not clean.finished.passed:
            raise CleanCheckError(f"{' '.join(clean.command)} fails already:\n{tail(clean.finished.output)}")
        waiting: frozenset[str] = frozenset(tests)
        while True:
            ran: Ran = finished(pool.submit(run_with, waiting))
            seen: frozenset[str] = frozenset(
                tests[int(number)] for number in FAILED_NUMBER.findall(ran.finished.output) if int(number) < len(tests)
            )
            if ran.finished.passed:
                return UnrunReport(
                    run=tuple(name for name in tests if name not in waiting),
                    unrun=tuple(name for name in tests if name in waiting - seen),
                    ignored=tuple(name for name in tests if name in waiting & seen),
                    exempt=tuple(reasons.items()),
                )
            if ran.finished.ending != "exited" or not waiting & seen:
                raise UnrunError(
                    f"{' '.join(ran.command)} failed without running a planted test file, so this cannot tell which "
                    f"are run. Give it the test command alone.\n{tail(ran.finished.output)}"
                )
            waiting -= seen


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    # A pattern with no folder in it is about the file's own name, as in .gitignore.
    return any(fnmatch(name if "/" in pattern else PurePosixPath(name).name, pattern) for pattern in patterns)


def _failing_file(name: str, original: bytes, number: int) -> bytes:
    """A valid file of the same kind that fails when run.

    It joins the words it prints at run time, so a type checker or linter that only quotes the source is not taken
    for a run. It is valid code, so the ones that read every file still pass.
    """
    parts: str = json.dumps(["planted", "break", str(number)])
    suffix: str = Path(name).suffix.lstrip(".")
    first_line: bytes = original.split(b"\n", 1)[0]
    # Kept because the file may be started directly.
    start: bytes = first_line + b"\n" if first_line.startswith(b"#!") else b""
    if suffix in SCRIPT_SUFFIXES:
        # Without the export a TypeScript file is not a module, and isolatedModules refuses it.
        module: str = "export {};\n" if suffix in ("ts", "mts", "cts", "tsx") else ""
        return start + f'{module}throw new Error({parts}.join("-"));\n'.encode()
    if suffix == "py":
        return start + f'raise RuntimeError("-".join({parts}))\n'.encode()
    if suffix == "sh":
        return start + f"printf '%s-%s\\n' planted-break {number} >&2\nexit 1\n".encode()
    raise UnrunError(f"{name}: do not know how to write a failing .{suffix} file")
