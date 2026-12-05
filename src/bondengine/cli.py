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
DEFAULT_CALENDARS_DIR = Path("data")
LARGE_BOTH_WARN_THRESHOLD = 1000


def _resolve_optional_path(
    explicit_path: Path | None,
    *,
    skip: bool,
    flag_name: str,
    default_path: Path,
    label: str,
    is_dir: bool = False,
) -> Path | None:
    """Resolve an optional CLI file/dir path; error if an explicit path is missing."""
    if skip:
        return None
    if explicit_path is not None:
        if not explicit_path.exists() or (is_dir and not explicit_path.is_dir()):
            kind = "directory" if is_dir else "file"
            raise ValidationError(f"{flag_name} {kind} does not exist: {explicit_path}")
        return explicit_path
    if default_path.exists() and (not is_dir or default_path.is_dir()):
        suffix = "/" if is_dir else ""
        print(
            f"NOTE: using default {label} {default_path.as_posix()}{suffix}",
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
        help="Optional path to discount curve JSON (defaults to data/sample_curve.json if omitted and present; errors if explicit path is missing).",
    )
    parser.add_argument(
        "--orderbook",
        type=Path,
        default=None,
        help="Optional path to order-book elasticity JSON (defaults to data/sample_orderbook.json if omitted and present; errors if explicit path is missing).",
    )
    parser.add_argument(
        "--calendars-dir",
        type=Path,
        default=None,
        help="Directory containing data-driven holidays_*.json calendars (defaults to data/ if omitted and present; errors if explicit path is missing).",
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
        calendars_dir = _resolve_optional_path(
            args.calendars_dir,
            skip=False,
            flag_name="--calendars-dir",
            default_path=DEFAULT_CALENDARS_DIR,
            label="calendars directory",
            is_dir=True,
        )
        calendars = (
            CalendarRegistry.from_directory(calendars_dir)
            if calendars_dir is not None
            else CalendarRegistry()
        )
        cases = load_bonds_file(args.bonds)

        no_quote_ids = [
            c.bond.bond_id
            for c in cases
            if c.settlement_date < c.bond.maturity_date
            and c.quoted_yield is None
            and c.quoted_clean_price is None
            and c.quoted_dirty_price is None
        ]
        if no_quote_ids:
            preview = ", ".join(no_quote_ids[:10])
            if len(no_quote_ids) > 10:
                preview = f"{preview}, ..."
            print(
                f"WARNING: {len(no_quote_ids)} bond(s) have no quote and are priced at yield = coupon rate: {preview}",
                file=sys.stderr,
            )

        curve_path = _resolve_optional_path(
            args.curve,
            skip=args.no_curve,
            flag_name="--curve",
            default_path=DEFAULT_CURVE_PATH,
            label="curve",
        )
        curve = load_curve_file(curve_path) if curve_path is not None else None

        orderbook_path = _resolve_optional_path(
            args.orderbook,
            skip=args.no_orderbook,
            flag_name="--orderbook",
            default_path=DEFAULT_ORDERBOOK_PATH,
            label="orderbook",
        )
        book = load_orderbook_file(orderbook_path) if orderbook_path is not None else None

        engine_mode = cast(Literal["both", "decimal", "numpy"], args.engine)
        if engine_mode == "both" and len(cases) > LARGE_BOTH_WARN_THRESHOLD:
            print(
                "NOTE: --engine both runs the Decimal path on every bond; for large batches use --engine numpy --no-curve (see README, Large batches)",
                file=sys.stderr,
            )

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
