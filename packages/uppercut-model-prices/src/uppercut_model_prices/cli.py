"""model-prices: fail when a price your code relies on is missing or old.

Exit codes: 0 every price is there and young enough, 1 at least one is not, 2 wrong use.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from .check import check_prices
from .table import load_prices


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="model-prices", description="Fail when a price your code relies on is missing or was read too long ago."
    )
    parser.add_argument("model", nargs="*", help="a model id your code sends; none checks every price in the table")
    parser.add_argument("--max-age-days", type=int, default=30, help="how old a reading may be (default 30)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser: argparse.ArgumentParser = _parser()
    options: argparse.Namespace = parser.parse_args(argv)
    models: list[str] = options.model
    max_age_days: int = options.max_age_days
    if max_age_days < 0:
        parser.error("--max-age-days must be 0 or more")
    problems: tuple[str, ...] = check_prices(models or None, max_age_days=max_age_days)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"{len(models) or len(load_prices().models)} prices checked, all read in the last {max_age_days} days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
