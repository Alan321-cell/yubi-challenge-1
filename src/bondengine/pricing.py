"""Exact Decimal reference pricing engine (street convention, periodic compounding).

All calculations execute under `DECIMAL_CONTEXT` (prec=34, ROUND_HALF_EVEN) with zero
intermediate rounding; output rounding is applied only at explicit reporting boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondengine.cashflows import (
    CashFlow,
    CashFlowSchedule,
    active_period_for_settlement,
    build_cashflows,
    calculate_accrued_interest,
)
from bondengine.config import (
    DECIMAL_CONTEXT,
    DEFAULT_ROUNDING_POLICY,
    ONE,
    ZERO,
    RoundingPolicy,
    round_decimal,
    to_decimal,
)
from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar, validate_supported_date
from bondengine.conventions.daycount import DayCountConvention, year_fraction_decimal
from bondengine.errors import ValidationError
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.schedule import Frequency


@dataclass(frozen=True)
class DiscountedFlow:
    """Single future cash flow paired with its year-time `t_k` and discounted PV."""

    period_index: int
    payment_date: date
    time_years: Decimal
    cash_amount: Decimal
    present_value: Decimal


@dataclass(frozen=True)
class PricingResult:
    """Deterministic pricing output containing exact unrounded and boundary-rounded values."""

    bond_id: str
    settlement_date: date
    yield_rate: Decimal
    compounding_frequency: int
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    dirty_price_exact: Decimal
    clean_price_exact: Decimal
    accrued_interest_exact: Decimal
    is_matured: bool
    is_ex_coupon: bool
    discounted_flows: tuple[DiscountedFlow, ...]


def effective_compounding_frequency(bond: BondTermSheet) -> int:
    """Return compounding frequency `f` (coupon frequency, or zero-coupon convention)."""
    if bond.frequency == Frequency.ZERO:
        return bond.zero_compounding_frequency
    return int(bond.frequency)


def compute_remaining_flows_and_times(
    bond: BondTermSheet,
    schedule: CashFlowSchedule,
    settlement_date: date,
) -> tuple[tuple[tuple[CashFlow, Decimal, Decimal], ...], bool]:
    """Build remaining `(cashflow, effective_amount, time_years)` tuples from `settlement_date`.

    Street-convention time-to-cashflow `t_k` (in years):
    - Zero-coupon: single maturity redemption at `t_1 = DCF(settlement, maturity)`.
    - Coupon-bearing:
        For the active period `[accrual_start, accrual_end]`:
        - If regular (`not is_stub`): `u = DCF(settlement, accrual_end) / DCF(accrual_start, accrual_end)`
          so `w = u / f` years (`w == 1/f` on coupon dates).
        - If stub (`is_stub`): `w = DCF(settlement, accrual_end)`.
        Subsequent periods step by `1/f` (or actual stub DCF if the final period is a back stub),
        matching `t_k = w + (k - 1)/f`.
        If settlement is ex-coupon, the current period's coupon cash flow is excluded.
    """
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )
    if settlement_date >= bond.maturity_date:
        return (), False

    if bond.instrument_type == InstrumentType.ZERO_COUPON:
        cf0 = schedule.cashflows[0]
        t_mat = year_fraction_decimal(
            settlement_date,
            cf0.accrual_end,
            bond.day_count,
            end_of_month=bond.end_of_month,
        )
        return ((cf0, cf0.total_amount, t_mat),), False

    f_int = int(bond.frequency)
    f_dec = Decimal(f_int)
    one_over_f = DECIMAL_CONTEXT.divide(ONE, f_dec)

    current = active_period_for_settlement(schedule, settlement_date)
    if current is None:
        return (), False

    is_ex_coupon = (
        current.ex_coupon_date is not None and settlement_date >= current.ex_coupon_date
    )

    if current.is_stub:
        w = year_fraction_decimal(
            settlement_date,
            current.accrual_end,
            bond.day_count,
            ref_start=current.ref_start,
            ref_end=current.ref_end,
            frequency=f_int,
            end_of_month=bond.end_of_month,
        )
    else:
        full_dcf = current.accrual_fraction
        if full_dcf <= ZERO:
            raise ValidationError("Non-positive coupon accrual fraction encountered")
        is_thirty_360 = bond.day_count in (
            DayCountConvention.THIRTY_360_US,
            DayCountConvention.THIRTY_E_360,
        )
        dcf_start, dcf_end = (
            (current.accrual_start, settlement_date)
            if is_thirty_360
            else (settlement_date, current.accrual_end)
        )
        span_dcf = year_fraction_decimal(
            dcf_start,
            dcf_end,
            bond.day_count,
            ref_start=current.ref_start,
            ref_end=current.ref_end,
            frequency=f_int,
            end_of_month=bond.end_of_month,
        )
        rem_dcf = DECIMAL_CONTEXT.subtract(full_dcf, span_dcf) if is_thirty_360 else span_dcf
        u = DECIMAL_CONTEXT.divide(rem_dcf, full_dcf)
        w = DECIMAL_CONTEXT.divide(u, f_dec)

    result: list[tuple[CashFlow, Decimal, Decimal]] = []
    remaining = [cf for cf in schedule.cashflows if cf.period_index >= current.period_index]
    t_cur = w
    for idx, cf in enumerate(remaining):
        if idx > 0:
            if cf.is_stub:
                step = year_fraction_decimal(
                    cf.accrual_start,
                    cf.accrual_end,
                    bond.day_count,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    frequency=f_int,
                    end_of_month=bond.end_of_month,
                )
                t_cur = DECIMAL_CONTEXT.add(t_cur, step)
            else:
                t_cur = DECIMAL_CONTEXT.add(t_cur, one_over_f)

        eff_amt = cf.principal_amount if (idx == 0 and is_ex_coupon) else cf.total_amount
        result.append((cf, eff_amt, t_cur))

    return tuple(result), is_ex_coupon


def price_from_yield_components(
    flows_with_times: tuple[tuple[CashFlow, Decimal, Decimal], ...],
    yield_rate: Decimal,
    compounding_frequency: int,
) -> tuple[Decimal, Decimal, Decimal, tuple[DiscountedFlow, ...]]:
    """Compute exact unrounded `(dirty_price, dP_dy, d2P_dy2, discounted_flows)` at `yield_rate`.

    Street-convention periodic compounding with frequency `f`:
        P(y) = sum_k CF_k * (1 + y/f)^(-f * t_k)
        P'(y) = sum_k (-t_k) * CF_k * (1 + y/f)^(-f * t_k - 1)
        P''(y) = sum_k t_k * (t_k + 1/f) * CF_k * (1 + y/f)^(-f * t_k - 2)
    """
    f_dec = Decimal(compounding_frequency)
    one_over_f = DECIMAL_CONTEXT.divide(ONE, f_dec)
    base = DECIMAL_CONTEXT.add(ONE, DECIMAL_CONTEXT.divide(yield_rate, f_dec))
    if base <= ZERO:
        raise ValidationError(
            f"Yield {yield_rate} implies non-positive compounding base (1 + y/f = {base}) for frequency {compounding_frequency}"
        )

    inv_base = DECIMAL_CONTEXT.divide(ONE, base)
    inv_base_sq = DECIMAL_CONTEXT.multiply(inv_base, inv_base)

    dirty = ZERO
    dp_dy = ZERO
    d2p_dy2 = ZERO
    discounted: list[DiscountedFlow] = []

    for cf, amt, t_k in flows_with_times:
        exponent = DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(f_dec, t_k))
        df = DECIMAL_CONTEXT.power(base, exponent)
        pv = DECIMAL_CONTEXT.multiply(amt, df)

        dirty = DECIMAL_CONTEXT.add(dirty, pv)
        if amt != ZERO:
            dp_term = DECIMAL_CONTEXT.minus(
                DECIMAL_CONTEXT.multiply(t_k, DECIMAL_CONTEXT.multiply(pv, inv_base))
            )
            dp_dy = DECIMAL_CONTEXT.add(dp_dy, dp_term)
            d2p_term = DECIMAL_CONTEXT.multiply(
                DECIMAL_CONTEXT.multiply(t_k, DECIMAL_CONTEXT.add(t_k, one_over_f)),
                DECIMAL_CONTEXT.multiply(pv, inv_base_sq),
            )
            d2p_dy2 = DECIMAL_CONTEXT.add(d2p_dy2, d2p_term)

        discounted.append(
            DiscountedFlow(
                period_index=cf.period_index,
                payment_date=cf.payment_date,
                time_years=t_k,
                cash_amount=amt,
                present_value=pv,
            )
        )

    return dirty, dp_dy, d2p_dy2, tuple(discounted)


def price_bond_from_yield(
    bond: BondTermSheet,
    settlement_date: date,
    yield_rate: Decimal | int | str,
    *,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> PricingResult:
    """Price a bond deterministically from annual yield-to-maturity using exact Decimal math."""
    y_dec = to_decimal(yield_rate, "yield_rate")
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )

    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    comp_freq = effective_compounding_frequency(bond)

    if settlement_date >= bond.maturity_date:
        return PricingResult(
            bond_id=bond.bond_id,
            settlement_date=settlement_date,
            yield_rate=round_decimal(y_dec, rounding_policy.rate_quantizer),
            compounding_frequency=comp_freq,
            dirty_price=round_decimal(ZERO, rounding_policy.price_quantizer),
            clean_price=round_decimal(ZERO, rounding_policy.price_quantizer),
            accrued_interest=round_decimal(ZERO, rounding_policy.price_quantizer),
            dirty_price_exact=ZERO,
            clean_price_exact=ZERO,
            accrued_interest_exact=ZERO,
            is_matured=True,
            is_ex_coupon=False,
            discounted_flows=(),
        )

    accrued_exact, is_ex = calculate_accrued_interest(bond, sched, settlement_date)
    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    dirty_exact, _, _, discounted = price_from_yield_components(
        flows_with_times, y_dec, comp_freq
    )
    clean_exact = DECIMAL_CONTEXT.subtract(dirty_exact, accrued_exact)

    return PricingResult(
        bond_id=bond.bond_id,
        settlement_date=settlement_date,
        yield_rate=round_decimal(y_dec, rounding_policy.rate_quantizer),
        compounding_frequency=comp_freq,
        dirty_price=round_decimal(dirty_exact, rounding_policy.price_quantizer),
        clean_price=round_decimal(clean_exact, rounding_policy.price_quantizer),
        accrued_interest=round_decimal(accrued_exact, rounding_policy.price_quantizer),
        dirty_price_exact=dirty_exact,
        clean_price_exact=clean_exact,
        accrued_interest_exact=accrued_exact,
        is_matured=False,
        is_ex_coupon=is_ex,
        discounted_flows=discounted,
    )
