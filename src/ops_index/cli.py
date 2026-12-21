"""Command-line entry point: `ops-index <command>`.

Only `discover` exists at M0. The other commands named in PLAN §4 arrive in later milestones.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ops_index import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ops-index",
        description="European Parks Operations Index tooling.",
    )
    parser.add_argument("--version", action="version", version=f"ops-index {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    discover = sub.add_parser(
        "discover",
        help="Match candidate parks against both sources; write the coverage matrix.",
        description=(
            "Calls each source's park-list endpoint once, matches the candidate parks by name, "
            "then makes one request per matched park per endpoint (1s apart) to count rides and "
            "check schedules. Writes docs/coverage.md. Needs live network access."
        ),
    )
    discover.add_argument(
        "--output",
        type=Path,
        default=Path("docs/coverage.md"),
        help="Where to write the coverage matrix (default: docs/coverage.md).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "discover":
        from ops_index.discover import run_discover

        return run_discover(args.output)
    parser.error(f"unknown command {args.command!r}")
    return 2  # pragma: no cover  (parser.error exits)


if __name__ == "__main__":
    sys.exit(main())
