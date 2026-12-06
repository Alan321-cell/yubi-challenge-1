"""Regression tests ensuring NumPy batch evaluation retains live cash flows at t_0 == 0."""

from __future__ import annotations

import calendar as stdlib_calendar
import math
import random
from datetime import date
from decimal import Decimal

from bondengine.batch import evaluate_cases
from bondengine.cashflows import build_cashflows
from bondengine.config import NUMPY_PRICE_ABS_TOL, ZERO
from bondengine.conventions.daycount import DayCountConvention
from bondengine.instruments import BondEvaluationCase, BondTermSheet
from bondengine.pricing import compute_remaining_flows_and_times
from bondengine.schedule import Frequency


def test_reproduced_thirty_360_zero_time_flow_parity() -> None:
    """Reproduced 30/360 US monthly EOM bond at t_0 == 0 matches Decimal within 1e-8."""
    settle = date(2025, 3, 30)
    bond = BondTermSheet(
        bond_id="AUDIT-OOS-018",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        issue_date=date(2022, 1, 31),
        maturity_date=date(2032, 1, 31),
        frequency=Frequency.MONTHLY,
        day_count=DayCountConvention.THIRTY_360_US,
        end_of_month=True,
    )
    sched = build_cashflows(bond)
    flows, _ = compute_remaining_flows_and_times(bond, sched, settle)
    assert flows[0][2] == ZERO

    case = BondEvaluationCase(
        bond=bond,
        settlement_date=settle,
        quoted_yield=Decimal("0.065"),
    )
    res = evaluate_cases([case], mode="both")[0]
    assert res.numpy_abs_price_diff is not None
    assert res.numpy_abs_price_diff <= NUMPY_PRICE_ABS_TOL
    assert res.numpy_dirty_price is not None
    assert res.numpy_clean_price is not None
    assert abs(float(res.dirty_price) - res.numpy_dirty_price) <= 1e-6 + NUMPY_PRICE_ABS_TOL
    assert abs(float(res.clean_price) - res.numpy_clean_price) <= 1e-6 + NUMPY_PRICE_ABS_TOL


def test_seeded_month_end_thirty_360_decimal_vs_numpy_parity() -> None:
    """Seeded 300-bond 30/360 month-end batch (incl. Feb 28/29 & 30/31) agrees within 1e-8."""
    rng = random.Random(20261206)
    day_counts = (DayCountConvention.THIRTY_360_US, DayCountConvention.THIRTY_E_360)
    frequencies = (
        Frequency.MONTHLY,
        Frequency.QUARTERLY,
        Frequency.SEMI_ANNUAL,
        Frequency.ANNUAL,
    )
    anchor_days = (28, 29, 30, 31)
    settle_months = (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)

    cases: list[BondEvaluationCase] = []
    for i in range(300):
        dc = day_counts[i % len(day_counts)]
        freq = frequencies[(i // len(day_counts)) % len(frequencies)]
        eom = (i % 2 == 0)

        iss_year = rng.choice((2020, 2021, 2022))
        iss_month = rng.choice((1, 2, 3, 4, 8))
        iss_last = stdlib_calendar.monthrange(iss_year, iss_month)[1]
        iss_day = min(rng.choice(anchor_days), iss_last)
        issue_dt = date(iss_year, iss_month, iss_day)

        mat_year = rng.randint(2026, 2030)
        mat_last = stdlib_calendar.monthrange(mat_year, iss_month)[1]
        mat_day = mat_last if (eom and iss_day == iss_last) else min(iss_day, mat_last)
        maturity_dt = date(mat_year, iss_month, mat_day)

        s_month = settle_months[i % len(settle_months)]
        s_year = 2024 if s_month == 2 and (i % 3 == 0) else rng.choice((2024, 2025))
        s_last = stdlib_calendar.monthrange(s_year, s_month)[1]
        target_s_day = anchor_days[(i // 3) % len(anchor_days)]
        s_day = min(target_s_day, s_last)
        settle_dt = date(s_year, s_month, s_day)

        bond = BondTermSheet(
            bond_id=f"T0-PARITY-{i:03d}",
            face_value=Decimal("100"),
            coupon_rate=Decimal(rng.randint(100, 1100)) / Decimal("10000"),
            issue_date=issue_dt,
            maturity_date=maturity_dt,
            frequency=freq,
            day_count=dc,
            end_of_month=eom,
        )

        quote_kind = i % 3
        if quote_kind == 0:
            y_q = Decimal(rng.randint(150, 1200)) / Decimal("10000")
            cases.append(BondEvaluationCase(bond=bond, settlement_date=settle_dt, quoted_yield=y_q))
        elif quote_kind == 1:
            p_q = Decimal(rng.randint(8500, 11500)) / Decimal("100")
            cases.append(BondEvaluationCase(bond=bond, settlement_date=settle_dt, quoted_clean_price=p_q))
        else:
            p_q = Decimal(rng.randint(8500, 11500)) / Decimal("100")
            cases.append(BondEvaluationCase(bond=bond, settlement_date=settle_dt, quoted_dirty_price=p_q))

    records = evaluate_cases(cases, mode="both", workers=1)
    assert len(records) == 300
    max_diff = 0.0
    for rec in records:
        assert rec.numpy_dirty_price is not None and math.isfinite(rec.numpy_dirty_price)
        assert rec.numpy_clean_price is not None and math.isfinite(rec.numpy_clean_price)
        assert rec.numpy_yield_rate is not None and math.isfinite(rec.numpy_yield_rate)
        assert rec.numpy_abs_price_diff is not None and math.isfinite(rec.numpy_abs_price_diff)
        max_diff = max(max_diff, rec.numpy_abs_price_diff)
    assert max_diff <= NUMPY_PRICE_ABS_TOL
