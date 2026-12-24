import argparse
import subprocess
import sys

parser: argparse.ArgumentParser = argparse.ArgumentParser()
options: argparse.Namespace = parser.parse_args()  # expect: PY021


def main() -> int:
    return 0


subprocess.run(["true"], check=True)  # expect: PY021
sys.exit(main())  # expect: PY021
