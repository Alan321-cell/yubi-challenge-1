"""Command-line entry point for end-to-end bond pricing, elasticity, and reporting."""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, cast

from bondengine import __version__
from bondengine.batch import evaluate_cases
from bondengine.conventions.calendars import CalendarRegistry
from bondengine.demand import OrderBookAnalysisResult, analyze_order_book_demand
from bondengine.errors import BondEngineError, ValidationError
from bondengine.io import load_bonds_file, load_curve_file, load_orderbook_file
from bondengine.report import (
    build_deterministic_payload,
    format_terminal_report,
    payload_sha256,
    write_results_file,
)

DEFAULT_CURVE_PATH = Path("data/sample_curve.json")
DEFAULT_ORDERBOOK_PATH = Path("data/sample_orderbook.json")


def _resolve_optional_input_path(
    explicit_path: Path | None,
    *,
    skip: bool,
    flag_name: str,
    default_path: Path,
    label: str,
) -> Path | None:
    """Resolve an optional CLI input path; raise ValidationError if an explicit path is missing."""
    if skip:
        return None
    if explicit_path is not None:
        if not explicit_path.exists():
            raise ValidationError(f"{flag_name} file does not exist: {explicit_path}")
        return explicit_path
    if default_path.exists():
        print(
            f"NOTE: using default sample {label} {default_path.as_posix()}",
            file=sys.stderr,
        )
        return default_path
    return None


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser supporting custom out-of-sample evaluation inputs."""
    parser = argparse.ArgumentParser(
        prog="bondengine",
        description="Yubi High-Precision Deterministic Bond Pricing Engine",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    parser.add_argument(
        "--bonds",
        type=Path,
        default=Path("data/sample_bonds.json"),
        help="Path to bond evaluation cases JSON or CSV.",
    )
    parser.add_argument(
        "--curve",
        type=Path,
        default=None,
        help="Optional path to discount curve JSON (defaults to data/sample_curve.json if omitted and present).",
    )
    parser.add_argument(
        "--orderbook",
        type=Path,
        default=None,
        help="Optional path to order-book elasticity JSON (defaults to data/sample_orderbook.json if omitted and present).",
    )
    parser.add_argument(
        "--calendars-dir",
        type=Path,
        default=Path("data"),
        help="Directory containing data-driven holidays_*.json calendars.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/results.json"),
        help="Output path (.json or .csv).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of worker processes for batch sharding.",
    )
    parser.add_argument(
        "--engine",
        choices=("both", "decimal", "numpy"),
        default="both",
        help="Execution path: 'decimal', 'numpy', or 'both' (parity-verified).",
    )
    parser.add_argument(
        "--no-curve",
        action="store_true",
        help="Skip discount-curve Z-spread valuation.",
    )
    parser.add_argument(
        "--no-orderbook",
        action="store_true",
        help="Skip order-book demand elasticity analysis.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress terminal report table.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the end-to-end deterministic bond pricing pipeline."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.version:
        print(__version__)
        return 0

    try:
        t0 = time.perf_counter()
        calendars = CalendarRegistry.from_directory(args.calendars_dir)
        cases = load_bonds_file(args.bonds)

        curve_path = _resolve_optional_input_path(
            args.curve,
            skip=args.no_curve,
            flag_name="--curve",
            default_path=DEFAULT_CURVE_PATH,
            label="curve",
        )
        curve = load_curve_file(curve_path) if curve_path is not None else None

        orderbook_path = _resolve_optional_input_path(
            args.orderbook,
            skip=args.no_orderbook,
            flag_name="--orderbook",
            default_path=DEFAULT_ORDERBOOK_PATH,
            label="orderbook",
        )
        book = load_orderbook_file(orderbook_path) if orderbook_path is not None else None

        engine_mode = cast(Literal["both", "decimal", "numpy"], args.engine)
        records = evaluate_cases(
            cases,
            calendars=calendars,
            curve=curve,
            workers=args.workers,
            mode=engine_mode,
        )

        demand_res: OrderBookAnalysisResult | None = None
        if book is not None:
            ref_case = next((c for c in cases if c.bond.bond_id == book.bond_id), None)
            ref_bond = ref_case.bond if ref_case is not None else None
            ref_cal = (
                calendars.get(ref_bond.calendar_name)
                if ref_bond is not None
                else calendars.get("WEEKEND_ONLY")
            )
            demand_res = analyze_order_book_demand(book, ref_bond, calendar=ref_cal)

        payload = build_deterministic_payload(
            records,
            demand_res,
            curve_id=curve.curve_id if curve is not None else None,
        )
        write_results_file(payload, args.output)
        out_hash = payload_sha256(payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not args.quiet:
            print(
                format_terminal_report(
                    records,
                    demand_res,
                    output_hash=out_hash,
                    elapsed_ms=elapsed_ms,
                    workers=args.workers,
                    curve_id=curve.curve_id if curve is not None else None,
                )
            )
        return 0
    except BondEngineError as exc:
        print(f"ERROR [{type(exc).__name__}]: {exc}", file=sys.stderr)
        return 2
