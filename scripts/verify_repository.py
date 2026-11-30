"""Run the same read-only quality checks locally and in CI, stopping at the first failure."""

import argparse
import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIRECTORIES = ["services", "shared", "scripts", "tests"]


def build_verification_commands(unit_only: bool, coverage: bool) -> list[list[str]]:
    """Keep check ordering explicit so a beginner can run any failed command separately."""
    python = sys.executable
    test_command = [python, "-m", "pytest", "tests", "-q", "-rs"]
    if unit_only:
        test_command.append("--ignore=tests/integration")
    if coverage:
        test_command.extend(["--cov", "--cov-report=term", "--cov-report=xml"])
    return [
        [python, "-m", "ruff", "check", *PYTHON_DIRECTORIES],
        [python, "-m", "ruff", "format", "--check", *PYTHON_DIRECTORIES],
        [python, "-m", "mypy"],
        [python, "scripts/check_repository_structure.py"],
        [python, "-m", "compileall", "-q", *PYTHON_DIRECTORIES],
        test_command,
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--unit-only", action="store_true", help="Exclude the optional emulator/container test directory."
    )
    parser.add_argument(
        "--coverage", action="store_true", help="Report measured coverage; no invented coverage baseline."
    )
    arguments = parser.parse_args()
    for command in build_verification_commands(arguments.unit_only, arguments.coverage):
        print(f"\nRunning: {' '.join(command)}", flush=True)
        result = subprocess.run(command, cwd=REPOSITORY_ROOT, check=False)
        if result.returncode:
            print("Verification stopped. Fix this check, then run verification again.", flush=True)
            return result.returncode
    print("\nRepository checks passed. Review pytest's skip summary, if any.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
