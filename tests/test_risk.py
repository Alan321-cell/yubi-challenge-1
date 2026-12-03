"""Tests for analytic duration, convexity, DV01, and yield elasticity (F7)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine.config import DECIMAL_CONTEXT, RISK_FD_REL_TOL, ZERO
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ValidationError
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.risk import compute_finite_difference_risk, compute_risk_metrics
from bondengine.schedule import Frequency


def _sample_bond(
    coupon: str = "0.075",
    freq: Frequency = Frequency.SEMI_ANNUAL,
    instrument_type: InstrumentType = InstrumentType.FIXED_BULLET,
) -> BondTermSheet:
    return BondTermSheet(
        bond_id="RISK-1",
        instrument_type=instrument_type,
        face_value=Decimal("100"),
        coupon_rate=Decimal(coupon),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2034, 1, 15),
        frequency=freq,
        day_count=DayCountConvention.THIRTY_360_US,
    )


@given(
    yield_bps=st.integers(min_value=-200, max_value=3000),
    coupon_bps=st.integers(min_value=0, max_value=1400),
    freq=st.sampled_from([Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]),
)
@settings(max_examples=60)
def test_analytic_risk_matches_central_finite_differences_f7(
    yield_bps: int, coupon_bps: int, freq: Frequency
) -> None:
    """F7: analytic ModDur, Convexity, and DV01 match central FD bumps within 1e-5 relative."""
    y = Decimal(yield_bps) / Decimal("10000")
    bond = _sample_bond(coupon=str(Decimal(coupon_bps) / Decimal("10000")), freq=freq)
    settle = date(2025, 3, 20)

    analytic = compute_risk_metrics(bond, settle, y)
    fd_mod_dur, fd_conv, fd_dv01 = compute_finite_difference_risk(bond, settle, y)

    assert analytic.macaulay_duration_exact > ZERO
    assert analytic.modified_duration_exact > ZERO
    assert analytic.convexity_exact > ZERO
    assert analytic.dv01_exact > ZERO

    assert float(abs(analytic.modified_duration_exact - fd_mod_dur) / fd_mod_dur) < RISK_FD_REL_TOL
    assert float(abs(analytic.convexity_exact - fd_conv) / fd_conv) < RISK_FD_REL_TOL
    assert float(abs(analytic.dv01_exact - fd_dv01) / fd_dv01) < RISK_FD_REL_TOL

    # Interpretation (b): price-to-yield elasticity equals -ModifiedDuration * y
    with localcontext(DECIMAL_CONTEXT):
        expected_elast = -analytic.modified_duration_exact * y
    assert abs(analytic.price_elasticity_to_yield_exact - expected_elast) < Decimal("1e-30")


def test_zero_coupon_macaulay_duration_and_matured_risk() -> None:
    """Zero-coupon Macaulay duration equals exact time to maturity; matured returns zero."""
    zc = BondTermSheet(
        bond_id="ZC-RISK",
        instrument_type=InstrumentType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=ZERO,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2030, 1, 1),
        frequency=Frequency.ZERO,
        day_count=DayCountConvention.ACT_365F,
    )
    risk = compute_risk_metrics(zc, date(2025, 1, 1), Decimal("0.06"))
    # 5 years + 1 leap day (2028) => 1826 / 365 years
    expected_mac = Decimal(1826) / Decimal(365)
    assert abs(risk.macaulay_duration_exact - expected_mac) < Decimal("1e-24")

    matured = compute_risk_metrics(zc, date(2030, 1, 1), Decimal("0.06"))
    assert matured.is_matured is True
    assert matured.dv01 == Decimal("0.000000")

    with pytest.raises(ValidationError):
        compute_risk_metrics(zc, date(2024, 1, 1), Decimal("0.06"))
    with pytest.raises(ValidationError):
        compute_finite_difference_risk(zc, date(2025, 1, 1), Decimal("0.06"), bump=ZERO)
