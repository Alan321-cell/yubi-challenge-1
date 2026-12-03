"""Tests for bracketed Newton-Raphson + bisection yield solver (F1, F12)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine.config import ROUND_TRIP_PRICE_TOL, ZERO
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ConvergenceError, ValidationError
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency
from bondengine.yield_solver import solve_yield_from_price


def _bullet(
    *,
    coupon: str = "0.065",
    freq: Frequency = Frequency.SEMI_ANNUAL,
    dc: DayCountConvention = DayCountConvention.ACT_ACT_ICMA,
    issue: date = date(2024, 1, 15),
    maturity: date = date(2034, 1, 15),
) -> BondTermSheet:
    return BondTermSheet(
        bond_id="YIELD-TEST",
        instrument_type=InstrumentType.FIXED_BULLET,
        face_value=Decimal("100"),
        coupon_rate=Decimal(coupon),
        issue_date=issue,
        maturity_date=maturity,
        frequency=freq,
        day_count=dc,
    )


@given(
    yield_bps=st.integers(min_value=-500, max_value=8000),
    coupon_bps=st.integers(min_value=0, max_value=1500),
    settle_offset=st.integers(min_value=0, max_value=3200),
    is_clean=st.booleans(),
)
@settings(max_examples=120)
def test_round_trip_price_yield_parity_f1(
    yield_bps: int, coupon_bps: int, settle_offset: int, is_clean: bool
) -> None:
    """F1: price(yield(price)) == price within 1e-10 across -5% to +80% yields."""
    from datetime import timedelta

    bond = _bullet(coupon=str(Decimal(coupon_bps) / Decimal("10000")))
    settle = bond.issue_date + timedelta(days=settle_offset)
    y_true = Decimal(yield_bps) / Decimal("10000")

    priced = price_bond_from_yield(bond, settle, y_true)
    target = priced.clean_price_exact if is_clean else priced.dirty_price_exact
    solved = solve_yield_from_price(bond, settle, target, is_clean=is_clean)
    repriced = price_bond_from_yield(bond, settle, solved.yield_rate_exact)

    assert abs(repriced.dirty_price_exact - priced.dirty_price_exact) <= ROUND_TRIP_PRICE_TOL
    assert abs(solved.yield_rate_exact - y_true) <= Decimal("1e-10")


def test_yield_solver_edge_cases_f12() -> None:
    """Solver handles zero coupon, single remaining CF, negative yield, 80% yield, and errors."""
    # Zero coupon at negative yield (-2.5%) and high yield (+60%)
    zc = BondTermSheet(
        bond_id="ZC-SOLVE",
        instrument_type=InstrumentType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=ZERO,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2029, 1, 1),
        frequency=Frequency.ZERO,
        day_count=DayCountConvention.ACT_365F,
    )
    for y_str in ("-0.025", "0.00", "0.60"):
        y_true = Decimal(y_str)
        p = price_bond_from_yield(zc, date(2025, 6, 15), y_true)
        res = solve_yield_from_price(zc, date(2025, 6, 15), p.clean_price_exact, is_clean=True)
        assert abs(res.yield_rate_exact - y_true) <= Decimal("1e-11")

    # Single remaining cash flow (last period before maturity)
    short_bond = _bullet(issue=date(2024, 1, 15), maturity=date(2025, 1, 15))
    p_single = price_bond_from_yield(short_bond, date(2024, 10, 15), Decimal("0.095"))
    s_single = solve_yield_from_price(short_bond, date(2024, 10, 15), p_single.dirty_price_exact, is_clean=False)
    assert abs(s_single.yield_rate_exact - Decimal("0.095")) <= Decimal("1e-11")

    # Failure cases raise typed errors cleanly
    with pytest.raises(ValidationError):
        solve_yield_from_price(short_bond, date(2025, 1, 15), Decimal("100"))
    with pytest.raises(ValidationError):
        solve_yield_from_price(short_bond, date(2024, 6, 1), Decimal("-10"), is_clean=False)
    # Mathematically valid deep-negative yield root (~ -199%) still solves,
    # whereas absurd prices outside the [-f + 1e-6, high] bracket or max_iter=1 raise ConvergenceError.
    extreme = solve_yield_from_price(short_bond, date(2024, 6, 1), Decimal("10000"), is_clean=False)
    assert extreme.yield_rate_exact < Decimal("-1.5")

    with pytest.raises(ConvergenceError):
        solve_yield_from_price(short_bond, date(2024, 6, 1), Decimal("1e20"), is_clean=False)
    with pytest.raises(ConvergenceError):
        solve_yield_from_price(
            short_bond,
            date(2024, 6, 1),
            p_single.dirty_price_exact,
            is_clean=False,
            max_iter=1,
            initial_guess="2.5",
        )
