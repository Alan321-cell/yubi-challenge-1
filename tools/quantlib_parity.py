"""Informational QuantLib parity report for day counts and plain fixed-rate bonds.

Dev-time and CI-only comparison script (not required by `make run` or `make test`).
Compares `bondengine.conventions.daycount` and `bondengine.pricing` directly against
QuantLib without relaxing or adjusting either engine's conventions.
"""

from __future__ import annotations

import argparse
import importlib
import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from bondengine.conventions.daycount import DayCountConvention, year_fraction_decimal
from bondengine.pricing import BondTermSheet, HolidayCalendar, price_bond_from_yield

SEED = 20261204
DAYCOUNT_SAMPLES = 20_000
BOND_SAMPLES = 200
DAYCOUNT_MISMATCH_TOL = 1e-12


def _to_ql_date(ql: Any, d: date) -> Any:
    return ql.Date(d.day, d.month, d.year)


def _run_daycount_parity(ql: Any) -> list[str]:
    """Compare 20,000 random date pairs across five day-count conventions."""
    rng = random.Random(SEED)
    start_bound = date(1990, 1, 1)
    span_days = (date(2060, 12, 31) - start_bound).days

    pairs: list[tuple[date, date]] = []
    for _ in range(DAYCOUNT_SAMPLES):
        d_a = start_bound + timedelta(days=rng.randint(0, span_days))
        d_b = start_bound + timedelta(days=rng.randint(0, span_days))
        pairs.append((d_a, d_b) if d_a <= d_b else (d_b, d_a))

    conventions: list[tuple[DayCountConvention, str, Any]] = [
        (DayCountConvention.THIRTY_360_US, "ql.Thirty360(ql.Thirty360.USA)", ql.Thirty360(ql.Thirty360.USA)),
        (DayCountConvention.THIRTY_E_360, "ql.Thirty360(ql.Thirty360.European)", ql.Thirty360(ql.Thirty360.European)),
        (DayCountConvention.ACT_360, "ql.Actual360()", ql.Actual360()),
        (DayCountConvention.ACT_365F, "ql.Actual365Fixed()", ql.Actual365Fixed()),
        (DayCountConvention.ACT_ACT_ISDA, "ql.ActualActual(ql.ActualActual.ISDA)", ql.ActualActual(ql.ActualActual.ISDA)),
    ]

    lines: list[str] = [
        f"## 1. Day-Count Parity ({DAYCOUNT_SAMPLES:,} Random Pairs, Seed `{SEED}`, `1990-01-01..2060-12-31`)",
        "",
        "| Engine Convention | QuantLib DayCounter | Max Abs Diff | Mismatches (> 1e-12) |",
        "| :--- | :--- | ---: | ---: |",
    ]

    mismatch_details: list[str] = []
    for dc, ql_desc, ql_dc in conventions:
        max_diff = 0.0
        mismatches: list[tuple[date, date, float, float, float]] = []
        for d1, d2 in pairs:
            eng_val = float(year_fraction_decimal(d1, d2, dc))
            ql_val = float(ql_dc.yearFraction(_to_ql_date(ql, d1), _to_ql_date(ql, d2)))
            diff = abs(eng_val - ql_val)
            if diff > max_diff:
                max_diff = diff
            if diff > DAYCOUNT_MISMATCH_TOL:
                mismatches.append((d1, d2, eng_val, ql_val, diff))

        lines.append(f"| `{dc.value}` | `{ql_desc}` | `{max_diff:.3e}` | `{len(mismatches):,}` |")
        if mismatches:
            mismatch_details.append(f"### Mismatches > 1e-12 for `{dc.value}` vs `{ql_desc}` ({len(mismatches):,} pairs, showing up to 10)")
            mismatch_details.append("")
            mismatch_details.append("| Start Date | End Date | Engine DCF | QuantLib DCF | Abs Diff |")
            mismatch_details.append("| :--- | :--- | ---: | ---: | ---: |")
            for d1, d2, eng_val, ql_val, diff in mismatches[:10]:
                mismatch_details.append(
                    f"| `{d1.isoformat()}` | `{d2.isoformat()}` | `{eng_val:.12f}` | `{ql_val:.12f}` | `{diff:.3e}` |"
                )
            mismatch_details.append("")

    if mismatch_details:
        lines.append("")
        lines.extend(mismatch_details)
    else:
        lines.append("")
        lines.append("All 5 day-count conventions matched QuantLib within `1e-12` across all 20,000 random pairs.")
        lines.append("")

    return lines


def _run_bond_parity(ql: Any) -> list[str]:
    """Compare 200 random mid-month fixed-rate bonds against QuantLib FixedRateBond."""
    rng = random.Random(SEED + 1)
    no_holiday_cal = HolidayCalendar(name="NONE", holidays=frozenset(), weekend_days=frozenset())

    freq_choices = [
        ("ANNUAL", ql.Period(ql.Annual), ql.Annual),
        ("SEMI_ANNUAL", ql.Period(ql.Semiannual), ql.Semiannual),
        ("QUARTERLY", ql.Period(ql.Quarterly), ql.Quarterly),
    ]

    specs: list[dict[str, Any]] = []
    for idx in range(BOND_SAMPLES):
        freq_name, ql_period, ql_freq = rng.choice(freq_choices)
        issue_year = rng.randint(2020, 2035)
        issue_month = rng.randint(1, 12)
        issue_day = rng.randint(1, 27)
        years = rng.randint(1, 20)
        issue_dt = date(issue_year, issue_month, issue_day)
        mat_dt = date(issue_year + years, issue_month, issue_day)
        max_offset = (mat_dt - issue_dt).days - 1
        settle_dt = issue_dt + timedelta(days=rng.randint(0, max_offset))
        coupon_dec = Decimal(rng.randint(100, 1200)) / Decimal("10000")
        yield_dec = Decimal(rng.randint(100, 1500)) / Decimal("10000")
        specs.append(
            {
                "idx": idx,
                "issue": issue_dt,
                "maturity": mat_dt,
                "settle": settle_dt,
                "freq_name": freq_name,
                "ql_period": ql_period,
                "ql_freq": ql_freq,
                "coupon": coupon_dec,
                "yield": yield_dec,
            }
        )

    conv_configs: list[tuple[DayCountConvention, str, Any]] = [
        (DayCountConvention.THIRTY_360_US, "ql.Thirty360(ql.Thirty360.USA)", lambda _s: ql.Thirty360(ql.Thirty360.USA)),
        (DayCountConvention.ACT_365F, "ql.Actual365Fixed()", lambda _s: ql.Actual365Fixed()),
        (DayCountConvention.ACT_ACT_ICMA, "ql.ActualActual(ql.ActualActual.ISMA, schedule)", lambda s: ql.ActualActual(ql.ActualActual.ISMA, s)),
    ]

    lines: list[str] = [
        f"## 2. Fixed-Rate Bond Parity ({BOND_SAMPLES} Random Mid-Month Bonds x 3 Conventions, `end_of_month=False`, `UNADJUSTED`)",
        "",
        "| Day Count | QuantLib Convention | Max Clean Diff | Max Dirty Diff | Max Accrued Diff |",
        "| :--- | :--- | ---: | ---: | ---: |",
    ]

    worst_sections: list[str] = []
    for dc, ql_desc, ql_dc_factory in conv_configs:
        records: list[dict[str, Any]] = []
        for sp in specs:
            bond = BondTermSheet(
                bond_id=f"QL-BOND-{sp['idx']:03d}",
                face_value=Decimal("100"),
                coupon_rate=sp["coupon"],
                issue_date=sp["issue"],
                maturity_date=sp["maturity"],
                frequency=sp["freq_name"],
                day_count=dc,
                business_day_convention="UNADJUSTED",
                calendar_name="NONE",
                end_of_month=False,
            )
            ours = price_bond_from_yield(bond, sp["settle"], sp["yield"], calendar=no_holiday_cal)

            ql_settle = _to_ql_date(ql, sp["settle"])
            ql.Settings.instance().evaluationDate = ql_settle
            sched = ql.Schedule(
                _to_ql_date(ql, sp["issue"]),
                _to_ql_date(ql, sp["maturity"]),
                sp["ql_period"],
                ql.NullCalendar(),
                ql.Unadjusted,
                ql.Unadjusted,
                ql.DateGeneration.Backward,
                False,
            )
            ql_dc = ql_dc_factory(sched)
            ql_bond = ql.FixedRateBond(
                0,
                100.0,
                sched,
                [float(sp["coupon"])],
                ql_dc,
                ql.Unadjusted,
            )
            ql_clean = float(ql_bond.cleanPrice(float(sp["yield"]), ql_dc, ql.Compounded, sp["ql_freq"]))
            ql_dirty = float(ql_bond.dirtyPrice(float(sp["yield"]), ql_dc, ql.Compounded, sp["ql_freq"]))
            ql_acc = float(ql_bond.accruedAmount(ql_settle))

            our_clean = float(ours.clean_price_exact)
            our_dirty = float(ours.dirty_price_exact)
            our_acc = float(ours.accrued_interest_exact)

            clean_diff = abs(our_clean - ql_clean)
            dirty_diff = abs(our_dirty - ql_dirty)
            acc_diff = abs(our_acc - ql_acc)
            worst_diff = max(clean_diff, dirty_diff, acc_diff)
            records.append(
                {
                    "sp": sp,
                    "our_clean": our_clean,
                    "ql_clean": ql_clean,
                    "clean_diff": clean_diff,
                    "our_dirty": our_dirty,
                    "ql_dirty": ql_dirty,
                    "dirty_diff": dirty_diff,
                    "our_acc": our_acc,
                    "ql_acc": ql_acc,
                    "acc_diff": acc_diff,
                    "worst_diff": worst_diff,
                }
            )

        max_clean = max(r["clean_diff"] for r in records)
        max_dirty = max(r["dirty_diff"] for r in records)
        max_acc = max(r["acc_diff"] for r in records)
        lines.append(
            f"| `{dc.value}` | `{ql_desc}` | `{max_clean:.3e}` | `{max_dirty:.3e}` | `{max_acc:.3e}` |"
        )

        top_worst = sorted(records, key=lambda r: r["worst_diff"], reverse=True)[:10]
        worst_sections.append(f"### Top 10 Worst Cases for `{dc.value}` vs `{ql_desc}`")
        worst_sections.append("")
        worst_sections.append(
            "| Issue | Maturity | Settle | Freq | Cpn | Yield | Engine (C/D/A) | QuantLib (C/D/A) | Max Diff (C/D/A) |"
        )
        worst_sections.append("| :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- |")
        for r in top_worst:
            sp = r["sp"]
            eng_str = f"{r['our_clean']:.6f} / {r['our_dirty']:.6f} / {r['our_acc']:.6f}"
            ql_str = f"{r['ql_clean']:.6f} / {r['ql_dirty']:.6f} / {r['ql_acc']:.6f}"
            diff_str = f"{r['clean_diff']:.2e} / {r['dirty_diff']:.2e} / {r['acc_diff']:.2e}"
            worst_sections.append(
                f"| `{sp['issue']}` | `{sp['maturity']}` | `{sp['settle']}` | `{sp['freq_name']}` "
                f"| `{sp['coupon']:.4f}` | `{sp['yield']:.4f}` | `{eng_str}` | `{ql_str}` | `{diff_str}` |"
            )
        worst_sections.append("")

    lines.append("")
    lines.extend(worst_sections)
    return lines


def build_report(ql: Any) -> str:
    """Run all QuantLib parity checks and format a Markdown report."""
    header = [
        f"# QuantLib Parity Report (QuantLib `{ql.__version__}`)",
        "",
        "- Engine modules compared: `bondengine.conventions.daycount`, `bondengine.pricing`",
        f"- Random seed: `{SEED}` (bond seed `{SEED + 1}`)",
        "",
    ]
    sections = header + _run_daycount_parity(ql) + _run_bond_parity(ql)
    return "\n".join(sections)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point printing the Markdown QuantLib parity report to stdout."""
    parser = argparse.ArgumentParser(description="Run informational QuantLib parity checks.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to also write the Markdown parity report.",
    )
    args = parser.parse_args(argv)

    try:
        ql = importlib.import_module("QuantLib")
    except ModuleNotFoundError as exc:
        print(
            "QuantLib is not installed in the active environment; install dev-only `QuantLib` to run this script.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    report = build_report(ql)
    print(report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
