"""Cash-flow projection and exact Decimal accrued-interest engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondengine.config import DECIMAL_CONTEXT, HUNDRED, ZERO
from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar, validate_supported_date
from bondengine.conventions.daycount import year_fraction_decimal
from bondengine.errors import ScheduleError, ValidationError
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.schedule import CouponPeriod, generate_schedule


@dataclass(frozen=True)
class CashFlow:
    """Single scheduled coupon and/or principal cash flow."""

    period_index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    accrual_fraction: Decimal
    coupon_amount: Decimal
    principal_amount: Decimal
    total_amount: Decimal
    outstanding_principal: Decimal
    is_stub: bool
    ex_coupon_date: date | None = None


@dataclass(frozen=True)
class CashFlowSchedule:
    """Complete projected cash-flow schedule generated from a BondTermSheet."""

    bond_id: str
    schedule_periods: tuple[CouponPeriod, ...]
    cashflows: tuple[CashFlow, ...]
    total_coupons: Decimal
    total_principal: Decimal


def build_cashflows(
    bond: BondTermSheet,
    calendar: HolidayCalendar = WEEKEND_ONLY,
) -> CashFlowSchedule:
    """Generate the full deterministic cash-flow schedule from `bond` and `calendar`."""
    periods = generate_schedule(
        issue_date=bond.issue_date,
        maturity_date=bond.maturity_date,
        frequency=bond.frequency,
        first_coupon_date=bond.first_coupon_date,
        penultimate_coupon_date=bond.penultimate_coupon_date,
        direction=bond.stub_direction,
        end_of_month=bond.end_of_month,
        business_day_convention=bond.business_day_convention,
        calendar=calendar,
        ex_coupon_days=bond.ex_coupon_days,
    )

    if bond.instrument_type == InstrumentType.ZERO_COUPON:
        p0 = periods[0]
        redemption_amt = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.multiply(bond.face_value, bond.redemption_pct),
            HUNDRED,
        )
        cf = CashFlow(
            period_index=0,
            accrual_start=p0.accrual_start,
            accrual_end=p0.accrual_end,
            payment_date=p0.payment_date,
            ref_start=p0.ref_start,
            ref_end=p0.ref_end,
            accrual_fraction=ZERO,
            coupon_amount=ZERO,
            principal_amount=redemption_amt,
            total_amount=redemption_amt,
            outstanding_principal=bond.face_value,
            is_stub=False,
            ex_coupon_date=None,
        )
        return CashFlowSchedule(
            bond_id=bond.bond_id,
            schedule_periods=periods,
            cashflows=(cf,),
            total_coupons=ZERO,
            total_principal=redemption_amt,
        )

    # Map amortization principal payments onto matching coupon periods (by unadjusted end or payment date).
    amort_by_period: dict[int, Decimal] = {}
    if bond.instrument_type == InstrumentType.AMORTIZING:
        used_indices: set[int] = set()
        for step in bond.amortization_schedule:
            matched_idx: int | None = None
            for p in periods:
                if step.payment_date in (p.accrual_end, p.payment_date):
                    matched_idx = p.index
                    break
            if matched_idx is None:
                raise ScheduleError(
                    f"Bond {bond.bond_id}: amortization date {step.payment_date} does not align with any coupon period end/payment date"
                )
            if matched_idx in used_indices:
                raise ScheduleError(
                    f"Bond {bond.bond_id}: multiple amortization steps mapped to period {matched_idx}"
                )
            used_indices.add(matched_idx)
            amort_by_period[matched_idx] = step.principal_amount

    outstanding = bond.face_value
    flows: list[CashFlow] = []
    total_coupons = ZERO
    total_principal = ZERO
    last_index = len(periods) - 1
    freq_dec = Decimal(int(bond.frequency))

    for p in periods:
        dcf = year_fraction_decimal(
            p.accrual_start,
            p.accrual_end,
            bond.day_count,
            ref_start=p.ref_start,
            ref_end=p.ref_end,
            frequency=int(bond.frequency),
            end_of_month=bond.end_of_month,
        )
        # Regular periods pay contractual fixed coupon outstanding * c / f regardless of
        # calendar/EOM DCF variance; only stub periods and accrued interest prorate via DCF.
        if p.is_stub:
            coupon_amt = DECIMAL_CONTEXT.multiply(
                DECIMAL_CONTEXT.multiply(outstanding, bond.coupon_rate),
                dcf,
            )
        else:
            coupon_amt = DECIMAL_CONTEXT.divide(
                DECIMAL_CONTEXT.multiply(outstanding, bond.coupon_rate),
                freq_dec,
            )
        if bond.instrument_type == InstrumentType.AMORTIZING:
            principal_amt = amort_by_period.get(p.index, ZERO)
        else:
            principal_amt = (
                DECIMAL_CONTEXT.divide(
                    DECIMAL_CONTEXT.multiply(bond.face_value, bond.redemption_pct),
                    HUNDRED,
                )
                if p.index == last_index
                else ZERO
            )
        total_amt = DECIMAL_CONTEXT.add(coupon_amt, principal_amt)
        flows.append(
            CashFlow(
                period_index=p.index,
                accrual_start=p.accrual_start,
                accrual_end=p.accrual_end,
                payment_date=p.payment_date,
                ref_start=p.ref_start,
                ref_end=p.ref_end,
                accrual_fraction=dcf,
                coupon_amount=coupon_amt,
                principal_amount=principal_amt,
                total_amount=total_amt,
                outstanding_principal=outstanding,
                is_stub=p.is_stub,
                ex_coupon_date=p.ex_coupon_date,
            )
        )
        total_coupons = DECIMAL_CONTEXT.add(total_coupons, coupon_amt)
        total_principal = DECIMAL_CONTEXT.add(total_principal, principal_amt)
        outstanding = DECIMAL_CONTEXT.subtract(outstanding, principal_amt)

    return CashFlowSchedule(
        bond_id=bond.bond_id,
        schedule_periods=periods,
        cashflows=tuple(flows),
        total_coupons=total_coupons,
        total_principal=total_principal,
    )


def active_period_for_settlement(
    schedule: CashFlowSchedule,
    settlement_date: date,
) -> CashFlow | None:
    """Return the CashFlow period containing `settlement_date`, or None if matured."""
    for cf in schedule.cashflows:
        if cf.accrual_start <= settlement_date < cf.accrual_end:
            return cf
    return None


def calculate_accrued_interest(
    bond: BondTermSheet,
    schedule: CashFlowSchedule,
    settlement_date: date,
) -> tuple[Decimal, bool]:
    """Compute exact unrounded accrued interest at `settlement_date` and ex-coupon status.

    Formula:
        Cum-coupon: Face_outstanding * coupon_rate * DCF(period_start, settlement)
        Ex-coupon:  -Face_outstanding * coupon_rate * DCF(settlement, period_end)
    Returns `(ZERO, False)` on coupon dates (except when coupon date is ex-coupon, which
    cannot happen as `ex_coupon_days >= 0` precedes `payment_date`), on zero-coupon bonds,
    or on/after maturity.
    """
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )
    if settlement_date >= bond.maturity_date:
        return ZERO, False
    if bond.instrument_type == InstrumentType.ZERO_COUPON or bond.coupon_rate == ZERO:
        return ZERO, False

    current = active_period_for_settlement(schedule, settlement_date)
    if current is None:
        return ZERO, False

    is_ex_coupon = (
        current.ex_coupon_date is not None and settlement_date >= current.ex_coupon_date
    )

    if is_ex_coupon:
        rem_dcf = year_fraction_decimal(
            settlement_date,
            current.accrual_end,
            bond.day_count,
            ref_start=current.ref_start,
            ref_end=current.ref_end,
            frequency=int(bond.frequency),
            end_of_month=bond.end_of_month,
        )
        accrued = DECIMAL_CONTEXT.minus(
            DECIMAL_CONTEXT.multiply(
                DECIMAL_CONTEXT.multiply(current.outstanding_principal, bond.coupon_rate),
                rem_dcf,
            )
        )
        return accrued, True

    if settlement_date == current.accrual_start:
        return ZERO, False

    acc_dcf = year_fraction_decimal(
        current.accrual_start,
        settlement_date,
        bond.day_count,
        ref_start=current.ref_start,
        ref_end=current.ref_end,
        frequency=int(bond.frequency),
        end_of_month=bond.end_of_month,
    )
    accrued = DECIMAL_CONTEXT.multiply(
        DECIMAL_CONTEXT.multiply(current.outstanding_principal, bond.coupon_rate),
        acc_dcf,
    )
    return accrued, False
