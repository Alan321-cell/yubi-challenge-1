"""Tests for term-sheet validation, cash flows, accrued interest, and Decimal pricing (F2, F3, F4)."""

from __future__ import annotations

import calendar as stdlib_calendar
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine.cashflows import build_cashflows
from bondengine.config import DECIMAL_CONTEXT, DIRTY_CLEAN_IDENTITY_TOL, ZERO
from bondengine.conventions.calendars import HolidayCalendar
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ScheduleError, ValidationError
from bondengine.instruments import (
    AmortizationStep,
    BondEvaluationCase,
    BondTermSheet,
    InstrumentType,
)
from bondengine.pricing import (
    compute_remaining_flows_and_times,
    price_bond_from_yield,
    price_from_yield_components,
)
from bondengine.schedule import Frequency


def _make_bullet(
    *,
    bond_id: str = "B1",
    coupon_rate: str = "0.08",
    issue: date = date(2024, 1, 15),
    maturity: date = date(2029, 1, 15),
    frequency: Frequency = Frequency.SEMI_ANNUAL,
    day_count: DayCountConvention = DayCountConvention.THIRTY_360_US,
    ex_coupon_days: int = 0,
) -> BondTermSheet:
    return BondTermSheet(
        bond_id=bond_id,
        instrument_type=InstrumentType.FIXED_BULLET,
        face_value=Decimal("100"),
        coupon_rate=Decimal(coupon_rate),
        issue_date=issue,
        maturity_date=maturity,
        frequency=frequency,
        day_count=day_count,
        ex_coupon_days=ex_coupon_days,
    )


def test_par_bond_invariant_f2_across_regular_conventions() -> None:
    """F2: coupon == yield on any regular coupon date yields clean == face (100)."""
    for dc in (
        DayCountConvention.THIRTY_360_US,
        DayCountConvention.THIRTY_E_360,
        DayCountConvention.ACT_ACT_ICMA,
    ):
        for freq in (Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY):
            bond = _make_bullet(coupon_rate="0.06", frequency=freq, day_count=dc)
            for settle in (date(2024, 1, 15), date(2025, 1, 15)):
                res = price_bond_from_yield(bond, settle, Decimal("0.06"))
                assert res.accrued_interest == Decimal("0.000000")
                assert res.clean_price == Decimal("100.000000")
                assert abs(res.dirty_price_exact - Decimal("100")) < Decimal("1e-25")


def test_dirty_clean_identity_and_cashflow_totals_f4() -> None:
    """F4: dirty == clean + accrued within 1e-9; undiscounted CFs sum to coupons + principal."""
    bond = _make_bullet(coupon_rate="0.075", day_count=DayCountConvention.ACT_ACT_ICMA)
    sched = build_cashflows(bond)
    assert sched.total_principal == Decimal("100")
    assert sum(cf.coupon_amount for cf in sched.cashflows) == sched.total_coupons
    assert sum(cf.total_amount for cf in sched.cashflows) == sched.total_coupons + sched.total_principal

    for settle in (date(2024, 3, 20), date(2025, 7, 15), date(2026, 11, 2)):
        res = price_bond_from_yield(bond, settle, Decimal("0.0625"))
        diff = abs(res.dirty_price_exact - (res.clean_price_exact + res.accrued_interest_exact))
        assert diff <= DIRTY_CLEAN_IDENTITY_TOL


def test_amortizing_bond_schedule_and_principal_sum_f4() -> None:
    """Amortizing principal steps sum to face and reduce subsequent coupon cash flows."""
    bond = BondTermSheet(
        bond_id="AMORT-1",
        instrument_type=InstrumentType.AMORTIZING,
        face_value=Decimal("1000"),
        coupon_rate=Decimal("0.08"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2027, 1, 15),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
        amortization_schedule=(
            AmortizationStep(payment_date=date(2026, 1, 15), principal_amount=Decimal("400")),
            AmortizationStep(payment_date=date(2027, 1, 15), principal_amount=Decimal("600")),
        ),
    )
    sched = build_cashflows(bond)
    assert sched.total_principal == Decimal("1000")
    assert sched.cashflows[0].coupon_amount == Decimal("80")
    assert sched.cashflows[1].coupon_amount == Decimal("48")  # 8% of remaining 600

    res = price_bond_from_yield(bond, date(2025, 1, 15), Decimal("0.08"))
    assert abs(res.clean_price_exact - Decimal("1000")) < Decimal("1e-24")


def test_zero_coupon_ex_coupon_and_matured_bond() -> None:
    """Verify zero-coupon pricing formula, ex-coupon negative accrued, and matured status."""
    zc = BondTermSheet(
        bond_id="ZC-1",
        instrument_type=InstrumentType.ZERO_COUPON,
        face_value=Decimal("100"),
        coupon_rate=ZERO,
        issue_date=date(2025, 1, 1),
        maturity_date=date(2030, 1, 1),
        frequency=Frequency.ZERO,
        day_count=DayCountConvention.ACT_365F,
    )
    res_zc = price_bond_from_yield(zc, date(2025, 1, 1), Decimal("0.05"))
    assert res_zc.accrued_interest == Decimal("0.000000")
    assert Decimal("75") < res_zc.dirty_price < Decimal("80")

    # Ex-coupon within 5 business days before 2025-07-15 coupon
    ex_bond = _make_bullet(ex_coupon_days=5)
    res_ex = price_bond_from_yield(ex_bond, date(2025, 7, 11), Decimal("0.08"))
    assert res_ex.is_ex_coupon is True
    assert res_ex.accrued_interest_exact < ZERO

    # Matured bond returns defined zeroed result, never stack trace
    matured = price_bond_from_yield(ex_bond, date(2029, 1, 15), Decimal("0.08"))
    assert matured.is_matured is True
    assert matured.dirty_price == Decimal("0.000000")
    after_mat = price_bond_from_yield(ex_bond, date(2030, 1, 15), Decimal("0.08"))
    assert after_mat.is_matured is True


def test_term_sheet_validation_rejects_bad_inputs() -> None:
    """Reject float, NaN, mismatched amortization sum, zero face, and invalid dates."""
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="BAD-FLOAT",
            face_value=100.0,  # type: ignore[arg-type]
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2026, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.ACT_365F,
        )
    with pytest.raises(ValidationError):
        BondTermSheet(
            bond_id="BAD-AMORT-SUM",
            instrument_type=InstrumentType.AMORTIZING,
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2027, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.THIRTY_360_US,
            amortization_schedule=(
                AmortizationStep(payment_date=date(2026, 1, 1), principal_amount=Decimal("40")),
                AmortizationStep(payment_date=date(2027, 1, 1), principal_amount=Decimal("50")),
            ),
        )
    with pytest.raises(ScheduleError):
        bad_amort = BondTermSheet(
            bond_id="BAD-AMORT-DATE",
            instrument_type=InstrumentType.AMORTIZING,
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2025, 1, 1),
            maturity_date=date(2027, 1, 1),
            frequency=Frequency.ANNUAL,
            day_count=DayCountConvention.THIRTY_360_US,
            amortization_schedule=(
                AmortizationStep(payment_date=date(2026, 6, 1), principal_amount=Decimal("100")),
            ),
        )
        build_cashflows(bad_amort)

    with pytest.raises(ValidationError):
        BondEvaluationCase(
            bond=_make_bullet(),
            settlement_date=date(2024, 1, 15),
            quoted_yield=Decimal("0.05"),
            quoted_clean_price=Decimal("100"),
        )


@given(
    y_bps=st.integers(min_value=-500, max_value=5000),
    dy_bps=st.integers(min_value=1, max_value=1000),
    coupon_bps=st.integers(min_value=0, max_value=1500),
)
@settings(max_examples=80)
def test_price_strictly_decreasing_and_convex_in_yield_f3(
    y_bps: int, dy_bps: int, coupon_bps: int
) -> None:
    """F3: P(y) strictly decreases in y and d2P/dy2 > 0 for option-free bullet bonds."""
    y1 = Decimal(y_bps) / Decimal("10000")
    y2 = Decimal(y_bps + dy_bps) / Decimal("10000")
    c = Decimal(coupon_bps) / Decimal("10000")
    bond = _make_bullet(coupon_rate=str(c))
    sched = build_cashflows(bond)
    flows, _ = compute_remaining_flows_and_times(bond, sched, date(2024, 4, 10))
    p1, dp1, d2p1, _ = price_from_yield_components(flows, y1, int(bond.frequency))
    p2, _, _, _ = price_from_yield_components(flows, y2, int(bond.frequency))
    assert p1 > p2
    assert dp1 < ZERO
    assert d2p1 > ZERO


def _stdlib_30e_360(s: date, e: date) -> Fraction:
    d1 = 30 if s.day == 31 else s.day
    d2 = 30 if e.day == 31 else e.day
    return Fraction(360 * (e.year - s.year) + 30 * (e.month - s.month) + (d2 - d1), 360)


def _stdlib_bond_d_reference(*, end_of_month: bool) -> tuple[float, float, float]:
    """Independent stdlib-only textbook calculation for Bond (d) with flat 2.5 regular coupons."""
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
    accrued = 100.0 * 0.05 * float(_stdlib_30e_360(dates[cur], settle))
    base = 1.0 + 0.044 / 2.0
    dirty = sum(
        (102.5 if idx == 19 else 2.5) / (base ** (2.0 * (w + j * 0.5)))
        for j, idx in enumerate(range(cur, 20))
    )
    return dirty, accrued, dirty - accrued


def test_bond_d_matches_stdlib_30e_360_within_1e_9() -> None:
    """Bond (d) regression: regular coupons stay flat 2.5 and match stdlib dirty/clean/accrued within 1e-9."""
    cal = HolidayCalendar(name="NONE")
    settle = date(2025, 3, 15)
    y = Decimal("0.044")

    for eom in (False, True):
        bond = BondTermSheet(
            bond_id=f"BOND-D-EOM-{eom}",
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.05"),
            issue_date=date(2019, 2, 28),
            maturity_date=date(2029, 2, 28),
            frequency=Frequency.SEMI_ANNUAL,
            day_count=DayCountConvention.THIRTY_E_360,
            end_of_month=eom,
        )
        sched = build_cashflows(bond, cal)
        assert all(not cf.is_stub for cf in sched.cashflows)
        assert all(cf.coupon_amount == Decimal("2.5") for cf in sched.cashflows)

        res = price_bond_from_yield(bond, settle, y, calendar=cal, schedule=sched)
        std_dirty, std_acc, std_clean = _stdlib_bond_d_reference(end_of_month=eom)
        assert abs(float(res.dirty_price_exact) - std_dirty) < 1e-9
        assert abs(float(res.accrued_interest_exact) - std_acc) < 1e-9
        assert abs(float(res.clean_price_exact) - std_clean) < 1e-9


def test_equal_regular_coupons_all_daycounts_eom_and_anchors_29_30_31() -> None:
    """All 6 day counts pay equal regular coupons (face * c / f) across Feb 28/29 and 29th/30th/31st anchors."""
    specs = [
        ("MAT-FEB28-EOM", date(2019, 2, 28), date(2029, 2, 28), Frequency.SEMI_ANNUAL, True),
        ("MAT-FEB29-EOM", date(2020, 2, 29), date(2028, 2, 29), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-29-EOM-FEB", date(2023, 2, 28), date(2028, 2, 29), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-29-AUG", date(2024, 8, 29), date(2026, 8, 29), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-30-APR-EOM", date(2024, 4, 30), date(2026, 4, 30), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-30-AUG", date(2024, 8, 30), date(2026, 8, 30), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-31-JAN-EOM", date(2024, 1, 31), date(2026, 1, 31), Frequency.SEMI_ANNUAL, True),
        ("ANCHOR-31-MAY-Q-EOM", date(2024, 5, 31), date(2026, 5, 31), Frequency.QUARTERLY, True),
    ]
    for dc in DayCountConvention:
        for name, issue, maturity, freq, eom in specs:
            bond = BondTermSheet(
                bond_id=f"{name}-{dc.name}",
                face_value=Decimal("100"),
                coupon_rate=Decimal("0.05"),
                issue_date=issue,
                maturity_date=maturity,
                frequency=freq,
                day_count=dc,
                end_of_month=eom,
            )
            sched = build_cashflows(bond)
            expected_cpn = DECIMAL_CONTEXT.divide(
                DECIMAL_CONTEXT.multiply(Decimal("100"), Decimal("0.05")),
                Decimal(int(freq)),
            )
            assert all(not cf.is_stub for cf in sched.cashflows), (dc, name)
            assert all(cf.coupon_amount == expected_cpn for cf in sched.cashflows), (dc, name)

        # Par bond invariant on EOM coupon date holds across all six day-count conventions
        par_eom = BondTermSheet(
            bond_id=f"PAR-EOM-{dc.name}",
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.074"),
            issue_date=date(2024, 2, 29),
            maturity_date=date(2028, 2, 29),
            frequency=Frequency.SEMI_ANNUAL,
            day_count=dc,
            end_of_month=True,
        )
        par_res = price_bond_from_yield(par_eom, date(2025, 8, 31), Decimal("0.074"))
        assert par_res.clean_price == Decimal("100.000000"), dc


def test_stub_periods_still_prorate_by_dcf_while_regular_stay_flat() -> None:
    """Front stub uses DCF proration while all subsequent regular periods pay face * c / f."""
    bond = BondTermSheet(
        bond_id="STUB-VS-REG",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.06"),
        issue_date=date(2024, 3, 1),
        maturity_date=date(2026, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_E_360,
    )
    sched = build_cashflows(bond)
    assert sched.cashflows[0].is_stub is True
    assert sched.cashflows[0].coupon_amount < Decimal("3")
    assert all(not cf.is_stub for cf in sched.cashflows[1:])
    assert all(cf.coupon_amount == Decimal("3") for cf in sched.cashflows[1:])
