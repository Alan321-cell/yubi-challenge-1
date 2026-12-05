"""Informational QuantLib parity report for day counts and plain fixed-rate bonds.

Dev-time and CI-only comparison script (not required by `make run` or `make test`).
Compares `bondengine.conventions.daycount` and `bondengine.pricing` directly against
QuantLib without relaxing or adjusting either engine's conventions.
"""

from __future__ import annotations

import argparse
import calendar
import importlib
import random
import statistics
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from bondengine.conventions.daycount import DayCountConvention, year_fraction_decimal
from bondengine.pricing import BondTermSheet, HolidayCalendar, price_bond_from_yield

SEED = 20261204
STRESS_SEED = 20261207
DAYCOUNT_SAMPLES = 20_000
BOND_SAMPLES = 200
STRESS_SAMPLES = 3_000
DAYCOUNT_MISMATCH_TOL = 1e-12
FREQ_PERIODS_PER_YEAR: dict[str, int] = {
    "ANNUAL": 1,
    "SEMI_ANNUAL": 2,
    "QUARTERLY": 4,
}


def _to_ql_date(ql: Any, d: date) -> Any:
    return ql.Date(d.day, d.month, d.year)


def _from_ql_date(d: Any) -> date:
    return date(d.year(), d.month(), d.dayOfMonth())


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


def _freq_choices(ql: Any) -> list[tuple[str, Any, Any]]:
    """Return supported bond frequency specifications shared across parity generators."""
    return [
        ("ANNUAL", ql.Period(ql.Annual), ql.Annual),
        ("SEMI_ANNUAL", ql.Period(ql.Semiannual), ql.Semiannual),
        ("QUARTERLY", ql.Period(ql.Quarterly), ql.Quarterly),
    ]


def _generate_bond_specs(ql: Any) -> list[dict[str, Any]]:
    """Generate the deterministic sample of random mid-month fixed-rate bond specs."""
    rng = random.Random(SEED + 1)
    freq_choices = _freq_choices(ql)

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
    return specs


def _generate_thirty360_stress_specs(ql: Any) -> list[dict[str, Any]]:
    """Generate 3,000 regular mid-month bond specs settling on month-end days {28, 29, 30, 31}."""
    rng = random.Random(STRESS_SEED)
    freq_choices = _freq_choices(ql)
    target_days = (28, 29, 30, 31)

    specs: list[dict[str, Any]] = []
    for idx in range(STRESS_SAMPLES):
        freq_name, ql_period, ql_freq = rng.choice(freq_choices)
        issue_year = rng.randint(2020, 2035)
        issue_month = rng.randint(1, 12)
        issue_day = rng.randint(1, 27)
        years = rng.randint(1, 20)
        issue_dt = date(issue_year, issue_month, issue_day)
        mat_dt = date(issue_year + years, issue_month, issue_day)
        while True:
            settle_year = rng.randint(issue_dt.year, mat_dt.year)
            settle_month = rng.randint(1, 12)
            settle_day = rng.choice(target_days)
            if settle_day <= calendar.monthrange(settle_year, settle_month)[1]:
                candidate = date(settle_year, settle_month, settle_day)
                if issue_dt <= candidate < mat_dt:
                    settle_dt = candidate
                    break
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
    return specs


def _build_ql_schedule(ql: Any, sp: dict[str, Any]) -> Any:
    """Build the unadjusted backward QuantLib coupon schedule for a bond spec."""
    return ql.Schedule(
        _to_ql_date(ql, sp["issue"]),
        _to_ql_date(ql, sp["maturity"]),
        sp["ql_period"],
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Backward,
        False,
    )


def _price_engine_and_setup(
    ql: Any,
    sp: dict[str, Any],
    dc: DayCountConvention,
    no_holiday_cal: HolidayCalendar,
) -> tuple[Any, Any, Any]:
    """Price the engine bond and prepare QuantLib evaluationDate and schedule."""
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
    sched = _build_ql_schedule(ql, sp)
    return ours, ql_settle, sched


def _make_parity_record(
    sp: dict[str, Any],
    our_clean: float,
    our_dirty: float,
    our_acc: float,
    ql_clean: float,
    ql_dirty: float,
    ql_acc: float,
) -> dict[str, Any]:
    """Construct a standardized comparison record for one bond."""
    clean_diff = abs(our_clean - ql_clean)
    dirty_diff = abs(our_dirty - ql_dirty)
    acc_diff = abs(our_acc - ql_acc)
    max_price_diff = max(clean_diff, dirty_diff)
    worst_diff = max(max_price_diff, acc_diff)
    return {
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
        "max_price_diff": max_price_diff,
        "worst_diff": worst_diff,
    }


def _evaluate_bond_specs(
    ql: Any,
    specs: list[dict[str, Any]],
    no_holiday_cal: HolidayCalendar,
    dc: DayCountConvention,
    ql_accrual_factory: Any,
    ql_discount_factory: Any | None = None,
) -> list[dict[str, Any]]:
    """Compare engine vs QuantLib clean/dirty/accrued values across a fixed bond spec list."""
    discount_factory = ql_accrual_factory if ql_discount_factory is None else ql_discount_factory
    records: list[dict[str, Any]] = []
    for sp in specs:
        ours, ql_settle, sched = _price_engine_and_setup(ql, sp, dc, no_holiday_cal)
        ql_accrual_dc = ql_accrual_factory(sched)
        ql_discount_dc = discount_factory(sched)
        ql_bond = ql.FixedRateBond(
            0,
            100.0,
            sched,
            [float(sp["coupon"])],
            ql_accrual_dc,
            ql.Unadjusted,
        )
        ql_clean = float(ql_bond.cleanPrice(float(sp["yield"]), ql_discount_dc, ql.Compounded, sp["ql_freq"]))
        ql_dirty = float(ql_bond.dirtyPrice(float(sp["yield"]), ql_discount_dc, ql.Compounded, sp["ql_freq"]))
        ql_acc = float(ql_bond.accruedAmount(ql_settle))
        records.append(
            _make_parity_record(
                sp=sp,
                our_clean=float(ours.clean_price_exact),
                our_dirty=float(ours.dirty_price_exact),
                our_acc=float(ours.accrued_interest_exact),
                ql_clean=ql_clean,
                ql_dirty=ql_dirty,
                ql_acc=ql_acc,
            )
        )
    return records


def _summarize_parity_records(records: list[dict[str, Any]]) -> tuple[float, float, float, int, float]:
    """Compute max diffs, count with max price diff > 1e-9, and median max price diff."""
    max_clean = max(r["clean_diff"] for r in records)
    max_dirty = max(r["dirty_diff"] for r in records)
    max_acc = max(r["acc_diff"] for r in records)
    price_diffs = [r["max_price_diff"] for r in records]
    count_gt_1e9 = sum(1 for diff in price_diffs if diff > 1e-9)
    median_price_diff = float(statistics.median(price_diffs))
    return max_clean, max_dirty, max_acc, count_gt_1e9, median_price_diff


def _format_case_rows(records: list[dict[str, Any]]) -> list[str]:
    """Format detailed comparison rows for a list of bond parity records."""
    rows = [
        "| Issue | Maturity | Settle | Freq | Cpn | Yield | Engine (C/D/A) | QuantLib (C/D/A) | Diff (C/D/A) |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- |",
    ]
    for r in records:
        sp = r["sp"]
        eng_str = f"{r['our_clean']:.6f} / {r['our_dirty']:.6f} / {r['our_acc']:.6f}"
        ql_str = f"{r['ql_clean']:.6f} / {r['ql_dirty']:.6f} / {r['ql_acc']:.6f}"
        diff_str = f"{r['clean_diff']:.2e} / {r['dirty_diff']:.2e} / {r['acc_diff']:.2e}"
        rows.append(
            f"| `{sp['issue']}` | `{sp['maturity']}` | `{sp['settle']}` | `{sp['freq_name']}` "
            f"| `{sp['coupon']:.4f}` | `{sp['yield']:.4f}` | `{eng_str}` | `{ql_str}` | `{diff_str}` |"
        )
    return rows


def _run_bond_parity(
    ql: Any,
    specs: list[dict[str, Any]],
    no_holiday_cal: HolidayCalendar,
) -> tuple[list[str], dict[DayCountConvention, list[dict[str, Any]]]]:
    """Compare 200 random mid-month fixed-rate bonds against QuantLib FixedRateBond."""
    conv_configs: list[tuple[DayCountConvention, str, Any]] = [
        (DayCountConvention.THIRTY_360_US, "ql.Thirty360(ql.Thirty360.USA)", lambda _s: ql.Thirty360(ql.Thirty360.USA)),
        (DayCountConvention.THIRTY_E_360, "ql.Thirty360(ql.Thirty360.European)", lambda _s: ql.Thirty360(ql.Thirty360.European)),
        (DayCountConvention.ACT_360, "ql.Actual360()", lambda _s: ql.Actual360()),
        (DayCountConvention.ACT_365F, "ql.Actual365Fixed()", lambda _s: ql.Actual365Fixed()),
        (DayCountConvention.ACT_ACT_ISDA, "ql.ActualActual(ql.ActualActual.ISDA)", lambda _s: ql.ActualActual(ql.ActualActual.ISDA)),
        (DayCountConvention.ACT_ACT_ICMA, "ql.ActualActual(ql.ActualActual.ISMA, schedule)", lambda s: ql.ActualActual(ql.ActualActual.ISMA, s)),
    ]

    lines: list[str] = [
        f"## 2. Fixed-Rate Bond Parity ({BOND_SAMPLES} Random Mid-Month Bonds x {len(conv_configs)} Conventions, `end_of_month=False`, `UNADJUSTED`)",
        "",
        "| Day Count | QuantLib Convention | Max Clean Diff | Max Dirty Diff | Max Accrued Diff | Count (> 1e-9) | Median Price Diff |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]

    worst_sections: list[str] = []
    results_by_dc: dict[DayCountConvention, list[dict[str, Any]]] = {}
    for dc, ql_desc, ql_dc_factory in conv_configs:
        records = _evaluate_bond_specs(ql, specs, no_holiday_cal, dc, ql_dc_factory)
        results_by_dc[dc] = records
        max_clean, max_dirty, max_acc, count_gt_1e9, median_price_diff = _summarize_parity_records(records)
        lines.append(
            f"| `{dc.value}` | `{ql_desc}` | `{max_clean:.3e}` | `{max_dirty:.3e}` | `{max_acc:.3e}` "
            f"| `{count_gt_1e9} / {len(records)}` | `{median_price_diff:.3e}` |"
        )

        top_worst = sorted(records, key=lambda r: r["worst_diff"], reverse=True)[:10]
        worst_sections.append(f"### Top 10 Worst Cases for `{dc.value}` vs `{ql_desc}`")
        worst_sections.append("")
        worst_sections.extend(_format_case_rows(top_worst))
        worst_sections.append("")

    lines.append("")
    lines.extend(worst_sections)
    return lines, results_by_dc


def _run_act365f_isma_section(
    ql: Any,
    specs: list[dict[str, Any]],
    no_holiday_cal: HolidayCalendar,
) -> list[str]:
    """Compare ACT/365F bonds when QuantLib uses Actual365Fixed accrual with ISMA discounting."""
    records = _evaluate_bond_specs(
        ql,
        specs,
        no_holiday_cal,
        DayCountConvention.ACT_365F,
        lambda _s: ql.Actual365Fixed(),
        lambda s: ql.ActualActual(ql.ActualActual.ISMA, s),
    )
    max_clean, max_dirty, max_acc, count_gt_1e9, median_price_diff = _summarize_parity_records(records)
    return [
        "## 3. ACT/365F with ISMA discounting",
        "",
        f"- Sample: exact same `{len(specs)}` `ACT/365F` bonds from Section 2",
        "- QuantLib setup: `FixedRateBond(..., ql.Actual365Fixed())` priced with `cleanPrice/dirtyPrice(yield, ql.ActualActual(ql.ActualActual.ISMA, schedule), ql.Compounded, freq)`",
        "",
        "| Engine Day Count | QuantLib Accrual | QuantLib Discounting | Max Clean Diff | Max Dirty Diff | Max Accrued Diff | Count (> 1e-9) | Median Price Diff |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| `ACT/365F` | `ql.Actual365Fixed()` | `ql.ActualActual(ql.ActualActual.ISMA, schedule)` | `{max_clean:.3e}` | `{max_dirty:.3e}` | `{max_acc:.3e}` | `{count_gt_1e9} / {len(records)}` | `{median_price_diff:.3e}` |",
        "",
    ]


def _run_flat_coupon_leg_section(
    ql: Any,
    specs: list[dict[str, Any]],
    no_holiday_cal: HolidayCalendar,
) -> tuple[list[str], dict[DayCountConvention, list[dict[str, Any]]]]:
    """Compare engine prices with explicit flat-coupon CashFlows.npv + ISMA discounting."""
    leg_configs: list[tuple[DayCountConvention, str, Any]] = [
        (DayCountConvention.ACT_365F, "ql.Actual365Fixed()", lambda _s: ql.Actual365Fixed()),
        (DayCountConvention.ACT_360, "ql.Actual360()", lambda _s: ql.Actual360()),
        (DayCountConvention.ACT_ACT_ISDA, "ql.ActualActual(ql.ActualActual.ISDA)", lambda _s: ql.ActualActual(ql.ActualActual.ISDA)),
    ]

    lines: list[str] = [
        "## 4. Explicit Flat-Coupon Leg Test (`ACT/365F`, `ACT/360`, `ACT/ACT ISDA`)",
        "",
        f"- Sample: same `{len(specs)}` bonds per convention from Section 2",
        "- QuantLib explicit leg: flat coupons `100 * coupon / freq` on each schedule payment date + `100` redemption at maturity, discounted via `ql.CashFlows.npv` with `ql.InterestRate(yield, ql.ActualActual(ql.ActualActual.ISMA, schedule), ql.Compounded, freq)` and `accruedAmount` from `ql.FixedRateBond(..., ql_accrual_dc)`",
        "",
        "| Day Count | QuantLib Accrued DC | Max Clean Diff | Max Dirty Diff | Max Accrued Diff | Count Clean (> 1e-9) | Count Dirty (> 1e-9) | Median Price Diff |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    leg_records_by_dc: dict[DayCountConvention, list[dict[str, Any]]] = {}
    for dc, ql_desc, ql_dc_factory in leg_configs:
        records: list[dict[str, Any]] = []
        for sp in specs:
            ours, ql_settle, sched = _price_engine_and_setup(ql, sp, dc, no_holiday_cal)
            sched_dates = list(sched)
            freq_int = FREQ_PERIODS_PER_YEAR[sp["freq_name"]]
            flat_coupon = 100.0 * float(sp["coupon"]) / freq_int
            leg = [ql.SimpleCashFlow(flat_coupon, d) for d in sched_dates[1:]] + [
                ql.SimpleCashFlow(100.0, sched_dates[-1])
            ]
            ir = ql.InterestRate(
                float(sp["yield"]),
                ql.ActualActual(ql.ActualActual.ISMA, sched),
                ql.Compounded,
                sp["ql_freq"],
            )
            ql_dirty = float(ql.CashFlows.npv(leg, ir, False, ql_settle, ql_settle))
            ql_accrual_dc = ql_dc_factory(sched)
            ql_bond = ql.FixedRateBond(
                0,
                100.0,
                sched,
                [float(sp["coupon"])],
                ql_accrual_dc,
                ql.Unadjusted,
            )
            ql_acc = float(ql_bond.accruedAmount(ql_settle))
            ql_clean = ql_dirty - ql_acc
            records.append(
                _make_parity_record(
                    sp=sp,
                    our_clean=float(ours.clean_price_exact),
                    our_dirty=float(ours.dirty_price_exact),
                    our_acc=float(ours.accrued_interest_exact),
                    ql_clean=ql_clean,
                    ql_dirty=ql_dirty,
                    ql_acc=ql_acc,
                )
            )

        leg_records_by_dc[dc] = records
        max_clean, max_dirty, max_acc, _count_price, median_price_diff = _summarize_parity_records(records)
        clean_gt_1e9 = sum(1 for r in records if r["clean_diff"] > 1e-9)
        dirty_gt_1e9 = sum(1 for r in records if r["dirty_diff"] > 1e-9)
        lines.append(
            f"| `{dc.value}` | `{ql_desc}` | `{max_clean:.3e}` | `{max_dirty:.3e}` | `{max_acc:.3e}` "
            f"| `{clean_gt_1e9} / {len(records)}` | `{dirty_gt_1e9} / {len(records)}` | `{median_price_diff:.3e}` |"
        )

    lines.append("")
    return lines, leg_records_by_dc


def _classify_settlement_date(settle_dt: date) -> tuple[bool, bool, bool]:
    """Return flags for settlement day == 31, Feb 29, and last day of February."""
    is_day_31 = settle_dt.day == 31
    is_feb_29 = settle_dt.month == 2 and settle_dt.day == 29
    is_last_day_of_feb = settle_dt.month == 2 and settle_dt.day == calendar.monthrange(settle_dt.year, 2)[1]
    return is_day_31, is_feb_29, is_last_day_of_feb


def _thirty360_us_days(start: date, end: date) -> int:
    """Compute exact 30/360 US day count from year_fraction_decimal."""
    dcf = year_fraction_decimal(start, end, DayCountConvention.THIRTY_360_US)
    return int((dcf * Decimal("360")).quantize(Decimal("1")))


def _run_thirty360_classification_section(ql: Any, records: list[dict[str, Any]]) -> list[str]:
    """Classify 30/360 US bond mismatches (diff > 1e-9) and report additivity diagnostics."""
    mismatches = [r for r in records if r["max_price_diff"] > 1e-9 or r["worst_diff"] > 1e-9]
    day_31_count = 0
    feb_29_count = 0
    last_feb_count = 0
    none_count = 0
    classified_rows: list[str] = []
    additivity_rows: list[str] = []

    for r in mismatches:
        sp = r["sp"]
        settle_dt: date = sp["settle"]
        is_day_31, is_feb_29, is_last_feb = _classify_settlement_date(settle_dt)
        if is_day_31:
            day_31_count += 1
        if is_feb_29:
            feb_29_count += 1
        if is_last_feb:
            last_feb_count += 1
        labels: list[str] = []
        if is_day_31:
            labels.append("day==31")
        if is_feb_29:
            labels.append("Feb 29")
        if is_last_feb:
            labels.append("last day of Feb")
        if not labels:
            none_count += 1
            labels.append("none of those")
        category = ", ".join(labels)
        classified_rows.append(
            f"| `{sp['issue']}` | `{sp['maturity']}` | `{settle_dt}` | `{category}` "
            f"| `{r['our_clean']:.6f}` | `{r['our_dirty']:.6f}` "
            f"| `{r['ql_clean']:.6f}` | `{r['ql_dirty']:.6f}` "
            f"| `{r['clean_diff']:.2e} / {r['dirty_diff']:.2e}` |"
        )

        sched_dates = [_from_ql_date(d) for d in _build_ql_schedule(ql, sp)]
        last_coupon_date = max(d for d in sched_dates if d <= settle_dt)
        next_coupon_date = min(d for d in sched_dates if d > settle_dt)
        accrued_days = _thirty360_us_days(last_coupon_date, settle_dt)
        remaining_days = _thirty360_us_days(settle_dt, next_coupon_date)
        sum_days = accrued_days + remaining_days
        nominal_period_days = 360 // FREQ_PERIODS_PER_YEAR[sp["freq_name"]]
        additivity_rows.append(
            f"| `{last_coupon_date}` | `{settle_dt}` | `{next_coupon_date}` | `{sp['freq_name']}` "
            f"| `{accrued_days}` | `{remaining_days}` | `{sum_days}` | `{nominal_period_days}` |"
        )

    lines = [
        "## 5. 30/360 US mismatch classification",
        "",
        f"- Total `30/360 US` mismatches (`diff > 1e-9`): `{len(mismatches)} / {len(records)}`",
        "",
        "| Settlement Feature | Count |",
        "| :--- | ---: |",
        f"| Settlement day == 31 | `{day_31_count}` |",
        f"| Settlement is Feb 29 | `{feb_29_count}` |",
        f"| Settlement is last day of February | `{last_feb_count}` |",
        f"| None of those | `{none_count}` |",
        "",
    ]
    if mismatches:
        lines.extend(
            [
                "### All `30/360 US` Mismatches (`diff > 1e-9`)",
                "",
                "| Issue | Maturity | Settle Date | Feature | Engine Clean | Engine Dirty | QuantLib Clean | QuantLib Dirty | Diff (Clean / Dirty) |",
                "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |",
            ]
        )
        lines.extend(classified_rows)
        lines.extend(
            [
                "",
                "### 30/360 US Day-Count Additivity Diagnostics",
                "",
                "| Last Coupon Date | Settlement | Next Coupon Date | Freq | 30/360 US Accrued Days | 30/360 US Settle-to-Next Days | Sum | Nominal Period Days (360/freq) |",
                "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |",
            ]
        )
        lines.extend(additivity_rows)
    else:
        lines.append(f"All {len(records)} `30/360 US` bonds matched QuantLib within `1e-9`.")
    lines.append("")
    return lines


def _run_thirty360_stress_section(
    ql: Any,
    no_holiday_cal: HolidayCalendar,
) -> list[str]:
    """Run targeted 3,000-bond stress test on settlement days {28, 29, 30, 31} for 30/360 US and 30E/360."""
    stress_specs = _generate_thirty360_stress_specs(ql)
    day31_n = sum(1 for sp in stress_specs if sp["settle"].day == 31)
    day30_n = sum(1 for sp in stress_specs if sp["settle"].day == 30)
    feb29_n = sum(1 for sp in stress_specs if sp["settle"].month == 2 and sp["settle"].day == 29)
    feb28_n = sum(1 for sp in stress_specs if sp["settle"].month == 2 and sp["settle"].day == 28)
    m30_n = sum(1 for sp in stress_specs if sp["settle"].month in (4, 6, 9, 11))

    configs: list[tuple[DayCountConvention, str, Any]] = [
        (DayCountConvention.THIRTY_360_US, "ql.Thirty360(ql.Thirty360.USA)", lambda _s: ql.Thirty360(ql.Thirty360.USA)),
        (DayCountConvention.THIRTY_E_360, "ql.Thirty360(ql.Thirty360.European)", lambda _s: ql.Thirty360(ql.Thirty360.European)),
    ]

    lines = [
        f"## 6. Targeted 30/360 Stress Parity ({STRESS_SAMPLES:,} Regular Bonds, Seed `{STRESS_SEED}`)",
        "",
        f"- Settlement distribution (`day in {{28, 29, 30, 31}}`): day 31=`{day31_n}`, day 30=`{day30_n}`, Feb 29=`{feb29_n}`, Feb 28=`{feb28_n}`, 30-day months=`{m30_n}`",
        "",
        "| Day Count | QuantLib Convention | Max Clean Diff | Max Dirty Diff | Max Accrued Diff | Count (> 1e-9) | Median Price Diff |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for dc, ql_desc, ql_dc_factory in configs:
        records = _evaluate_bond_specs(ql, stress_specs, no_holiday_cal, dc, ql_dc_factory)
        max_clean, max_dirty, max_acc, count_gt_1e9, median_price_diff = _summarize_parity_records(records)
        lines.append(
            f"| `{dc.value}` | `{ql_desc}` | `{max_clean:.3e}` | `{max_dirty:.3e}` | `{max_acc:.3e}` "
            f"| `{count_gt_1e9} / {len(records)}` | `{median_price_diff:.3e}` |"
        )
    lines.append("")
    return lines


def _run_isda_flat_coupon_diagnostic_section(
    ql: Any,
    records: list[dict[str, Any]],
) -> list[str]:
    """Classify ACT/ACT ISDA flat-coupon-leg mismatches and report the 5 worst cases."""
    mismatches = [r for r in records if r["max_price_diff"] > 1e-9 or r["worst_diff"] > 1e-9]
    feb29_count = 0
    year_boundary_count = 0
    feb29_only_count = 0
    year_only_count = 0
    both_count = 0
    neither_count = 0

    enriched: list[dict[str, Any]] = []
    for r in mismatches:
        sp = r["sp"]
        settle_dt: date = sp["settle"]
        sched_dates = [_from_ql_date(d) for d in _build_ql_schedule(ql, sp)]
        prev_c = max(d for d in sched_dates if d <= settle_dt)
        next_c = min(d for d in sched_dates if d > settle_dt)
        has_feb29 = any(
            calendar.isleap(yr) and prev_c <= date(yr, 2, 29) <= next_c
            for yr in range(prev_c.year, next_c.year + 1)
        )
        crosses_year = prev_c.year != next_c.year
        if has_feb29:
            feb29_count += 1
        if crosses_year:
            year_boundary_count += 1
        if has_feb29 and crosses_year:
            both_count += 1
            cls_label = "(a) Feb 29 & (b) year boundary"
        elif has_feb29:
            feb29_only_count += 1
            cls_label = "(a) Feb 29 only"
        elif crosses_year:
            year_only_count += 1
            cls_label = "(b) year boundary only"
        else:
            neither_count += 1
            cls_label = "(c) neither"

        enriched.append(
            {
                **r,
                "prev_c": prev_c,
                "next_c": next_c,
                "cls_label": cls_label,
            }
        )

    top5 = sorted(enriched, key=lambda r: r["worst_diff"], reverse=True)[:5]
    lines = [
        "## 7. ACT/ACT ISDA Flat-Coupon Leg Mismatch Diagnostic",
        "",
        f"- Total `ACT/ACT ISDA` flat-coupon-leg mismatches (`diff > 1e-9`): `{len(mismatches)} / {len(records)}`",
        "",
        "| Class | Count | Breakdown |",
        "| :--- | ---: | :--- |",
        f"| (a) Current coupon period contains Feb 29 | `{feb29_count}` | `{feb29_only_count}` Feb 29 only + `{both_count}` both (a) & (b) |",
        f"| (b) Current coupon period crosses calendar-year boundary | `{year_boundary_count}` | `{year_only_count}` year boundary only + `{both_count}` both (a) & (b) |",
        f"| (c) Neither | `{neither_count}` | `0` overlap |",
        "",
        "### Top 5 Worst `ACT/ACT ISDA` Mismatches (All Inputs)",
        "",
        "| Bond ID | Face | Coupon | Issue | Maturity | Settle | Freq | Day Count | BDC | Calendar | EOM | Yield | Current Period | Class | Engine (C/D/A) | QuantLib Leg (C/D/A) | Diff (C/D/A) |",
        "| :--- | ---: | ---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | ---: | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in top5:
        sp = r["sp"]
        eng_str = f"{r['our_clean']:.6f} / {r['our_dirty']:.6f} / {r['our_acc']:.6f}"
        ql_str = f"{r['ql_clean']:.6f} / {r['ql_dirty']:.6f} / {r['ql_acc']:.6f}"
        diff_str = f"{r['clean_diff']:.2e} / {r['dirty_diff']:.2e} / {r['acc_diff']:.2e}"
        lines.append(
            f"| `QL-BOND-{sp['idx']:03d}` | `100` | `{sp['coupon']:.4f}` | `{sp['issue']}` | `{sp['maturity']}` "
            f"| `{sp['settle']}` | `{sp['freq_name']}` | `ACT/ACT ISDA` | `UNADJUSTED` | `NONE` | `False` "
            f"| `{sp['yield']:.4f}` | `{r['prev_c']}..{r['next_c']}` | `{r['cls_label']}` "
            f"| `{eng_str}` | `{ql_str}` | `{diff_str}` |"
        )
    lines.append("")
    return lines


def _add_months_stdlib(anchor: date, months: int) -> date:
    """Pure stdlib month-offset helper for unadjusted mid-month regular schedules."""
    total_months = anchor.year * 12 + (anchor.month - 1) + months
    year, month0 = divmod(total_months, 12)
    return date(year, month0 + 1, anchor.day)


def _dirty_from_first_period_fraction(
    w: float,
    remaining_coupons: int,
    coupon: float,
    yield_rate: float,
    freq: int,
) -> float:
    """Compute street-convention dirty price from first-period fraction `w`."""
    flat_coupon = 100.0 * coupon / freq
    base = 1.0 + yield_rate / freq
    total = 0.0
    for k in range(1, remaining_coupons + 1):
        t_k = w + (k - 1) / freq
        cashflow = flat_coupon + (100.0 if k == remaining_coupons else 0.0)
        total += cashflow * (base ** (-freq * t_k))
    return total


def _run_isda_three_way_section(
    ql: Any,
    isda_leg_records: list[dict[str, Any]],
) -> list[str]:
    """Compare dirty prices A (engine), B (ISDA ref), C (day-ratio ref), and Q (QuantLib leg)."""
    ql_isda = ql.ActualActual(ql.ActualActual.ISDA)
    pair_diffs: dict[str, list[float]] = {
        "A vs B": [],
        "A vs C": [],
        "B vs C": [],
        "Q vs B": [],
        "Q vs C": [],
    }

    for r in isda_leg_records:
        sp = r["sp"]
        freq = FREQ_PERIODS_PER_YEAR[sp["freq_name"]]
        step_months = 12 // freq
        years = sp["maturity"].year - sp["issue"].year
        sched_dates = [_add_months_stdlib(sp["issue"], k * step_months) for k in range(years * freq + 1)]
        settle_dt: date = sp["settle"]
        last_coupon = max(d for d in sched_dates if d <= settle_dt)
        next_coupon = min(d for d in sched_dates if d > settle_dt)
        remaining_coupons = sum(1 for d in sched_dates[1:] if d > settle_dt)

        rem_isda = float(ql_isda.yearFraction(_to_ql_date(ql, settle_dt), _to_ql_date(ql, next_coupon)))
        full_isda = float(ql_isda.yearFraction(_to_ql_date(ql, last_coupon), _to_ql_date(ql, next_coupon)))
        w_b = (rem_isda / full_isda) / freq

        rem_days = (next_coupon - settle_dt).days
        full_days = (next_coupon - last_coupon).days
        w_c = (rem_days / full_days) / freq

        cpn_f = float(sp["coupon"])
        yld_f = float(sp["yield"])
        dirty_a = float(r["our_dirty"])
        dirty_b = _dirty_from_first_period_fraction(w_b, remaining_coupons, cpn_f, yld_f, freq)
        dirty_c = _dirty_from_first_period_fraction(w_c, remaining_coupons, cpn_f, yld_f, freq)
        dirty_q = float(r["ql_dirty"])

        pair_diffs["A vs B"].append(abs(dirty_a - dirty_b))
        pair_diffs["A vs C"].append(abs(dirty_a - dirty_c))
        pair_diffs["B vs C"].append(abs(dirty_b - dirty_c))
        pair_diffs["Q vs B"].append(abs(dirty_q - dirty_b))
        pair_diffs["Q vs C"].append(abs(dirty_q - dirty_c))

    n_total = len(isda_leg_records)
    lines = [
        "## 8. ACT/ACT ISDA Residual Diagnostic (A=Engine, B=ISDA Ref, C=Day-Ratio Ref, Q=QuantLib Leg)",
        "",
        "| Pair | Max Diff | Count (> 1e-9) |",
        "| :--- | ---: | ---: |",
    ]
    for label, diffs in pair_diffs.items():
        max_diff = max(diffs)
        count_gt = sum(1 for d in diffs if d > 1e-9)
        lines.append(f"| `{label}` | `{max_diff:.3e}` | `{count_gt} / {n_total}` |")
    lines.append("")
    return lines


def build_report(ql: Any) -> str:
    """Run all QuantLib parity checks and format a Markdown report."""
    header = [
        f"# QuantLib Parity Report (QuantLib `{ql.__version__}`)",
        "",
        "- Engine modules compared: `bondengine.conventions.daycount`, `bondengine.pricing`",
        f"- Random seed: `{SEED}` (bond seed `{SEED + 1}`, stress seed `{STRESS_SEED}`)",
        "",
    ]
    no_holiday_cal = HolidayCalendar(name="NONE", holidays=frozenset(), weekend_days=frozenset())
    specs = _generate_bond_specs(ql)
    bond_lines, results_by_dc = _run_bond_parity(ql, specs, no_holiday_cal)
    act365f_isma_lines = _run_act365f_isma_section(ql, specs, no_holiday_cal)
    flat_coupon_leg_lines, leg_records_by_dc = _run_flat_coupon_leg_section(ql, specs, no_holiday_cal)
    thirty360_lines = _run_thirty360_classification_section(ql, results_by_dc[DayCountConvention.THIRTY_360_US])
    stress_lines = _run_thirty360_stress_section(ql, no_holiday_cal)
    isda_diag_lines = _run_isda_flat_coupon_diagnostic_section(ql, leg_records_by_dc[DayCountConvention.ACT_ACT_ISDA])
    isda_three_way_lines = _run_isda_three_way_section(ql, leg_records_by_dc[DayCountConvention.ACT_ACT_ISDA])
    sections = (
        header
        + _run_daycount_parity(ql)
        + bond_lines
        + act365f_isma_lines
        + flat_coupon_leg_lines
        + thirty360_lines
        + stress_lines
        + isda_diag_lines
        + isda_three_way_lines
    )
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
