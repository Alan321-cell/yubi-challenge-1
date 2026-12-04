"""Tests verifying `end_of_month` defaults to False across BondTermSheet and loaders."""

from __future__ import annotations

import calendar as stdlib_calendar
import json
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from bondengine.cashflows import build_cashflows
from bondengine.conventions import BusinessDayConvention, HolidayCalendar
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ValidationError
from bondengine.instruments import BondTermSheet
from bondengine.io import load_bonds_file
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency


def _stdlib_30e_360(s: date, e: date) -> Fraction:
    d1 = 30 if s.day == 31 else s.day
    d2 = 30 if e.day == 31 else e.day
    return Fraction(360 * (e.year - s.year) + 30 * (e.month - s.month) + (d2 - d1), 360)


def _stdlib_bond_dirty(*, end_of_month: bool) -> float:
    """Compute dirty price for 2019-02-28..2029-02-28 5% semi-annual 30E/360 settled 2025-03-15 at 4.4%."""
    def add_m(anchor: date, months: int) -> date:
        tot = (anchor.year * 12 + anchor.month - 1) + months
        yy, mm0 = divmod(tot, 12)
        mm = mm0 + 1
        ld = stdlib_calendar.monthrange(yy, mm)[1]
        a_ld = stdlib_calendar.monthrange(anchor.year, anchor.month)[1]
        dd = ld if (end_of_month and anchor.day == a_ld) else min(anchor.day, ld)
        return date(yy, mm, dd)

    settle = date(2025, 3, 15)
    dates = [add_m(date(2019, 2, 28), 6 * k) for k in range(21)]
    cur = next(i for i in range(20) if dates[i] <= settle < dates[i + 1])
    w = float((_stdlib_30e_360(settle, dates[cur + 1]) / _stdlib_30e_360(dates[cur], dates[cur + 1])) / 2)
    base = 1.0 + 0.044 / 2.0
    return sum(
        (102.5 if idx == 19 else 2.5) / (base ** (2.0 * (w + j * 0.5)))
        for j, idx in enumerate(range(cur, 20))
    )


def test_omitted_end_of_month_defaults_to_false_and_matches_stdlib() -> None:
    """Bond 2019-02-28..2029-02-28 without end_of_month rolls on the 28th and matches stdlib dirty 102.3890421494."""
    bond = BondTermSheet(
        bond_id="DEFAULT-NO-EOM",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.05"),
        issue_date=date(2019, 2, 28),
        maturity_date=date(2029, 2, 28),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    assert bond.end_of_month is False

    sched = build_cashflows(bond)
    assert all(cf.accrual_end.day == 28 for cf in sched.cashflows)
    assert all((cf.accrual_end.month, cf.accrual_end.day) in ((2, 28), (8, 28)) for cf in sched.cashflows)
    assert all(cf.coupon_amount == Decimal("2.5") for cf in sched.cashflows)

    res = price_bond_from_yield(bond, date(2025, 3, 15), Decimal("0.044"), calendar=HolidayCalendar(name="NONE"))
    std_dirty = _stdlib_bond_dirty(end_of_month=False)
    assert abs(std_dirty - 102.3890421494) < 1e-9
    assert abs(float(res.dirty_price_exact) - std_dirty) < 1e-9


def test_explicit_end_of_month_true_rolls_to_aug31_feb29_and_matches_stdlib() -> None:
    """Explicit end_of_month=True rolls coupons to Aug 31 / Feb 28-29 and matches stdlib dirty 102.3867296998."""
    bond = BondTermSheet(
        bond_id="EXPLICIT-EOM",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.05"),
        issue_date=date(2019, 2, 28),
        maturity_date=date(2029, 2, 28),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_E_360,
        end_of_month=True,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
    )
    assert bond.end_of_month is True

    sched = build_cashflows(bond)
    assert [cf.accrual_end for cf in sched.cashflows] == [
        date(2019, 8, 31),
        date(2020, 2, 29),
        date(2020, 8, 31),
        date(2021, 2, 28),
        date(2021, 8, 31),
        date(2022, 2, 28),
        date(2022, 8, 31),
        date(2023, 2, 28),
        date(2023, 8, 31),
        date(2024, 2, 29),
        date(2024, 8, 31),
        date(2025, 2, 28),
        date(2025, 8, 31),
        date(2026, 2, 28),
        date(2026, 8, 31),
        date(2027, 2, 28),
        date(2027, 8, 31),
        date(2028, 2, 29),
        date(2028, 8, 31),
        date(2029, 2, 28),
    ]
    assert all(cf.coupon_amount == Decimal("2.5") for cf in sched.cashflows)

    res = price_bond_from_yield(bond, date(2025, 3, 15), Decimal("0.044"), calendar=HolidayCalendar(name="NONE"))
    std_dirty = _stdlib_bond_dirty(end_of_month=True)
    assert abs(std_dirty - 102.3867296998) < 1e-9
    assert abs(float(res.dirty_price_exact) - std_dirty) < 1e-9


def test_json_and_csv_loaders_default_end_of_month_to_false(tmp_path: Path) -> None:
    """JSON and CSV term sheets omitting end_of_month load with end_of_month=False."""
    json_path = tmp_path / "bond_no_eom.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "bond": {
                        "bond_id": "JSON-NO-EOM",
                        "face_value": "100",
                        "coupon_rate": "0.05",
                        "issue_date": "2019-02-28",
                        "maturity_date": "2029-02-28",
                        "frequency": "SEMI_ANNUAL",
                        "day_count": "30E/360",
                    },
                    "settlement_date": "2025-03-15",
                    "quoted_yield": "0.044",
                }
            ]
        ),
        encoding="utf-8",
    )
    loaded_json = load_bonds_file(json_path)
    assert len(loaded_json) == 1
    assert loaded_json[0].bond.end_of_month is False

    csv_path = tmp_path / "bond_no_eom.csv"
    csv_path.write_text(
        "bond_id,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield\n"
        "CSV-NO-EOM,0.05,2019-02-28,2029-02-28,SEMI_ANNUAL,30E/360,2025-03-15,0.044\n",
        encoding="utf-8",
    )
    loaded_csv = load_bonds_file(csv_path)
    assert len(loaded_csv) == 1
    assert loaded_csv[0].bond.end_of_month is False


def test_csv_loader_end_of_month_explicit_values_and_validation(tmp_path: Path) -> None:
    """CSV loader accepts empty/missing, true/1/yes, false/0/no (case-insensitive) and rejects invalid values."""
    for raw_val, expected in (
        ("", False),
        ("   ", False),
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("YES", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
        ("no", False),
        ("NO", False),
    ):
        p = tmp_path / f"csv_eom_{len(raw_val)}_{raw_val.strip() or 'blank'}.csv"
        p.write_text(
            "bond_id,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield,end_of_month\n"
            f"CSV-VAL,0.05,2019-02-28,2029-02-28,SEMI_ANNUAL,30E/360,2025-03-15,0.044,{raw_val}\n",
            encoding="utf-8",
        )
        loaded = load_bonds_file(p)
        assert loaded[0].bond.end_of_month is expected, f"Failed for {raw_val!r}"

    for bad_val in ("maybe", "2", "truthy"):
        bad_p = tmp_path / f"csv_eom_bad_{bad_val}.csv"
        bad_p.write_text(
            "bond_id,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield,end_of_month\n"
            f"CSV-BAD,0.05,2019-02-28,2029-02-28,SEMI_ANNUAL,30E/360,2025-03-15,0.044,{bad_val}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValidationError):
            load_bonds_file(bad_p)
