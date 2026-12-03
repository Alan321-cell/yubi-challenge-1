"""Command-line entry point for end-to-end bond pricing, elasticity, and benchmarking."""

from __future__ import annotations

import argparse
from collections.abc import Sequence


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="bondengine",
        description="Yubi High-Precision Deterministic Bond Pricing Engine",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI entry point and return exit status."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.version:
        from bondengine import __version__

        print(__version__)
    return 0
