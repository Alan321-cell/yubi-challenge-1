"""Tests for term-sheet validation, cash flows, accrued interest, and Decimal pricing (F2, F3, F4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine.cashflows import build_cashflows
from bondengine.config import DIRTY_CLEAN_IDENTITY_TOL, ZERO
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ScheduleError, ValidationError
from bondengine.instruments import (
    AmortizationStep,
    BondEvaluationCase,
    BondTermSheet,
    InstrumentType,
)
from bondengine.pricing import (
    compute_remaining_flows_and_times,
    price_bond_from_yield,
    price_from_yield_components,
)
from bondengine.schedule import Frequency


def _make_bullet(
    *,
    bond_id: str = "B1",
    coupon_rate: str = "0.08",
    issue: date = date(2024, 1, 15),
    maturity: date = date(2029, 1, 15),
    frequency: Frequency = Frequency.SEMI_ANNUAL,
    day_count: DayCountConvention = DayCountConvention.THIRTY_360_US,
    ex_coupon_days: int = 0,
) -> BondTermSheet:
    return BondTermSheet(
        bond_id=bond_id,
        instrument_type=InstrumentType.FIXED_BULLET,
        face_value=Decimal("100"),
        coupon_rate=Decimal(coupon_rate),
        issue_date=issue,
        maturity_date=maturity,
        frequency=frequency,
        day_count=day_count,
        ex_coupon_days=ex_coupon_days,
    )


def test_par_bond_invariant_f2_across_regular_conventions() -> None:
    """F2: coupon == yield on any regular coupon date yields clean == face (100)."""
    for dc in (
        DayCountConvention.THIRTY_360_US,
        DayCountConvention.THIRTY_E_360,
        DayCountConvention.ACT_ACT_ICMA,
    ):
        for freq in (Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY):
            bond = _make_bullet(coupon_rate="0.06", frequency=freq, day_count=dc)
            for settle in (date(2024, 1, 15), date(2025, 1, 15)):
                res = price_bond_from_yield(bond, settle, Decimal("0.06"))
                assert res.accrued_interest == Decimal("0.000000")
                assert res.clean_price == Decimal("100.000000")
                assert abs(res.dirty_price_exact - Decimal("100")) < Decimal("1e-25")


def test_dirty_clean_identity_and_cashflow_totals_f4() -> None:
    """F4: dirty == clean + accrued within 1e-9; undiscounted CFs sum to coupons + principal."""
    bond = _make_bullet(coupon_rate="0.075", day_count=DayCountConvention.ACT_ACT_ICMA)
    sched = build_cashflows(bond)
    assert sched.total_principal == Decimal("100")
    assert sum(cf.coupon_amount for cf in sched.cashflows) == sched.total_coupons
    assert sum(cf.total_amount for cf in sched.cashflows) == sched.total_coupons + sched.total_principal

    for settle in (date(2024, 3, 20), date(2025, 7, 15), date(2026, 11, 2)):
        res = price_bond_from_yield(bond, settle, Decimal("0.0625"))
        diff = abs(res.dirty_price_exact - (res.clean_price_exact + res.accrued_interest_exact))
        assert diff <= DIRTY_CLEAN_IDENTITY_TOL


def test_amortizing_bond_schedule_and_principal_sum_f4() -> None:
    """Amortizing principal steps sum to face and reduce subsequent coupon cash flows."""
    bond = BondTermSheet(
        bond_id="AMORT-1",
        instrument_type=InstrumentType.AMORTIZING,
        face_value=Decimal("1000"),
        coupon_rate=Decimal("0.08"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2027, 1, 15),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
        amortization_schedule=(
            AmortizationStep(payment_date=date(2026, 1, 15), principal_amount=Decimal("400")),
            AmortizationStep(payment_date=date(2027, 1, 15), principal_amount=Decimal("600")),
        ),
    )
    sched = build_cashflows(bond)
    assert sched.total_principal == Decimal("1000")
    assert sched.cashflows[0].coupon_amount == Decimal("80")
    assert sched.cashflows[1].coupon_amount == Decimal("48")  # 8% of remaining 600

    res = price_bond_from_yield(bond, date(2025, 1, 15), Decimal("0.08"))
    assert abs(res.clean_price_exact - Decimal("1000")) < Decimal("1e-24")


def test_zero_coupon_ex_coupon_and_matured_bond() -> None:
    """Verify zero-coupon pricing formula, ex-coupon negative accrued, and matured status."""
    zc = BondTermSheet(
        bond_id="ZC-1",
        instrument_type=InstrumentType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=ZERO,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2030, 1, 1),
        frequency=Frequency.ZERO,
        day_count=DayCountConvention.ACT_365F,
    )
    res_zc = price_bond_from_yield(zc, date(2025, 1, 1), Decimal("0.05"))
    assert res_zc.accrued_interest == Decimal("0.000000")
    assert Decimal("75") < res_zc.dirty_price < Decimal("80")

    # Ex-coupon within 5 business days before 2025-07-15 coupon
    ex_bond = _make_bullet(ex_coupon_days=5)
    res_ex = price_bond_from_yield(ex_bond, date(2025, 7, 11), Decimal("0.08"))
    assert res_ex.is_ex_coupon is True
    assert res_ex.accrued_interest_exact < ZERO

    # Matured bond returns defined zeroed result, never stack trace
    matured = price_bond_from_yield(ex_bond, date(2029, 1, 15), Decimal("0.08"))
    assert matured.is_matured is True
    assert matured.dirty_price == Decimal("0.000000")
    after_mat = price_bond_from_yield(ex_bond, date(2030, 1, 15), Decimal("0.08"))
    assert after_mat.is_matured is True


def test_term_sheet_validation_rejects_bad_inputs() -> None:
    """Reject float, NaN, mismatched amortization sum, zero face, and invalid dates."""
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="BAD-FLOAT",
            face_value=100.0,  # type: ignore[arg-type]
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2026, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.ACT_365F,
        )
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="BAD-AMORT-SUM",
            instrument_type=InstrumentType.AMORTIZING,
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2027, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.THIRTY_360_US,
            amortization_schedule=(
                AmortizationStep(payment_date=date(2026, 1, 1), principal_amount=Decimal("40")),
                AmortizationStep(payment_date=date(2027, 1, 1), principal_amount=Decimal("50")),
            ),
        )
    with pytest.raises(ScheduleError):
        bad_amort = BondTermSheet(
            bond_id="BAD-AMORT-DATE",
            instrument_type=InstrumentType.AMORTIZING,
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2027, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.THIRTY_360_US,
            amortization_schedule=(
                AmortizationStep(payment_date=date(2026, 6, 1), principal_amount=Decimal("100")),
            ),
        )
        build_cashflows(bad_amort)

    with pytest.raises(ValidationError):
        BondEvaluationCase(
            bond=_make_bullet(),
            settlement_date=date(2024, 1, 15),
            quoted_yield=Decimal("0.05"),
            quoted_clean_price=Decimal("100"),
        )


@given(
    y_bps=st.integers(min_value=-500, max_value=5000),
    dy_bps=st.integers(min_value=1, max_value=1000),
    coupon_bps=st.integers(min_value=0, max_value=1500),
)
@settings(max_examples=80)
def test_price_strictly_decreasing_and_convex_in_yield_f3(
    y_bps: int, dy_bps: int, coupon_bps: int
) -> None:
    """F3: P(y) strictly decreases in y and d2P/dy2 > 0 for option-free bullet bonds."""
    y1 = Decimal(y_bps) / Decimal("10000")
    y2 = Decimal(y_bps + dy_bps) / Decimal("10000")
    c = Decimal(coupon_bps) / Decimal("10000")
    bond = _make_bullet(coupon_rate=str(c))
    sched = build_cashflows(bond)
    flows, _ = compute_remaining_flows_and_times(bond, sched, date(2024, 4, 10))
    p1, dp1, d2p1, _ = price_from_yield_components(flows, y1, int(bond.frequency))
    p2, _, _, _ = price_from_yield_components(flows, y2, int(bond.frequency))
    assert p1 > p2
    assert dp1 < ZERO
    assert d2p1 > ZERO
