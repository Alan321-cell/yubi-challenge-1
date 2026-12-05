"""Regression and property tests for regular-period 30/360 additivity."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine.cashflows import (
    active_period_for_settlement,
    build_cashflows,
    calculate_accrued_interest,
)
from bondengine.config import DECIMAL_CONTEXT
from bondengine.conventions.calendars import HolidayCalendar
from bondengine.conventions.daycount import DayCountConvention
from bondengine.instruments import BondTermSheet
from bondengine.pricing import compute_remaining_flows_and_times
from bondengine.schedule import Frequency

NO_HOLIDAY_CAL = HolidayCalendar(name="NONE", holidays=frozenset(), weekend_days=frozenset())
TOL = Decimal("1e-30")


def _assert_accrued_plus_remaining_equals_period(
    bond: BondTermSheet,
    settlement_date: date,
) -> tuple[Decimal, Decimal, Decimal]:
    """Assert `accrued_dcf + remaining_dcf == period_dcf` on an active regular coupon period."""
    schedule = build_cashflows(bond, calendar=NO_HOLIDAY_CAL)
    period_cf = active_period_for_settlement(schedule, settlement_date)
    assert period_cf is not None
    assert not period_cf.is_stub

    accrued_amt, is_ex = calculate_accrued_interest(bond, schedule, settlement_date)
    assert not is_ex

    flows_with_times, is_ex_flow = compute_remaining_flows_and_times(
        bond, schedule, settlement_date
    )
    assert not is_ex_flow
    assert len(flows_with_times) >= 1

    w = flows_with_times[0][2]
    f_dec = Decimal(int(bond.frequency))
    period_dcf = period_cf.accrual_fraction

    coupon_base = DECIMAL_CONTEXT.multiply(period_cf.outstanding_principal, bond.coupon_rate)
    accrued_dcf = DECIMAL_CONTEXT.divide(accrued_amt, coupon_base)
    remaining_dcf = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(w, f_dec), period_dcf)

    assert abs(DECIMAL_CONTEXT.add(accrued_dcf, remaining_dcf) - period_dcf) < TOL
    period_sum = DECIMAL_CONTEXT.add(
        DECIMAL_CONTEXT.divide(accrued_dcf, period_dcf),
        DECIMAL_CONTEXT.multiply(w, f_dec),
    )
    assert abs(period_sum - Decimal("1")) < TOL
    return accrued_dcf, remaining_dcf, period_dcf


@pytest.mark.parametrize(
    ("issue_date", "maturity_date", "settlement_date", "frequency"),
    [
        (date(2020, 8, 26), date(2037, 8, 26), date(2032, 10, 31), Frequency.QUARTERLY),
        (date(2023, 8, 3), date(2024, 8, 3), date(2024, 2, 29), Frequency.SEMI_ANNUAL),
        (date(2034, 11, 22), date(2035, 11, 22), date(2035, 8, 31), Frequency.ANNUAL),
    ],
)
def test_thirty_360_us_diagnostic_cases_additivity(
    issue_date: date,
    maturity_date: date,
    settlement_date: date,
    frequency: Frequency,
) -> None:
    """Verify the three 30/360 US QuantLib mismatch cases preserve period additivity."""
    bond = BondTermSheet(
        bond_id="ADDITIVITY-CASE",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.08"),
        issue_date=issue_date,
        maturity_date=maturity_date,
        frequency=frequency,
        day_count=DayCountConvention.THIRTY_360_US,
        business_day_convention="UNADJUSTED",
        calendar_name="NONE",
        end_of_month=False,
    )
    _assert_accrued_plus_remaining_equals_period(bond, settlement_date)


@given(
    day_count=st.sampled_from(
        [DayCountConvention.THIRTY_360_US, DayCountConvention.THIRTY_E_360]
    ),
    frequency=st.sampled_from(
        [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY]
    ),
    issue_year=st.integers(min_value=2015, max_value=2030),
    issue_month=st.integers(min_value=1, max_value=12),
    day_seed=st.integers(min_value=1, max_value=31),
    years=st.integers(min_value=1, max_value=10),
    end_of_month=st.booleans(),
    data=st.data(),
)
@settings(max_examples=120)
def test_property_thirty_360_regular_period_additivity(
    day_count: DayCountConvention,
    frequency: Frequency,
    issue_year: int,
    issue_month: int,
    day_seed: int,
    years: int,
    end_of_month: bool,
    data: st.DataObject,
) -> None:
    """Over random settlement dates, regular 30/360 US and 30E/360 satisfy accrued + remaining == period."""
    issue_last = calendar.monthrange(issue_year, issue_month)[1]
    if end_of_month and day_seed > 28:
        issue_day = issue_last
        mat_day = calendar.monthrange(issue_year + years, issue_month)[1]
    else:
        issue_day = min(day_seed, 28)
        mat_day = issue_day

    issue_date = date(issue_year, issue_month, issue_day)
    maturity_date = date(issue_year + years, issue_month, mat_day)
    settlement_date = data.draw(
        st.dates(min_value=issue_date, max_value=maturity_date - timedelta(days=1))
    )

    bond = BondTermSheet(
        bond_id="PROP-30-360",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.075"),
        issue_date=issue_date,
        maturity_date=maturity_date,
        frequency=frequency,
        day_count=day_count,
        business_day_convention="UNADJUSTED",
        calendar_name="NONE",
        end_of_month=end_of_month,
    )
    _assert_accrued_plus_remaining_equals_period(bond, settlement_date)
