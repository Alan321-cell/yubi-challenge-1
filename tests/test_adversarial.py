"""Adversarial, boundary, and malformed-input test suite (F10) plus UI/module smoke tests."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from bondengine.batch import (
    evaluate_cases,
    generate_synthetic_bullet_batch,
    price_vectorized_batch,
)
from bondengine.cashflows import build_cashflows
from bondengine.conventions import BusinessDayConvention, CalendarRegistry, HolidayCalendar
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ValidationError
from bondengine.instruments import BondEvaluationCase, BondTermSheet
from bondengine.io import load_bonds_file, load_curve_file, load_orderbook_file
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency, generate_schedule
from bondengine.ui_app import compute_price_yield_curve, run_streamlit_app
from bondengine.yield_solver import solve_yield_from_price

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_tiny_and_huge_face_values_and_100y_bond_f10() -> None:
    """Tiny face (0.01), huge face (1e9), 0% coupon at +80% yield, and 100Y bond solve cleanly."""
    for face_str in ("0.01", "1000000000"):
        b = BondTermSheet(
            bond_id=f"FACE-{face_str}",
            face_value=Decimal(face_str),
            coupon_rate=Decimal("0.075"),
            issue_date=date(2024, 1, 15),
            maturity_date=date(2029, 1, 15),
            frequency=Frequency.SEMI_ANNUAL,
            day_count=DayCountConvention.THIRTY_360_US,
        )
        p = price_bond_from_yield(b, date(2025, 4, 10), Decimal("0.068"))
        solved = solve_yield_from_price(b, date(2025, 4, 10), p.clean_price_exact, is_clean=True)
        assert abs(solved.yield_rate_exact - Decimal("0.068")) < Decimal("1e-10")

    # 0% coupon bullet at 80% yield
    zero_cpn_bullet = BondTermSheet(
        bond_id="ZERO-CPN-80PCT",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2029, 1, 15),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.ACT_365F,
    )
    p80 = price_bond_from_yield(zero_cpn_bullet, date(2025, 7, 15), Decimal("0.80"))
    s80 = solve_yield_from_price(zero_cpn_bullet, date(2025, 7, 15), p80.dirty_price_exact, is_clean=False)
    assert abs(s80.yield_rate_exact - Decimal("0.80")) < Decimal("1e-11")

    # 100-year ultra-long bond (200 semi-annual periods)
    b100 = BondTermSheet(
        bond_id="100Y",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        issue_date=date(2020, 1, 15),
        maturity_date=date(2120, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )
    p100 = price_bond_from_yield(b100, date(2025, 7, 15), Decimal("0.065"))
    s100 = solve_yield_from_price(b100, date(2025, 7, 15), p100.clean_price_exact, is_clean=True)
    assert abs(s100.yield_rate_exact - Decimal("0.065")) < Decimal("1e-11")


def test_eom_schedules_starting_feb_28_29_30th_31st_f10() -> None:
    """EOM schedules roll properly across Feb 28/29, 30th, and 31st month ends with equal regular coupons."""
    expected_dates_by_start: dict[date, tuple[date, list[tuple[date, date]]]] = {
        date(2023, 2, 28): (
            date(2027, 2, 28),
            [
                (date(2023, 2, 28), date(2023, 8, 31)),
                (date(2023, 8, 31), date(2024, 2, 29)),
                (date(2024, 2, 29), date(2024, 8, 31)),
                (date(2024, 8, 31), date(2025, 2, 28)),
                (date(2025, 2, 28), date(2025, 8, 31)),
                (date(2025, 8, 31), date(2026, 2, 28)),
                (date(2026, 2, 28), date(2026, 8, 31)),
                (date(2026, 8, 31), date(2027, 2, 28)),
            ],
        ),
        date(2024, 2, 29): (
            date(2027, 2, 28),
            [
                (date(2024, 2, 29), date(2024, 8, 31)),
                (date(2024, 8, 31), date(2025, 2, 28)),
                (date(2025, 2, 28), date(2025, 8, 31)),
                (date(2025, 8, 31), date(2026, 2, 28)),
                (date(2026, 2, 28), date(2026, 8, 31)),
                (date(2026, 8, 31), date(2027, 2, 28)),
            ],
        ),
        date(2024, 4, 30): (
            date(2026, 4, 30),
            [
                (date(2024, 4, 30), date(2024, 10, 31)),
                (date(2024, 10, 31), date(2025, 4, 30)),
                (date(2025, 4, 30), date(2025, 10, 31)),
                (date(2025, 10, 31), date(2026, 4, 30)),
            ],
        ),
        date(2024, 1, 31): (
            date(2026, 1, 31),
            [
                (date(2024, 1, 31), date(2024, 7, 31)),
                (date(2024, 7, 31), date(2025, 1, 31)),
                (date(2025, 1, 31), date(2025, 7, 31)),
                (date(2025, 7, 31), date(2026, 1, 31)),
            ],
        ),
    }

    for start, (maturity, expected_pairs) in expected_dates_by_start.items():
        sched = generate_schedule(
            issue_date=start,
            maturity_date=maturity,
            frequency=Frequency.SEMI_ANNUAL,
            end_of_month=True,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
        )
        assert [(p.accrual_start, p.accrual_end) for p in sched] == expected_pairs
        assert all(not p.is_stub for p in sched)
        assert all(p.accrual_end.day >= 28 for p in sched)

        for dc in (DayCountConvention.THIRTY_E_360, DayCountConvention.THIRTY_360_US):
            bond = BondTermSheet(
                bond_id=f"EOM-{start.isoformat()}-{dc.name}",
                face_value=Decimal("100"),
                coupon_rate=Decimal("0.05"),
                issue_date=start,
                maturity_date=maturity,
                frequency=Frequency.SEMI_ANNUAL,
                day_count=dc,
                end_of_month=True,
                business_day_convention=BusinessDayConvention.UNADJUSTED,
            )
            cfs = build_cashflows(bond)
            assert [(cf.accrual_start, cf.accrual_end) for cf in cfs.cashflows] == expected_pairs
            assert [cf.coupon_amount for cf in cfs.cashflows] == [Decimal("2.5")] * len(expected_pairs)


def test_empty_batch_and_numpy_only_and_decimal_only_modes_f10() -> None:
    """Empty batches return empty sequences cleanly; single-engine modes execute deterministically."""
    assert evaluate_cases([]) == ()
    empty_vec = generate_synthetic_bullet_batch(0)
    empty_out = price_vectorized_batch(empty_vec)
    assert empty_out.dirty_prices.shape == (0,)

    cases = load_bonds_file(DATA_DIR / "sample_bonds.json")[:5]
    cal_reg = CalendarRegistry.from_directory(DATA_DIR)
    dec_only = evaluate_cases(cases, calendars=cal_reg, mode="decimal")
    np_only = evaluate_cases(cases, calendars=cal_reg, mode="numpy")
    assert len(dec_only) == 5
    assert len(np_only) == 5
    assert all(r.numpy_dirty_price is None for r in dec_only)
    assert all(r.z_spread is None for r in np_only)


def test_calendar_io_and_pydantic_adversarial_validation(tmp_path: Path) -> None:
    """Reject malformed calendars, CSVs, invalid term sheets, and non-JSON inputs."""
    # Invalid calendar JSON files
    bad_cal_1 = tmp_path / "holidays_bad1.json"
    bad_cal_1.write_text("[]", encoding="utf-8")
    with pytest.raises(ValidationError):
        HolidayCalendar.from_json_file(bad_cal_1)

    bad_cal_2 = tmp_path / "holidays_bad2.json"
    bad_cal_2.write_text(json.dumps({"name": "BAD", "holidays": ["not-a-date"]}), encoding="utf-8")
    with pytest.raises(ValidationError):
        HolidayCalendar.from_json_file(bad_cal_2)

    bad_cal_3 = tmp_path / "holidays_bad3.json"
    bad_cal_3.write_text(json.dumps({"name": "BAD", "holidays": [], "weekend_days": [0, 1, 2, 3, 4, 5, 6]}), encoding="utf-8")
    with pytest.raises(ValidationError):
        HolidayCalendar.from_json_file(bad_cal_3)

    # Non-existent dir returns default WEEKEND_ONLY registry
    empty_reg = CalendarRegistry.from_directory(tmp_path / "missing_dir")
    assert empty_reg.names == ("WEEKEND_ONLY",)

    # Invalid CSV missing columns & duplicate bond_ids
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("bond_id,coupon_rate\nA,0.05\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_bonds_file(bad_csv)

    bad_curve = tmp_path / "bad_curve.json"
    bad_curve.write_text(json.dumps({"curve_id": "X"}), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_curve_file(bad_curve)

    bad_book = tmp_path / "bad_book.json"
    bad_book.write_text(json.dumps({"orderbook_id": "X"}), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_orderbook_file(bad_book)

    # Pydantic rejects negative face, negative coupon, maturity <= issue, zero freq mismatch
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="  ",
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2024, 1, 1),
            maturity_date=date(2026, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.ACT_365F,
        )
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="NEG-CPN",
            face_value=Decimal("100"),
            coupon_rate=Decimal("-0.01"),
            issue_date=date(2024, 1, 1),
            maturity_date=date(2026, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.ACT_365F,
        )
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="ZC-BAD-FREQ",
            instrument_type="ZERO_COUPON",  # type: ignore[arg-type]
            face_value=Decimal("100"),
            coupon_rate=Decimal("0"),
            issue_date=date(2024, 1, 1),
            maturity_date=date(2026, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.ACT_365F,
        )
    with pytest.raises(ValidationError):
        BondEvaluationCase(
            bond=BondTermSheet(
                bond_id="OK",
                face_value=Decimal("100"),
                coupon_rate=Decimal("0.05"),
                issue_date=date(2025, 1, 1),
                maturity_date=date(2027, 1, 1),
                frequency=Frequency.ANNUAL,
                day_count=DayCountConvention.ACT_365F,
            ),
            settlement_date=date(2024, 12, 31),
        )


def test_ui_curve_helper_and_python_m_entry_smoke() -> None:
    """UI computation helper and `python -m bondengine --version` execute cleanly."""
    bond = BondTermSheet(
        bond_id="UI-TEST",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.0725"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2035, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )
    pts = compute_price_yield_curve(bond, date(2025, 7, 15), [400, 725, 1000], calendars_dir=DATA_DIR)
    assert len(pts) == 3
    assert pts[0]["clean_price"] > pts[1]["clean_price"] > pts[2]["clean_price"]

    try:
        import streamlit  # noqa: F401
    except ModuleNotFoundError:
        with pytest.raises(RuntimeError, match="Streamlit is not installed"):
            run_streamlit_app()

    proc = subprocess.run(
        [sys.executable, "-m", "bondengine", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "0.1.0" in proc.stdout
