"""Business-day adjustment conventions and business-day shifting helpers."""

from __future__ import annotations

from datetime import date, timedelta
from enum import StrEnum

from bondengine.conventions.calendars import HolidayCalendar, validate_supported_date
from bondengine.errors import UnknownConventionError, ValidationError


class BusinessDayConvention(StrEnum):
    """Standard fixed-income business-day roll conventions."""

    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"

    @classmethod
    def parse(cls, raw: str) -> BusinessDayConvention:
        """Parse a business-day convention string cleanly or raise UnknownConventionError."""
        normalized = raw.strip().upper().replace(" ", "_").replace("-", "_")
        aliases = {
            "UNADJUSTED": cls.UNADJUSTED,
            "NONE": cls.UNADJUSTED,
            "FOLLOWING": cls.FOLLOWING,
            "MODIFIED_FOLLOWING": cls.MODIFIED_FOLLOWING,
            "MOD_FOLLOWING": cls.MODIFIED_FOLLOWING,
            "MODFOLLOWING": cls.MODIFIED_FOLLOWING,
            "PRECEDING": cls.PRECEDING,
        }
        if normalized not in aliases:
            raise UnknownConventionError(f"Unsupported business-day convention: {raw!r}")
        return aliases[normalized]


def adjust_business_day(
    d: date,
    convention: BusinessDayConvention,
    calendar: HolidayCalendar,
) -> date:
    """Adjust `d` onto a valid business day according to `convention` and `calendar`.

    - UNADJUSTED: return `d` unchanged.
    - FOLLOWING: advance forward to the next business day.
    - MODIFIED_FOLLOWING: advance forward unless that crosses a month boundary, in which
      case roll backward to the preceding business day in the same month.
    - PRECEDING: move backward to the prior business day.
    """
    validate_supported_date(d)
    if convention == BusinessDayConvention.UNADJUSTED or calendar.is_business_day(d):
        return d

    if convention == BusinessDayConvention.FOLLOWING:
        cur = d
        while not calendar.is_business_day(cur):
            cur = validate_supported_date(cur + timedelta(days=1))
        return cur

    if convention == BusinessDayConvention.PRECEDING:
        cur = d
        while not calendar.is_business_day(cur):
            cur = validate_supported_date(cur - timedelta(days=1))
        return cur

    if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
        cur = d
        while not calendar.is_business_day(cur):
            cur = validate_supported_date(cur + timedelta(days=1))
        if cur.month != d.month:
            cur = d
            while not calendar.is_business_day(cur):
                cur = validate_supported_date(cur - timedelta(days=1))
        return cur

    raise UnknownConventionError(f"Unsupported business-day convention: {convention!r}")


def shift_business_days(
    d: date,
    offset: int,
    calendar: HolidayCalendar,
) -> date:
    """Shift `d` by `offset` business days (positive=forward, negative=backward)."""
    validate_supported_date(d)
    if not isinstance(offset, int) or isinstance(offset, bool):
        raise ValidationError(f"offset must be an int, got {offset!r}")
    if offset == 0:
        return d
    step = 1 if offset > 0 else -1
    remaining = abs(offset)
    cur = d
    while remaining > 0:
        cur = validate_supported_date(cur + timedelta(days=step))
        if calendar.is_business_day(cur):
            remaining -= 1
    return cur
