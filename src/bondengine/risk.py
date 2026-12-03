"""Analytic duration, convexity, DV01, and yield-price elasticity calculations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondengine.cashflows import CashFlowSchedule, build_cashflows
from bondengine.config import (
    BASIS_POINT,
    DECIMAL_CONTEXT,
    DEFAULT_ROUNDING_POLICY,
    ONE,
    RISK_FD_BUMP,
    TWO,
    ZERO,
    RoundingPolicy,
    round_decimal,
    to_decimal,
)
from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar, validate_supported_date
from bondengine.errors import ValidationError
from bondengine.instruments import BondTermSheet
from bondengine.pricing import (
    compute_remaining_flows_and_times,
    effective_compounding_frequency,
    price_from_yield_components,
)


@dataclass(frozen=True)
class RiskMetrics:
    """Analytic fixed-income interest-rate risk metrics and price-to-yield elasticity."""

    bond_id: str
    settlement_date: date
    yield_rate: Decimal
    dirty_price: Decimal
    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal
    price_elasticity_to_yield: Decimal
    macaulay_duration_exact: Decimal
    modified_duration_exact: Decimal
    convexity_exact: Decimal
    dv01_exact: Decimal
    price_elasticity_to_yield_exact: Decimal
    is_matured: bool


def compute_risk_metrics(
    bond: BondTermSheet,
    settlement_date: date,
    yield_rate: Decimal | int | str,
    *,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> RiskMetrics:
    """Compute analytic Macaulay duration, modified duration, convexity, DV01, and yield elasticity.

    Formulas (periodic compounding at frequency `f`):
        ModDur = -(dP/dy) / P_dirty
        MacDur = ModDur * (1 + y / f)
        Convexity = (d2P/dy2) / P_dirty
        DV01 = ModDur * P_dirty * 0.0001
        Price-to-Yield Elasticity = (dP/dy) * (y / P_dirty) = -ModDur * y
    """
    y_dec = to_decimal(yield_rate, "yield_rate")
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )

    if settlement_date >= bond.maturity_date:
        z_price = round_decimal(ZERO, rounding_policy.price_quantizer)
        return RiskMetrics(
            bond_id=bond.bond_id,
            settlement_date=settlement_date,
            yield_rate=round_decimal(y_dec, rounding_policy.rate_quantizer),
            dirty_price=z_price,
            macaulay_duration=z_price,
            modified_duration=z_price,
            convexity=z_price,
            dv01=z_price,
            price_elasticity_to_yield=z_price,
            macaulay_duration_exact=ZERO,
            modified_duration_exact=ZERO,
            convexity_exact=ZERO,
            dv01_exact=ZERO,
            price_elasticity_to_yield_exact=ZERO,
            is_matured=True,
        )

    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    comp_freq = effective_compounding_frequency(bond)
    f_dec = Decimal(comp_freq)

    dirty, dp_dy, d2p_dy2, _ = price_from_yield_components(flows_with_times, y_dec, comp_freq)
    if dirty <= ZERO:
        raise ValidationError(f"Bond {bond.bond_id} has non-positive dirty price {dirty}")

    mod_dur = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(dp_dy), dirty)
    one_plus_y_over_f = DECIMAL_CONTEXT.add(ONE, DECIMAL_CONTEXT.divide(y_dec, f_dec))
    mac_dur = DECIMAL_CONTEXT.multiply(mod_dur, one_plus_y_over_f)
    convexity = DECIMAL_CONTEXT.divide(d2p_dy2, dirty)
    dv01 = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(mod_dur, dirty), BASIS_POINT)
    elasticity = DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(mod_dur, y_dec))

    return RiskMetrics(
        bond_id=bond.bond_id,
        settlement_date=settlement_date,
        yield_rate=round_decimal(y_dec, rounding_policy.rate_quantizer),
        dirty_price=round_decimal(dirty, rounding_policy.price_quantizer),
        macaulay_duration=round_decimal(mac_dur, rounding_policy.price_quantizer),
        modified_duration=round_decimal(mod_dur, rounding_policy.price_quantizer),
        convexity=round_decimal(convexity, rounding_policy.price_quantizer),
        dv01=round_decimal(dv01, rounding_policy.price_quantizer),
        price_elasticity_to_yield=round_decimal(elasticity, rounding_policy.price_quantizer),
        macaulay_duration_exact=mac_dur,
        modified_duration_exact=mod_dur,
        convexity_exact=convexity,
        dv01_exact=dv01,
        price_elasticity_to_yield_exact=elasticity,
        is_matured=False,
    )


def compute_finite_difference_risk(
    bond: BondTermSheet,
    settlement_date: date,
    yield_rate: Decimal | int | str,
    *,
    bump: Decimal = RISK_FD_BUMP,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute central finite-difference `(modified_duration, convexity, dv01)` for validation."""
    y_dec = to_decimal(yield_rate, "yield_rate")
    if bump <= ZERO:
        raise ValidationError(f"Finite-difference bump must be > 0, got {bump}")
    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    if not flows_with_times:
        return ZERO, ZERO, ZERO

    comp_freq = effective_compounding_frequency(bond)
    p0, _, _, _ = price_from_yield_components(flows_with_times, y_dec, comp_freq)
    p_up, _, _, _ = price_from_yield_components(
        flows_with_times, DECIMAL_CONTEXT.add(y_dec, bump), comp_freq
    )
    p_dn, _, _, _ = price_from_yield_components(
        flows_with_times, DECIMAL_CONTEXT.subtract(y_dec, bump), comp_freq
    )

    two_bump = DECIMAL_CONTEXT.multiply(TWO, bump)
    bump_sq = DECIMAL_CONTEXT.multiply(bump, bump)
    dp_fd = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(p_up, p_dn), two_bump)
    d2p_fd = DECIMAL_CONTEXT.divide(
        DECIMAL_CONTEXT.add(
            DECIMAL_CONTEXT.subtract(p_up, DECIMAL_CONTEXT.multiply(TWO, p0)), p_dn
        ),
        bump_sq,
    )
    mod_dur = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(dp_fd), p0)
    convexity = DECIMAL_CONTEXT.divide(d2p_fd, p0)
    dv01 = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(mod_dur, p0), BASIS_POINT)
    return mod_dur, convexity, dv01
