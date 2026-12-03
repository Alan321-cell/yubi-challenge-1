"""Unit and property-based tests for exact rational day-count conventions (F8, F10)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondengine.conventions.daycount import (
    DayCountConvention,
    is_leap_year,
    year_fraction_decimal,
    year_fraction_exact,
)
from bondengine.errors import UnknownConventionError, ValidationError


def test_century_leap_year_rules() -> None:
    """Gregorian century rules: 1900 is non-leap, 2000 and 2024/2028 are leap."""
    assert not is_leap_year(1900)
    assert is_leap_year(2000)
    assert is_leap_year(2024)
    assert is_leap_year(2028)
    assert not is_leap_year(2025)


def test_thirty_360_us_end_of_february_and_31st_rules() -> None:
    """Verify SIA / 30/360 US Feb EOM and 31st-of-month edge cases."""
    conv = DayCountConvention.THIRTY_360_US
    # Leap EOM Feb 29 -> Mar 31: d1=29->30, d2=31->30 => 30 days
    assert year_fraction_exact(date(2024, 2, 29), date(2024, 3, 31), conv) == Fraction(30, 360)
    # Non-EOM Feb 28 in leap year 2024 -> Mar 31: d1=28, d2=31 => 33 days
    assert year_fraction_exact(date(2024, 2, 28), date(2024, 3, 31), conv) == Fraction(33, 360)
    # Non-leap EOM Feb 28, 2023 -> Mar 31: d1=28->30, d2=31->30 => 30 days
    assert year_fraction_exact(date(2023, 2, 28), date(2023, 3, 31), conv) == Fraction(30, 360)
    # Both EOM Feb across leap boundary -> exact 1.0 year
    assert year_fraction_exact(date(2024, 2, 29), date(2025, 2, 28), conv) == Fraction(1, 1)
    assert year_fraction_exact(date(2023, 2, 28), date(2024, 2, 29), conv) == Fraction(1, 1)
    # 31st -> 31st with d1=31, d2=31 => d1=30, d2=30 => 30 days
    assert year_fraction_exact(date(2025, 1, 31), date(2025, 3, 31), conv) == Fraction(60, 360)
    # d1=30, d2=31 => d2=30 => 30 days
    assert year_fraction_exact(date(2025, 4, 30), date(2025, 5, 31), conv) == Fraction(30, 360)
    # d1=29 (non-Feb), d2=31 => d2 stays 31 => 32 days
    assert year_fraction_exact(date(2025, 4, 29), date(2025, 5, 31), conv) == Fraction(32, 360)


def test_thirty_e_360_eurobond_rules() -> None:
    """Verify 30E/360 does not apply Feb EOM rules and caps 31->30 independently."""
    conv = DayCountConvention.THIRTY_E_360
    assert year_fraction_exact(date(2024, 2, 29), date(2024, 3, 31), conv) == Fraction(31, 360)
    assert year_fraction_exact(date(2025, 4, 29), date(2025, 5, 31), conv) == Fraction(31, 360)
    assert year_fraction_exact(date(2025, 1, 31), date(2025, 2, 28), conv) == Fraction(28, 360)


def test_act_360_and_act_365f() -> None:
    """Verify ACT/360 and ACT/365F exact fractions across leap and non-leap years."""
    assert year_fraction_exact(date(2024, 1, 1), date(2025, 1, 1), DayCountConvention.ACT_360) == Fraction(366, 360)
    assert year_fraction_exact(date(2024, 1, 1), date(2025, 1, 1), DayCountConvention.ACT_365F) == Fraction(366, 365)
    assert year_fraction_exact(date(2025, 1, 1), date(2026, 1, 1), DayCountConvention.ACT_365F) == Fraction(1, 1)


def test_act_act_isda_year_boundary_splits() -> None:
    """Verify ACT/ACT ISDA splits spans across leap (366) and non-leap (365) years."""
    conv = DayCountConvention.ACT_ACT_ISDA
    # 2023-12-30 to 2024-01-02: 2 days in 2023 (365) + 1 day in 2024 (366)
    expected = Fraction(2, 365) + Fraction(1, 366)
    assert year_fraction_exact(date(2023, 12, 30), date(2024, 1, 2), conv) == expected
    # Full 2-year span covering leap and non-leap year equals exact 2.0
    assert year_fraction_exact(date(2023, 1, 1), date(2025, 1, 1), conv) == Fraction(2, 1)
    # Century 1900 non-leap vs 2000 leap
    assert year_fraction_exact(date(1900, 1, 1), date(1901, 1, 1), conv) == Fraction(1, 1)
    assert year_fraction_exact(date(2000, 1, 1), date(2001, 1, 1), conv) == Fraction(1, 1)
    assert year_fraction_exact(date(1900, 1, 1), date(1900, 7, 1), conv) == Fraction(181, 365)
    assert year_fraction_exact(date(2000, 1, 1), date(2000, 7, 1), conv) == Fraction(182, 366)


def test_act_act_icma_regular_and_stubs() -> None:
    """Verify ACT/ACT ICMA within single reference period and across long stubs."""
    conv = DayCountConvention.ACT_ACT_ICMA
    # Regular semi-annual period 2024-01-15 to 2024-07-15 (182 days) -> exact 1/2
    assert year_fraction_exact(
        date(2024, 1, 15),
        date(2024, 7, 15),
        conv,
        ref_start=date(2024, 1, 15),
        ref_end=date(2024, 7, 15),
        frequency=2,
    ) == Fraction(1, 2)

    # Accrued 60 days into a 182-day semi-annual period -> 60 / (2 * 182)
    assert year_fraction_exact(
        date(2024, 1, 15),
        date(2024, 3, 15),
        conv,
        ref_start=date(2024, 1, 15),
        ref_end=date(2024, 7, 15),
        frequency=2,
    ) == Fraction(60, 364)

    # Long front stub 2024-01-15 to 2024-10-15 (semi-annual, ref [2024-04-15, 2024-10-15])
    # Sub-period 1: [2023-10-15, 2024-04-15] is 183 days; overlap [2024-01-15, 2024-04-15] is 91 days
    # Sub-period 2: [2024-04-15, 2024-10-15] is 183 days; full 183 days -> 1/2
    long_stub = year_fraction_exact(
        date(2024, 1, 15),
        date(2024, 10, 15),
        conv,
        ref_start=date(2024, 4, 15),
        ref_end=date(2024, 10, 15),
        frequency=2,
    )
    assert long_stub == Fraction(91, 366) + Fraction(1, 2)


def test_daycount_validation_and_decimal_conversion() -> None:
    """Validate error handling, aliases, zero-length intervals, and pure Decimal output."""
    assert DayCountConvention.parse("act/365 fixed") == DayCountConvention.ACT_365F
    assert DayCountConvention.parse("30/360") == DayCountConvention.THIRTY_360_US
    assert year_fraction_decimal(date(2025, 1, 1), date(2025, 1, 1), DayCountConvention.ACT_365F) == Decimal(0)

    with pytest.raises(UnknownConventionError):
        DayCountConvention.parse("BUS/252")
    with pytest.raises(ValidationError):
        year_fraction_exact(date(2025, 5, 1), date(2025, 4, 1), DayCountConvention.ACT_360)
    with pytest.raises(ValidationError):
        year_fraction_exact(date(2025, 1, 1), date(2025, 6, 1), DayCountConvention.ACT_ACT_ICMA)


@given(
    d1=st.dates(min_value=date(1950, 1, 1), max_value=date(2080, 12, 31)),
    span=st.integers(min_value=0, max_value=3650),
    split=st.integers(min_value=0, max_value=3650),
)
def test_act_act_partition_additivity_property(d1: date, span: int, split: int) -> None:
    """ACT/ACT ISDA, ACT/360, and ACT/365F must be strictly additive on partitions."""
    d3 = d1 + timedelta(days=span)
    d2 = d1 + timedelta(days=min(split, span))
    for conv in (
        DayCountConvention.ACT_360,
        DayCountConvention.ACT_365F,
        DayCountConvention.ACT_ACT_ISDA,
    ):
        left = year_fraction_exact(d1, d2, conv)
        right = year_fraction_exact(d2, d3, conv)
        whole = year_fraction_exact(d1, d3, conv)
        assert left + right == whole
        assert Decimal("0") <= year_fraction_decimal(d1, d3, conv)
