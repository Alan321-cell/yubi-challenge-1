"""Data-driven holiday calendar definitions and immutable registry.

All public holiday dates are loaded from external JSON files under `data/` rather than
hardcoded inside engine logic, satisfying dynamic out-of-sample generalization.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from bondengine.config import MAX_SUPPORTED_DATE, MIN_SUPPORTED_DATE
from bondengine.errors import UnknownConventionError, ValidationError


def validate_supported_date(d: date, field_name: str = "date") -> date:
    """Validate that a date lies within the supported [1900-01-01, 2200-12-31] range."""
    if not isinstance(d, date):
        raise ValidationError(f"{field_name} must be datetime.date, got {type(d).__name__}")
    if d < MIN_SUPPORTED_DATE or d > MAX_SUPPORTED_DATE:
        raise ValidationError(
            f"{field_name}={d.isoformat()} outside supported bounds [{MIN_SUPPORTED_DATE}, {MAX_SUPPORTED_DATE}]"
        )
    return d


@dataclass(frozen=True)
class HolidayCalendar:
    """Immutable business-day calendar combining weekend weekdays and explicit holiday dates.

    Weekday integers follow `datetime.date.weekday()` (Monday=0 ... Saturday=5, Sunday=6).
    """

    name: str
    holidays: frozenset[date] = frozenset()
    weekend_days: frozenset[int] = frozenset({5, 6})

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValidationError("Calendar name must be non-empty")
        for wd in self.weekend_days:
            if wd < 0 or wd > 6:
                raise ValidationError(f"Weekend weekday must be in 0..6, got {wd}")
        if len(self.weekend_days) >= 7:
            raise ValidationError("Calendar cannot mark all 7 days of the week as weekends")
        for h in self.holidays:
            validate_supported_date(h, f"holiday[{self.name}]")

    def is_business_day(self, d: date) -> bool:
        """Return True iff `d` is neither a weekend day nor a configured holiday."""
        validate_supported_date(d)
        return d.weekday() not in self.weekend_days and d not in self.holidays

    @classmethod
    def from_json_file(cls, path: Path) -> HolidayCalendar:
        """Load a HolidayCalendar from a JSON file with `name`, `holidays`, and `weekend_days`."""
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Failed to read calendar JSON {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValidationError(f"Calendar JSON {path} must be an object")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError(f"Calendar JSON {path} missing valid 'name'")
        raw_holidays = raw.get("holidays", [])
        if not isinstance(raw_holidays, list):
            raise ValidationError(f"Calendar JSON {path} 'holidays' must be a list")
        parsed_holidays: list[date] = []
        for item in raw_holidays:
            if not isinstance(item, str):
                raise ValidationError(f"Calendar {name} holiday must be ISO date string, got {item!r}")
            try:
                parsed_holidays.append(date.fromisoformat(item))
            except ValueError as exc:
                raise ValidationError(f"Calendar {name} invalid ISO date {item!r}") from exc
        raw_weekends = raw.get("weekend_days", [5, 6])
        if not isinstance(raw_weekends, list) or not all(isinstance(x, int) for x in raw_weekends):
            raise ValidationError(f"Calendar {name} 'weekend_days' must be a list of ints 0..6")
        return cls(
            name=name.strip(),
            holidays=frozenset(parsed_holidays),
            weekend_days=frozenset(raw_weekends),
        )


WEEKEND_ONLY: HolidayCalendar = HolidayCalendar(name="WEEKEND_ONLY")


class CalendarRegistry:
    """Immutable lookup registry mapping calendar names to HolidayCalendar instances."""

    def __init__(self, calendars: Iterable[HolidayCalendar] = ()) -> None:
        items: dict[str, HolidayCalendar] = {WEEKEND_ONLY.name: WEEKEND_ONLY}
        for cal in calendars:
            items[cal.name.upper()] = cal
        self._calendars: Mapping[str, HolidayCalendar] = items

    def get(self, name: str) -> HolidayCalendar:
        """Retrieve a calendar by case-insensitive name, or raise UnknownConventionError."""
        key = name.strip().upper()
        if key not in self._calendars:
            available = ", ".join(sorted(self._calendars.keys()))
            raise UnknownConventionError(f"Unknown calendar {name!r}; available: {available}")
        return self._calendars[key]

    @property
    def names(self) -> tuple[str, ...]:
        """Return sorted registered calendar names."""
        return tuple(sorted(self._calendars.keys()))

    @classmethod
    def from_directory(cls, directory: Path) -> CalendarRegistry:
        """Discover and load all `holidays_*.json` calendar files in `directory`."""
        if not directory.exists():
            return cls()
        loaded = [
            HolidayCalendar.from_json_file(p)
            for p in sorted(directory.glob("holidays_*.json"))
        ]
        return cls(loaded)
