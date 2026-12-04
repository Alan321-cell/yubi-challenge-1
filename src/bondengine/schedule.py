"""Deterministic coupon schedule generation with stub, EOM, and ex-coupon support."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum

from bondengine.conventions.business_day import (
    BusinessDayConvention,
    adjust_business_day,
    shift_business_days,
)
from bondengine.conventions.calendars import (
    WEEKEND_ONLY,
    HolidayCalendar,
    validate_supported_date,
)
from bondengine.conventions.daycount import add_months, is_last_day_of_month
from bondengine.errors import ScheduleError, ValidationError


class Frequency(IntEnum):
    """Coupon payment frequency per year (0 denotes zero-coupon / bullet at maturity)."""

    ZERO = 0
    ANNUAL = 1
    SEMI_ANNUAL = 2
    QUARTERLY = 4
    MONTHLY = 12

    @classmethod
    def parse(cls, raw: str | int) -> Frequency:
        """Parse integer or canonical string frequency."""
        if isinstance(raw, int) and not isinstance(raw, bool):
            mapping = {0: cls.ZERO, 1: cls.ANNUAL, 2: cls.SEMI_ANNUAL, 4: cls.QUARTERLY, 12: cls.MONTHLY}
            if raw not in mapping:
                raise ValidationError(f"Unsupported payment frequency: {raw!r}")
            return mapping[raw]
        if isinstance(raw, str):
            norm = raw.strip().upper().replace("-", "_").replace(" ", "_")
            str_map = {
                "ZERO": cls.ZERO,
                "ZERO_COUPON": cls.ZERO,
                "AT_MATURITY": cls.ZERO,
                "ANNUAL": cls.ANNUAL,
                "SEMI_ANNUAL": cls.SEMI_ANNUAL,
                "SEMIANNUAL": cls.SEMI_ANNUAL,
                "QUARTERLY": cls.QUARTERLY,
                "MONTHLY": cls.MONTHLY,
            }
            if norm not in str_map:
                raise ValidationError(f"Unsupported payment frequency: {raw!r}")
            return str_map[norm]
        raise ValidationError(f"Unsupported payment frequency type: {raw!r}")

    @property
    def step_months(self) -> int:
        """Return months per regular coupon period (0 for ZERO)."""
        if self == Frequency.ZERO:
            return 0
        return 12 // int(self)


class StubDirection(StrEnum):
    """Direction for regular coupon schedule stepping."""

    BACKWARD = "BACKWARD"
    FORWARD = "FORWARD"


@dataclass(frozen=True)
class CouponPeriod:
    """Single accrual and payment period in a deterministic bond schedule."""

    index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    is_stub: bool
    ex_coupon_date: date | None = None


def _generate_backward_dates(
    start: date,
    end: date,
    step_months: int,
    end_of_month: bool,
) -> tuple[list[date], bool, date | None]:
    """Step backward from `end` to `start`, returning `(dates, is_front_stub, notional_prev)`."""
    dates_desc: list[date] = [end]
    k = 1
    while True:
        candidate = add_months(end, -k * step_months, end_of_month)
        if candidate <= start:
            is_stub = candidate < start
            notional_prev = candidate if is_stub else None
            dates_desc.append(start)
            break
        dates_desc.append(candidate)
        k += 1
    dates_desc.reverse()
    return dates_desc, is_stub, notional_prev


def _generate_forward_dates(
    start: date,
    end: date,
    step_months: int,
    end_of_month: bool,
) -> tuple[list[date], bool, date | None]:
    """Step forward from `start` to `end`, returning `(dates, is_back_stub, notional_next)`."""
    dates_asc: list[date] = [start]
    k = 1
    while True:
        candidate = add_months(start, k * step_months, end_of_month)
        if candidate >= end:
            is_stub = candidate > end
            notional_next = candidate if is_stub else None
            dates_asc.append(end)
            break
        dates_asc.append(candidate)
        k += 1
    return dates_asc, is_stub, notional_next


def generate_schedule(
    issue_date: date,
    maturity_date: date,
    frequency: Frequency,
    *,
    first_coupon_date: date | None = None,
    penultimate_coupon_date: date | None = None,
    direction: StubDirection = StubDirection.BACKWARD,
    end_of_month: bool = False,
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    ex_coupon_days: int = 0,
    adjust_accrual_dates: bool = False,
) -> tuple[CouponPeriod, ...]:
    """Generate a deterministic tuple of CouponPeriod objects for a bond term sheet.

    Supports backward/forward roll generation, explicit short/long front stubs
    (`first_coupon_date`), explicit short/long back stubs (`penultimate_coupon_date`),
    end-of-month (EOM) preservation, holiday calendars, and optional ex-coupon dates.
    """
    validate_supported_date(issue_date, "issue_date")
    validate_supported_date(maturity_date, "maturity_date")
    if maturity_date <= issue_date:
        raise ScheduleError(
            f"maturity_date ({maturity_date}) must be strictly after issue_date ({issue_date})"
        )
    if ex_coupon_days < 0:
        raise ValidationError(f"ex_coupon_days must be >= 0, got {ex_coupon_days}")

    if first_coupon_date is not None:
        validate_supported_date(first_coupon_date, "first_coupon_date")
        if not (issue_date < first_coupon_date <= maturity_date):
            raise ScheduleError(
                f"first_coupon_date ({first_coupon_date}) must lie in ({issue_date}, {maturity_date}]"
            )
    if penultimate_coupon_date is not None:
        validate_supported_date(penultimate_coupon_date, "penultimate_coupon_date")
        if not (issue_date <= penultimate_coupon_date < maturity_date):
            raise ScheduleError(
                f"penultimate_coupon_date ({penultimate_coupon_date}) must lie in [{issue_date}, {maturity_date})"
            )
    if first_coupon_date is not None and penultimate_coupon_date is not None and first_coupon_date > penultimate_coupon_date:
        raise ScheduleError(
            f"first_coupon_date ({first_coupon_date}) cannot follow penultimate_coupon_date ({penultimate_coupon_date})"
        )

    if frequency == Frequency.ZERO:
        pay_dt = adjust_business_day(maturity_date, business_day_convention, calendar)
        return (
            CouponPeriod(
                index=0,
                accrual_start=issue_date,
                accrual_end=maturity_date,
                payment_date=pay_dt,
                ref_start=issue_date,
                ref_end=maturity_date,
                is_stub=False,
                ex_coupon_date=None,
            ),
        )

    step = frequency.step_months

    # Determine effective EOM preservation: only apply EOM roll if enabled AND anchor is month-end.
    anchor = issue_date if direction == StubDirection.FORWARD else maturity_date
    if penultimate_coupon_date is not None and direction == StubDirection.BACKWARD:
        anchor = penultimate_coupon_date
    if first_coupon_date is not None and direction == StubDirection.FORWARD:
        anchor = first_coupon_date
    effective_eom = end_of_month and is_last_day_of_month(anchor)

    # Assemble strictly increasing unadjusted boundary dates and preserve anchor-grid
    # alignment so non-EOM 29th/30th dates clamped in February are not misflagged as stubs.
    front_stub = False
    front_ref: tuple[date, date] | None = None
    back_stub = False
    back_ref: tuple[date, date] | None = None

    if first_coupon_date is not None and penultimate_coupon_date is not None:
        if first_coupon_date == penultimate_coupon_date:
            mid = [first_coupon_date]
            mid_misaligned = False
        else:
            mid, mid_misaligned, _ = (
                _generate_backward_dates(first_coupon_date, penultimate_coupon_date, step, effective_eom)
                if direction == StubDirection.BACKWARD
                else _generate_forward_dates(first_coupon_date, penultimate_coupon_date, step, effective_eom)
            )
        unadj = [issue_date, *mid, maturity_date]
        expected_prev = (
            add_months(penultimate_coupon_date, -len(mid) * step, effective_eom)
            if direction == StubDirection.BACKWARD and not mid_misaligned
            else add_months(first_coupon_date, -step, effective_eom)
        )
        expected_next = (
            add_months(first_coupon_date, len(mid) * step, effective_eom)
            if direction == StubDirection.FORWARD and not mid_misaligned
            else add_months(penultimate_coupon_date, step, effective_eom)
        )
        if issue_date != expected_prev:
            front_stub = True
            front_ref = (expected_prev, first_coupon_date)
        if maturity_date != expected_next:
            back_stub = True
            back_ref = (penultimate_coupon_date, expected_next)
    elif first_coupon_date is not None:
        if first_coupon_date == maturity_date:
            unadj = [issue_date, maturity_date]
            expected_prev = add_months(maturity_date, -step, effective_eom)
            if issue_date != expected_prev:
                front_stub = True
                front_ref = (expected_prev, maturity_date)
        else:
            tail, tail_misaligned, tail_ref = (
                _generate_backward_dates(first_coupon_date, maturity_date, step, effective_eom)
                if direction == StubDirection.BACKWARD
                else _generate_forward_dates(first_coupon_date, maturity_date, step, effective_eom)
            )
            unadj = [issue_date, *tail]
            expected_prev = (
                add_months(maturity_date, -len(tail) * step, effective_eom)
                if direction == StubDirection.BACKWARD and not tail_misaligned
                else add_months(first_coupon_date, -step, effective_eom)
            )
            if issue_date != expected_prev:
                front_stub = True
                front_ref = (expected_prev, first_coupon_date)
            if direction == StubDirection.FORWARD and tail_misaligned:
                assert tail_ref is not None
                back_stub = True
                back_ref = (unadj[-2], tail_ref)
    elif penultimate_coupon_date is not None:
        if penultimate_coupon_date == issue_date:
            unadj = [issue_date, maturity_date]
            expected_next = add_months(issue_date, step, effective_eom)
            if maturity_date != expected_next:
                back_stub = True
                back_ref = (issue_date, expected_next)
        else:
            head, head_misaligned, head_ref = (
                _generate_backward_dates(issue_date, penultimate_coupon_date, step, effective_eom)
                if direction == StubDirection.BACKWARD
                else _generate_forward_dates(issue_date, penultimate_coupon_date, step, effective_eom)
            )
            unadj = [*head, maturity_date]
            expected_next = (
                add_months(issue_date, len(head) * step, effective_eom)
                if direction == StubDirection.FORWARD and not head_misaligned
                else add_months(penultimate_coupon_date, step, effective_eom)
            )
            if maturity_date != expected_next:
                back_stub = True
                back_ref = (penultimate_coupon_date, expected_next)
            if direction == StubDirection.BACKWARD and head_misaligned:
                assert head_ref is not None
                front_stub = True
                front_ref = (head_ref, unadj[1])
    else:
        unadj, misaligned, boundary_ref = (
            _generate_backward_dates(issue_date, maturity_date, step, effective_eom)
            if direction == StubDirection.BACKWARD
            else _generate_forward_dates(issue_date, maturity_date, step, effective_eom)
        )
        if misaligned:
            assert boundary_ref is not None
            if direction == StubDirection.BACKWARD:
                front_stub = True
                front_ref = (boundary_ref, unadj[1])
            else:
                back_stub = True
                back_ref = (unadj[-2], boundary_ref)

    # Deduplicate defensive guard while validating strict monotonic ordering.
    cleaned: list[date] = [unadj[0]]
    for dt in unadj[1:]:
        if dt <= cleaned[-1]:
            raise ScheduleError(f"Non-increasing schedule date encountered: {dt} after {cleaned[-1]}")
        cleaned.append(dt)

    periods: list[CouponPeriod] = []
    n_periods = len(cleaned) - 1
    for i in range(n_periods):
        raw_start = cleaned[i]
        raw_end = cleaned[i + 1]

        acc_start = (
            adjust_business_day(raw_start, business_day_convention, calendar)
            if adjust_accrual_dates and i > 0
            else raw_start
        )
        acc_end = (
            adjust_business_day(raw_end, business_day_convention, calendar)
            if adjust_accrual_dates
            else raw_end
        )
        pay_dt = adjust_business_day(raw_end, business_day_convention, calendar)

        if i == 0 and front_stub:
            assert front_ref is not None
            is_stub = True
            ref_start, ref_end = front_ref
        elif i == n_periods - 1 and back_stub:
            assert back_ref is not None
            is_stub = True
            ref_start, ref_end = back_ref
        else:
            is_stub = False
            ref_start = acc_start
            ref_end = acc_end

        ex_dt = (
            shift_business_days(pay_dt, -ex_coupon_days, calendar)
            if ex_coupon_days > 0
            else None
        )

        periods.append(
            CouponPeriod(
                index=i,
                accrual_start=acc_start,
                accrual_end=acc_end,
                payment_date=pay_dt,
                ref_start=ref_start,
                ref_end=ref_end,
                is_stub=is_stub,
                ex_coupon_date=ex_dt,
            )
        )

    return tuple(periods)
