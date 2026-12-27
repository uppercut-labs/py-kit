"""The xcresult-tools command."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

from .bundle import InputError, ToolError, run_tool
from .perf import (
    Baseline,
    BudgetResult,
    Metric,
    check_budgets,
    merge_baselines,
    read_baselines,
    read_budgets,
    read_metrics,
    write_baselines,
)
from .shots import ShotError, export_shots
from .tests import TestReport, read_tests

EPILOG: Final[str] = """\
BUNDLE is an .xcresult folder. It can also be what xcresulttool wrote from one: the JSON of `get test-results tests` or
`get test-results metrics`, or a folder from `export attachments`. Those can be read on any computer.

Exit code 0: all is well. 1: a test failed, nothing ran, a screenshot is missing or doubled, a number is over its budget.
2: wrong use, or a file that cannot be read. 3: xcresulttool is missing or failed.
"""


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    command: str = ""
    bundle: Path = Path()
    json: bool = False
    require: list[str] = field(default_factory=list)
    out: Path = Path()
    name: str | None = None
    test: str | None = None
    budgets: Path = Path()
    inputs: list[str] = field(default_factory=list)
    into: Path = Path()
    commit: str | None = None


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="xcresult-tools",
        description="Read an Xcode result bundle: tests, screenshots and performance numbers.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    tests: argparse.ArgumentParser = commands.add_parser("tests", help="list what failed and count the rest")
    tests.add_argument("bundle", type=Path, metavar="BUNDLE")
    tests.add_argument("--require", action="append", metavar="TARGET/CLASS/TEST", help="fail unless this test ran (repeat it for more)")
    tests.add_argument("--json", action="store_true", help="print every test as JSON")

    shots: argparse.ArgumentParser = commands.add_parser("shots", help="export the screenshots as NAME.png")
    shots.add_argument("bundle", type=Path, metavar="BUNDLE")
    shots.add_argument("--out", type=Path, required=True, metavar="DIR", help="the folder to write to; files with the same name are replaced")
    shots.add_argument("--name", metavar="REGEX", help="only names that match as a whole; a group in it becomes the file's name")
    shots.add_argument("--test", metavar="CLASS/TEST", help="only the screenshots of this test")

    check: argparse.ArgumentParser = commands.add_parser("perf-check", help="hold the measurements against a budget file")
    check.add_argument("bundle", type=Path, metavar="BUNDLE")
    check.add_argument("--budgets", type=Path, required=True, metavar="FILE")

    record: argparse.ArgumentParser = commands.add_parser("perf-record", help="keep the measurements in a baseline file")
    record.add_argument("inputs", nargs="+", metavar="SURFACE=BUNDLE", help="a label such as iphone, and a bundle or the .log of `swift test`")
    record.add_argument("--into", type=Path, required=True, metavar="FILE")
    record.add_argument("--commit", metavar="SHA", help="the commit that was measured (default: HEAD)")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs one command and gives its exit code back."""
    options: Options = build_parser().parse_args(arguments, namespace=Options())
    try:
        if options.command == "tests":
            return _tests(options)
        if options.command == "shots":
            return _shots(options)
        if options.command == "perf-check":
            return _perf_check(options)
        return _perf_record(options)
    except ShotError as error:
        return _stop(error, 1)
    except (InputError, re.error, OSError) as error:
        return _stop(error, 2)
    except ToolError as error:
        return _stop(error, 3)


def _stop(error: Exception, code: int) -> int:
    print(f"xcresult-tools: {error}", file=sys.stderr)
    return code


def _tests(options: Options) -> int:
    report: TestReport = read_tests(options.bundle)
    problems: list[str] = report.problems(tuple(options.require or ()))
    if options.json:
        document: dict[str, object] = {"passed": not problems, "problems": problems, "tests": [{"test": case.path, **asdict(case)} for case in report.cases]}
        print(json.dumps(document, indent=2, ensure_ascii=False))
        return 1 if problems else 0
    for case in report.cases:
        if case.result == "Failed":
            print(f"FAIL {case.path} ({case.seconds:.1f}s)")
            for message in case.messages:
                print("     " + message.replace("\n", "\n     "))
        elif case.needed_retry:
            print(f"RETRIED {case.path}: {case.messages[0].splitlines()[0]}")
    counts: dict[str, int] = {}
    for case in report.cases:
        counts[case.result] = counts.get(case.result, 0) + 1
    print(f"{len(report.cases)} tests" + "".join(f", {count} {result.lower()}" for result, count in sorted(counts.items())))
    for problem in problems:
        print(f"xcresult-tools: {problem}", file=sys.stderr)
    return 1 if problems else 0


def _shots(options: Options) -> int:
    for file in export_shots(options.bundle, options.out, options.name, options.test):
        print(file)
    return 0


def _perf_check(options: Options) -> int:
    results: list[BudgetResult] = check_budgets(read_metrics(options.bundle), read_budgets(options.budgets))
    for result in results:
        print(result.line())
    return 0 if all(result.passed for result in results) else 1


def _perf_record(options: Options) -> int:
    commit: str = options.commit or run_tool(["git", "rev-parse", "--short", "HEAD"]).strip()
    baselines: list[Baseline] = read_baselines(options.into)
    for given in options.inputs:
        surface, separator, path = given.partition("=")
        if not surface or not separator or not path:
            raise InputError(f"expected SURFACE=BUNDLE, not {given}")
        metrics: list[Metric] = [metric for metric in read_metrics(Path(path)) if metric.samples]
        if not metrics:
            print(f"xcresult-tools: {path} holds no measurement, so {options.into} is as it was", file=sys.stderr)
            return 1
        baselines = merge_baselines(baselines, metrics, surface, commit)
        print(f"{surface}: {len(metrics)} metrics from {Path(path).name}")
    write_baselines(options.into, baselines)
    print(f"wrote {len(baselines)} baselines to {options.into}")
    return 0
