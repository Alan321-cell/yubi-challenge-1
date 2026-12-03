"""Dev-only optional QuantLib cross-check script (never required by make run/test).

If QuantLib-Python is installed in an auxiliary developer environment, compares our
Decimal reference engine against QuantLib C++ pricing/daycount outputs. Skips cleanly
with exit code 0 when QuantLib is unavailable.
"""

from __future__ import annotations

import importlib
from datetime import date
from decimal import Decimal
from typing import Any

from bondengine.conventions.daycount import DayCountConvention
from bondengine.instruments import BondTermSheet
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency


def main() -> int:
    """Cross-check sample bond valuations against QuantLib if available."""
    try:
        ql: Any = importlib.import_module("QuantLib")
    except ModuleNotFoundError:
        print("QuantLib not installed; skipping optional QuantLib cross-check.")
        return 0

    issue = date(2024, 1, 15)
    settle = date(2025, 4, 10)
    maturity = date(2029, 1, 15)

    bond = BondTermSheet(
        bond_id="QL-XCHECK",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.075"),
        issue_date=issue,
        maturity_date=maturity,
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
    )
    ours = price_bond_from_yield(bond, settle, Decimal("0.068"))

    ql_issue = ql.Date(15, 1, 2024)
    ql_settle = ql.Date(10, 4, 2025)
    ql_mat = ql.Date(15, 1, 2029)
    ql.Settings.instance().evaluationDate = ql_settle
    sched = ql.Schedule(
        ql_issue,
        ql_mat,
        ql.Period(ql.Semiannual),
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Backward,
        False,
    )
    ql_bond = ql.FixedRateBond(0, 100.0, sched, [0.075], ql.Thirty360(ql.Thirty360.USA))
    ql_clean = ql_bond.cleanPrice(0.068, ql.Thirty360(ql.Thirty360.USA), ql.Compounded, ql.Semiannual)
    diff = abs(float(ours.clean_price) - ql_clean)
    print(f"QuantLib clean={ql_clean:.6f}, BondEngine clean={ours.clean_price}, |diff|={diff:.3e}")
    return 0 if diff < 1e-5 else 1


if __name__ == "__main__":
    raise SystemExit(main())
