"""External closed-form textbook and ISDA/ICMA reference verification tests (F9)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from bondengine.instruments import BondTermSheet
from bondengine.pricing import price_bond_from_yield
from bondengine.yield_solver import solve_yield_from_price

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "external_bond_references.json"


def test_external_closed_form_and_icma_fixtures_f9() -> None:
    """F9: Engine matches independently sourced ISDA/ICMA and textbook closed-form prices."""
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"), parse_float=Decimal)
    for case in data["references"]:
        bond = BondTermSheet.model_validate(case["bond"])
        settle = date.fromisoformat(case["settlement_date"])
        y = Decimal(case["yield_rate"])
        res = price_bond_from_yield(bond, settle, y)

        if "expected_accrued_6dp" in case:
            assert res.accrued_interest == Decimal(case["expected_accrued_6dp"]), case["id"]
        if "expected_dirty_6dp" in case:
            assert res.dirty_price == Decimal(case["expected_dirty_6dp"]), case["id"]
        if "expected_clean_6dp" in case:
            assert res.clean_price == Decimal(case["expected_clean_6dp"]), case["id"]

        solved = solve_yield_from_price(bond, settle, res.clean_price_exact, is_clean=True)
        assert abs(solved.yield_rate_exact - y) < Decimal("1e-12"), case["id"]
