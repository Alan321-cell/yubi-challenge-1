"""Tests for calendars, business-day adjustments, and deterministic schedule generation."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from bondengine.conventions import (
    WEEKEND_ONLY,
    BusinessDayConvention,
    CalendarRegistry,
    HolidayCalendar,
    adjust_business_day,
    shift_business_days,
)
from bondengine.errors import ScheduleError, UnknownConventionError, ValidationError
from bondengine.schedule import Frequency, StubDirection, generate_schedule

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_data_driven_calendars_and_business_day_conventions() -> None:
    """Load India RBI and US SIFMA calendars from data/ and verify all BDC rolls."""
    registry = CalendarRegistry.from_directory(DATA_DIR)
    in_cal = registry.get("IN_RBI")
    us_cal = registry.get("US_SIFMA")

    assert not in_cal.is_business_day(date(2025, 8, 15))  # Independence Day (Friday)
    assert not us_cal.is_business_day(date(2025, 7, 4))   # July 4th (Friday)

    # Weekend + holiday chain: 2025-11-01 is Saturday, 2025-11-02 Sunday -> Monday Nov 3
    sat = date(2025, 11, 1)
    assert adjust_business_day(sat, BusinessDayConvention.UNADJUSTED, WEEKEND_ONLY) == sat
    assert adjust_business_day(sat, BusinessDayConvention.FOLLOWING, WEEKEND_ONLY) == date(2025, 11, 3)
    assert adjust_business_day(sat, BusinessDayConvention.PRECEDING, WEEKEND_ONLY) == date(2025, 10, 31)
    assert adjust_business_day(sat, BusinessDayConvention.MODIFIED_FOLLOWING, WEEKEND_ONLY) == date(2025, 11, 3)

    # Month-end Saturday/Sunday: 2025-05-31 is Saturday -> FOLLOWING is June 2, MOD_FOLLOWING rolls back to May 30
    may_31 = date(2025, 5, 31)
    assert adjust_business_day(may_31, BusinessDayConvention.FOLLOWING, WEEKEND_ONLY) == date(2025, 6, 2)
    assert adjust_business_day(may_31, BusinessDayConvention.MODIFIED_FOLLOWING, WEEKEND_ONLY) == date(2025, 5, 30)

    # Holiday on month-end Friday: 2024-03-29 is Good Friday (IN_RBI & US_SIFMA); Sat 30, Sun 31 -> Apr 1
    # On US_SIFMA, Apr 1 2024 is a business day (crosses month!), so MOD_FOLLOWING rolls back to Thu Mar 28.
    good_fri = date(2024, 3, 29)
    assert adjust_business_day(good_fri, BusinessDayConvention.MODIFIED_FOLLOWING, us_cal) == date(2024, 3, 29 - 1)
    assert adjust_business_day(good_fri, BusinessDayConvention.FOLLOWING, us_cal) == date(2024, 4, 1)

    with pytest.raises(UnknownConventionError):
        registry.get("NON_EXISTENT")
    with pytest.raises(UnknownConventionError):
        BusinessDayConvention.parse("INVALID_BDC")


def test_shift_business_days_across_holidays() -> None:
    """T+2 settlement shifts skip weekends and holidays from data/."""
    registry = CalendarRegistry.from_directory(DATA_DIR)
    us_cal = registry.get("US_SIFMA")
    # 2025-07-03 + 2 business days skips Jul 4 (Fri), Jul 5 (Sat), Jul 6 (Sun) -> Jul 8 (Tue)
    assert shift_business_days(date(2025, 7, 3), 2, us_cal) == date(2025, 7, 8)
    assert shift_business_days(date(2025, 7, 8), -2, us_cal) == date(2025, 7, 3)


def test_eom_schedule_across_leap_feb_and_31st() -> None:
    """EOM rule preserves month-end dates across Feb 28/29 and 30/31-day months."""
    sched = generate_schedule(
        issue_date=date(2024, 2, 29),
        maturity_date=date(2026, 2, 28),
        frequency=Frequency.SEMI_ANNUAL,
        end_of_month=True,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    ends = [p.accrual_end for p in sched]
    assert ends == [
        date(2024, 8, 31),
        date(2025, 2, 28),
        date(2025, 8, 31),
        date(2026, 2, 28),
    ]
    assert all(not p.is_stub for p in sched)


def test_schedule_short_and_long_stubs_and_ex_coupon() -> None:
    """Verify backward short front stub, forward short back stub, explicit long stubs, and ex-coupon."""
    # Backward short front stub: 2024-03-01 to 2025-07-15 semi-annual -> 2024-03-01..2024-07-15..2025-01-15..2025-07-15
    short_front = generate_schedule(
        issue_date=date(2024, 3, 1),
        maturity_date=date(2025, 7, 15),
        frequency=Frequency.SEMI_ANNUAL,
        direction=StubDirection.BACKWARD,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        ex_coupon_days=5,
    )
    assert len(short_front) == 3
    assert short_front[0].is_stub is True
    assert short_front[0].accrual_start == date(2024, 3, 1)
    assert short_front[0].accrual_end == date(2024, 7, 15)
    assert short_front[0].ref_start == date(2024, 1, 15)
    assert short_front[0].ref_end == date(2024, 7, 15)
    assert short_front[0].ex_coupon_date is not None
    assert short_front[0].ex_coupon_date < short_front[0].payment_date

    # Explicit long front stub: 2024-01-15 -> first coupon 2024-10-15 -> maturity 2025-10-15
    long_front = generate_schedule(
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 10, 15),
        frequency=Frequency.SEMI_ANNUAL,
        first_coupon_date=date(2024, 10, 15),
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    assert [p.accrual_end for p in long_front] == [
        date(2024, 10, 15),
        date(2025, 4, 15),
        date(2025, 10, 15),
    ]
    assert long_front[0].is_stub is True

    # Forward short back stub
    short_back = generate_schedule(
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 3, 1),
        frequency=Frequency.SEMI_ANNUAL,
        direction=StubDirection.FORWARD,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    assert [p.accrual_end for p in short_back] == [
        date(2024, 7, 15),
        date(2025, 1, 15),
        date(2025, 3, 1),
    ]
    assert short_back[-1].is_stub is True


def test_zero_coupon_and_invalid_schedule_inputs() -> None:
    """Zero-coupon has one period; invalid dates/calendars raise typed exceptions."""
    zc = generate_schedule(
        issue_date=date(2025, 1, 10),
        maturity_date=date(2030, 1, 10),
        frequency=Frequency.ZERO,
    )
    assert len(zc) == 1
    assert zc[0].accrual_start == date(2025, 1, 10)
    assert zc[0].accrual_end == date(2030, 1, 10)

    with pytest.raises(ScheduleError):
        generate_schedule(date(2025, 5, 1), date(2025, 5, 1), Frequency.ANNUAL)
    with pytest.raises(ValidationError):
        generate_schedule(date(1899, 1, 1), date(2025, 5, 1), Frequency.ANNUAL)
    with pytest.raises(ValidationError):
        HolidayCalendar(name="", holidays=frozenset())


def test_frequency_parse_and_back_stub_combinations() -> None:
    """Verify Frequency.parse aliases, explicit back stubs, and adjusted accrual schedules."""
    assert Frequency.parse("semi-annual") == Frequency.SEMI_ANNUAL
    assert Frequency.parse(4) == Frequency.QUARTERLY
    assert Frequency.parse("zero_coupon") == Frequency.ZERO

    with pytest.raises(ValidationError):
        Frequency.parse(3)
    with pytest.raises(ValidationError):
        Frequency.parse("biweekly")

    # Explicit penultimate coupon date (short back stub) + adjust_accrual_dates=True
    sched = generate_schedule(
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 4, 1),
        frequency=Frequency.SEMI_ANNUAL,
        first_coupon_date=date(2024, 7, 15),
        penultimate_coupon_date=date(2025, 1, 15),
        business_day_convention=BusinessDayConvention.MODIFIED_FOLLOWING,
        adjust_accrual_dates=True,
    )
    assert len(sched) == 3
    assert sched[-1].is_stub is True
    assert sched[-1].accrual_end == date(2025, 4, 1)

    # Only penultimate_coupon_date
    back_only = generate_schedule(
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 3, 10),
        frequency=Frequency.SEMI_ANNUAL,
        penultimate_coupon_date=date(2025, 1, 15),
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    assert [p.accrual_end for p in back_only] == [
        date(2024, 7, 15),
        date(2025, 1, 15),
        date(2025, 3, 10),
    ]
    assert back_only[-1].is_stub is True
