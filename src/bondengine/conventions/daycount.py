"""Exact rational day-count convention calculations.

All day-count fractions are computed first as exact `fractions.Fraction` values from
integer day counts (and integer leap/non-leap splits for ACT/ACT ISDA and notional period
splits for ACT/ACT ICMA), and converted to `decimal.Decimal` only under the canonical
DECIMAL_CONTEXT without touching Python floats.
"""

from __future__ import annotations

import calendar as stdlib_calendar
from datetime import date
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction

from bondengine.config import DECIMAL_CONTEXT
from bondengine.conventions.calendars import validate_supported_date
from bondengine.errors import UnknownConventionError, ValidationError


def is_leap_year(year: int) -> bool:
    """Return True iff `year` is a Gregorian leap year (1900 is not, 2000 is)."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    """Return the exact number of calendar days in `(year, month)`."""
    return stdlib_calendar.monthrange(year, month)[1]


def is_last_day_of_month(d: date) -> bool:
    """Return True iff `d` falls on the last calendar day of its month."""
    return d.day == days_in_month(d.year, d.month)


def add_months(anchor: date, months: int, end_of_month: bool = False) -> date:
    """Add `months` (positive or negative) to `anchor`, preserving EOM when requested.

    Stepping directly from the schedule's anchor date (`anchor + k * step`) guarantees
    zero drift after February (e.g. Aug 31 -> Feb 28/29 -> Aug 31 stays on the 31st).
    """
    validate_supported_date(anchor, "anchor")
    total_months = (anchor.year * 12 + (anchor.month - 1)) + months
    target_year, target_month_zero = divmod(total_months, 12)
    target_month = target_month_zero + 1
    last_dom = days_in_month(target_year, target_month)
    if end_of_month and is_last_day_of_month(anchor):
        target_day = last_dom
    else:
        target_day = min(anchor.day, last_dom)
    return validate_supported_date(date(target_year, target_month, target_day), "target_date")


class DayCountConvention(StrEnum):
    """Supported fixed-income day-count conventions."""

    THIRTY_360_US = "30/360 US"
    THIRTY_E_360 = "30E/360"
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT ISDA"
    ACT_ACT_ICMA = "ACT/ACT ICMA"

    @classmethod
    def parse(cls, raw: str) -> DayCountConvention:
        """Parse common day-count string aliases into a DayCountConvention."""
        normalized = raw.strip().upper().replace("_", " ").replace("-", " ")
        normalized = " ".join(normalized.split())
        aliases = {
            "30/360 US": cls.THIRTY_360_US,
            "30/360": cls.THIRTY_360_US,
            "30U/360": cls.THIRTY_360_US,
            "30 360 US": cls.THIRTY_360_US,
            "THIRTY 360 US": cls.THIRTY_360_US,
            "30E/360": cls.THIRTY_E_360,
            "30E 360": cls.THIRTY_E_360,
            "EUROBOND BASIS": cls.THIRTY_E_360,
            "ACT/360": cls.ACT_360,
            "ACTUAL/360": cls.ACT_360,
            "ACT 360": cls.ACT_360,
            "ACT/365F": cls.ACT_365F,
            "ACT/365 FIXED": cls.ACT_365F,
            "ACTUAL/365 FIXED": cls.ACT_365F,
            "ACTUAL/365F": cls.ACT_365F,
            "ACT/365": cls.ACT_365F,
            "ACT/ACT ISDA": cls.ACT_ACT_ISDA,
            "ACTUAL/ACTUAL ISDA": cls.ACT_ACT_ISDA,
            "ACT/ACT": cls.ACT_ACT_ISDA,
            "ACT/ACT ICMA": cls.ACT_ACT_ICMA,
            "ACTUAL/ACTUAL ICMA": cls.ACT_ACT_ICMA,
        }
        if normalized not in aliases:
            raise UnknownConventionError(f"Unsupported day-count convention: {raw!r}")
        return aliases[normalized]


def _thirty_360_us_fraction(start: date, end: date) -> Fraction:
    """Compute 30/360 US (SIA/NASD) day-count fraction with end-of-February rules.

    Rules:
    1. If `start` is the last day of February and `end` is the last day of February, d2 = 30.
    2. If `start` is the last day of February, d1 = 30.
    3. If d2 == 31 and d1 >= 30, d2 = 30.
    4. If d1 == 31, d1 = 30.
    """
    d1, m1, y1 = start.day, start.month, start.year
    d2, m2, y2 = end.day, end.month, end.year

    start_eom_feb = m1 == 2 and is_last_day_of_month(start)
    end_eom_feb = m2 == 2 and is_last_day_of_month(end)

    if start_eom_feb and end_eom_feb:
        d2 = 30
    if start_eom_feb:
        d1 = 30
    if d2 == 31 and d1 >= 30:
        d2 = 30
    if d1 == 31:
        d1 = 30

    days = 360 * (y2 - y1) + 30 * (m2 - m1) + (d2 - d1)
    return Fraction(days, 360)


def _thirty_e_360_fraction(start: date, end: date) -> Fraction:
    """Compute 30E/360 (Eurobond basis) day-count fraction."""
    d1 = 30 if start.day == 31 else start.day
    d2 = 30 if end.day == 31 else end.day
    days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
    return Fraction(days, 360)


def _act_act_isda_fraction(start: date, end: date) -> Fraction:
    """Compute ACT/ACT ISDA by exact calendar-year splitting across 365/366-day bases."""
    total = Fraction(0, 1)
    for year in range(start.year, end.year + 1):
        sub_start = max(start, date(year, 1, 1))
        sub_end = min(end, date(year + 1, 1, 1))
        days_in_sub = (sub_end - sub_start).days
        if days_in_sub > 0:
            year_basis = 366 if is_leap_year(year) else 365
            total += Fraction(days_in_sub, year_basis)
    return total


def _act_act_icma_fraction(
    start: date,
    end: date,
    ref_start: date | None,
    ref_end: date | None,
    frequency: int | None,
    end_of_month: bool = False,
) -> Fraction:
    """Compute ACT/ACT ICMA (Rule 251) using coupon reference periods and frequency.

    When `[start, end)` lies within `[ref_start, ref_end)`, the fraction is:
        (end - start).days / (frequency * (ref_end - ref_start).days).
    For multi-period or long-stub spans extending beyond `[ref_start, ref_end)`, notional
    regular periods are stepped forward/backward from `ref_end` so partition additivity holds.
    """
    if ref_start is None or ref_end is None or frequency is None:
        raise ValidationError(
            "ACT/ACT ICMA requires ref_start, ref_end, and frequency"
        )
    validate_supported_date(ref_start, "ref_start")
    validate_supported_date(ref_end, "ref_end")
    if ref_end <= ref_start:
        raise ValidationError(
            f"ACT/ACT ICMA requires ref_end ({ref_end}) > ref_start ({ref_start})"
        )
    if frequency <= 0 or 12 % frequency != 0:
        raise ValidationError(
            f"ACT/ACT ICMA requires frequency dividing 12 evenly, got {frequency}"
        )

    if start >= ref_start and end <= ref_end:
        ref_days = (ref_end - ref_start).days
        return Fraction((end - start).days, frequency * ref_days)

    step_months = 12 // frequency
    use_eom = end_of_month or (is_last_day_of_month(ref_start) and is_last_day_of_month(ref_end))

    # Walk backward from ref_end until a notional period covers `start`, then step forward.
    k_back = 0
    while add_months(ref_end, -k_back * step_months, use_eom) > start:
        k_back += 1

    total = Fraction(0, 1)
    k = -k_back
    while True:
        p_start = add_months(ref_end, k * step_months, use_eom)
        p_end = add_months(ref_end, (k + 1) * step_months, use_eom)
        if p_start >= end:
            break
        overlap_start = max(start, p_start)
        overlap_end = min(end, p_end)
        if overlap_end > overlap_start:
            ref_days = (p_end - p_start).days
            total += Fraction((overlap_end - overlap_start).days, frequency * ref_days)
        k += 1
    return total


def year_fraction_exact(
    start: date,
    end: date,
    convention: DayCountConvention,
    *,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
    end_of_month: bool = False,
) -> Fraction:
    """Return the exact rational year fraction between `start` and `end` (`start <= end`)."""
    validate_supported_date(start, "start")
    validate_supported_date(end, "end")
    if end < start:
        raise ValidationError(f"end date ({end}) cannot precede start date ({start})")
    if start == end:
        return Fraction(0, 1)

    if convention == DayCountConvention.THIRTY_360_US:
        return _thirty_360_us_fraction(start, end)
    if convention == DayCountConvention.THIRTY_E_360:
        return _thirty_e_360_fraction(start, end)
    if convention == DayCountConvention.ACT_360:
        return Fraction((end - start).days, 360)
    if convention == DayCountConvention.ACT_365F:
        return Fraction((end - start).days, 365)
    if convention == DayCountConvention.ACT_ACT_ISDA:
        return _act_act_isda_fraction(start, end)
    if convention == DayCountConvention.ACT_ACT_ICMA:
        return _act_act_icma_fraction(
            start, end, ref_start=ref_start, ref_end=ref_end, frequency=frequency, end_of_month=end_of_month
        )
    raise UnknownConventionError(f"Unsupported day-count convention: {convention!r}")


def year_fraction_decimal(
    start: date,
    end: date,
    convention: DayCountConvention,
    *,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
    end_of_month: bool = False,
) -> Decimal:
    """Convert the exact rational day-count fraction to Decimal under DECIMAL_CONTEXT."""
    frac = year_fraction_exact(
        start,
        end,
        convention,
        ref_start=ref_start,
        ref_end=ref_end,
        frequency=frequency,
        end_of_month=end_of_month,
    )
    if frac.numerator == 0:
        return Decimal(0)
    return DECIMAL_CONTEXT.divide(Decimal(frac.numerator), Decimal(frac.denominator))
