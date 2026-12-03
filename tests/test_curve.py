"""Tests for discount curves, log-linear DF interpolation, and Z-spread solving."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

import pytest

from bondengine.config import DECIMAL_CONTEXT
from bondengine.conventions.daycount import DayCountConvention
from bondengine.curve import (
    DiscountCurve,
    DiscountCurvePillar,
    DiscountCurveSpec,
    price_bond_from_curve,
    solve_z_spread,
)
from bondengine.errors import ConvergenceError, CurveError, ValidationError
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency


def _flat_curve(rate: str = "0.06") -> DiscountCurve:
    spec = DiscountCurveSpec(
        curve_id="FLAT-6PCT",
        as_of_date=date(2025, 1, 15),
        compounding="CONTINUOUS",
        pillars=(
            DiscountCurvePillar(tenor_years=Decimal("1"), zero_rate=Decimal(rate)),
            DiscountCurvePillar(tenor_years=Decimal("5"), zero_rate=Decimal(rate)),
            DiscountCurvePillar(tenor_years=Decimal("10"), zero_rate=Decimal(rate)),
        ),
    )
    return DiscountCurve(spec)


def test_log_linear_df_interpolation_and_flat_curve_equivalence() -> None:
    """Log-linear DF interpolation matches exact exponential on flat continuous curve."""
    curve = _flat_curve("0.06")
    assert curve.discount_factor("0") == Decimal("1")
    df_3y = curve.discount_factor("3")
    expected_3y = (-Decimal("0.06") * Decimal("3")).exp()
    assert abs(df_3y - expected_3y) < Decimal("1e-28")
    # Extrapolation past 10Y preserves flat 6% continuous zero rate
    df_15y = curve.discount_factor("15")
    expected_15y = (-Decimal("0.06") * Decimal("15")).exp()
    assert abs(df_15y - expected_15y) < Decimal("1e-27")
    assert abs(curve.continuous_zero_rate("7.5") - Decimal("0.06")) < Decimal("1e-28")


def test_z_spread_round_trip_and_flat_curve_parity() -> None:
    """Solving Z-spread recovers exact injected spread; 0 Z-spread matches equivalent YTM."""
    curve = _flat_curve("0.05")
    bond = BondTermSheet(
        bond_id="ZSPREAD-BOND",
        instrument_type=InstrumentType.FIXED_BULLET,
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.07"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2030, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
    )
    settle = date(2025, 4, 10)

    # Price with +175 bps Z-spread, then solve Z-spread from clean and dirty prices
    true_spread = Decimal("0.0175")
    priced = price_bond_from_curve(bond, settle, curve, z_spread=true_spread)
    solved_clean = solve_z_spread(bond, settle, priced.clean_price_exact, curve, is_clean=True)
    solved_dirty = solve_z_spread(bond, settle, priced.dirty_price_exact, curve, is_clean=False)

    assert abs(solved_clean.z_spread_exact - true_spread) < Decimal("1e-12")
    assert abs(solved_dirty.z_spread_exact - true_spread) < Decimal("1e-12")

    # On flat 5% continuous curve with 0 Z-spread, equivalent semi-annual yield is 2*(exp(0.05/2)-1)
    with localcontext(DECIMAL_CONTEXT):
        y_eq = Decimal("2") * ((Decimal("0.05") / Decimal("2")).exp() - Decimal("1"))
    p_ytm = price_bond_from_yield(bond, settle, y_eq)
    p_crv = price_bond_from_curve(bond, settle, curve, z_spread=Decimal("0"))
    assert abs(p_ytm.dirty_price_exact - p_crv.dirty_price_exact) < Decimal("1e-29")


def test_curve_annual_compounding_and_error_cases() -> None:
    """Verify ANNUAL/SEMI_ANNUAL zero-rate pillars and Z-spread ConvergenceError."""
    spec = DiscountCurveSpec(
        curve_id="SEMI-CURVE",
        as_of_date=date(2025, 1, 15),
        compounding="SEMI_ANNUAL",
        pillars=(
            DiscountCurvePillar(tenor_years=Decimal("1"), zero_rate=Decimal("0.06")),
            DiscountCurvePillar(tenor_years=Decimal("5"), zero_rate=Decimal("0.065")),
        ),
    )
    curve = DiscountCurve(spec)
    expected_df_1y = Decimal("1") / (Decimal("1.03") ** 2)
    assert abs(curve.discount_factor("1") - expected_df_1y) < Decimal("1e-26")

    bond = BondTermSheet(
        bond_id="ZERR",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2027, 1, 15),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
    )
    with pytest.raises(ValidationError):
        solve_z_spread(bond, date(2025, 4, 10), Decimal("-5"), curve, is_clean=False)
    with pytest.raises(ConvergenceError):
        solve_z_spread(bond, date(2025, 4, 10), Decimal("100"), curve, max_iter=0)


def test_curve_validation_and_matured_handling() -> None:
    """Invalid pillars, non-monotonic tenors, negative tenors, and matured bonds fail/handle cleanly."""
    with pytest.raises(CurveError):
        DiscountCurveSpec(
            curve_id="BAD-TENORS",
            as_of_date=date(2025, 1, 1),
            pillars=(
                DiscountCurvePillar(tenor_years=Decimal("2"), discount_factor=Decimal("0.9")),
                DiscountCurvePillar(tenor_years=Decimal("2"), discount_factor=Decimal("0.85")),
            ),
        )
    with pytest.raises(CurveError):
        DiscountCurveSpec(
            curve_id="BAD-DF",
            as_of_date=date(2025, 1, 1),
            pillars=(DiscountCurvePillar(tenor_years=Decimal("1"), discount_factor=Decimal("-0.5")),),
        )
    with pytest.raises(CurveError):
        DiscountCurve(
            DiscountCurveSpec(
                curve_id="BAD-DF0",
                as_of_date=date(2025, 1, 1),
                pillars=(
                    DiscountCurvePillar(tenor_years=Decimal("0"), discount_factor=Decimal("0.99")),
                    DiscountCurvePillar(tenor_years=Decimal("1"), discount_factor=Decimal("0.95")),
                ),
            )
        )

    curve = _flat_curve()
    with pytest.raises(CurveError):
        curve.discount_factor("-0.5")
    with pytest.raises(CurveError):
        curve.continuous_zero_rate("0")

    bond = BondTermSheet(
        bond_id="MAT-CRV",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.05"),
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.ACT_365F,
    )
    matured = price_bond_from_curve(bond, date(2025, 1, 1), curve)
    assert matured.is_matured is True
    with pytest.raises(ValidationError):
        solve_z_spread(bond, date(2025, 1, 1), Decimal("100"), curve)
