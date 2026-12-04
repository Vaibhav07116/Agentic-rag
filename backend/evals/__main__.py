"""Command line entry point: `python -m evals [--offline] [--limit N] [--case ID]`."""

from __future__ import annotations

import argparse
import sys

from evals.runner import HarnessError, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals",
        description="Score retrieval, grounding and citation discipline on the demo corpus.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="use the fake model and an in-memory store (checks the harness, not quality)",
    )
    parser.add_argument("--limit", type=int, help="run only the first N cases")
    parser.add_argument(
        "--case",
        action="append",
        metavar="ID",
        help="run only this case id (repeatable)",
    )
    args = parser.parse_args(argv)

    try:
        return run(offline=args.offline, limit=args.limit, only=args.case)
    except HarnessError as exc:
        print(f"eval could not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
