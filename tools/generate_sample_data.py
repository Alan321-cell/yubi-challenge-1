"""Deterministic generator for sample market curves, 36 diverse bonds, and order book.

Run directly (`python -m tools.generate_sample_data`) to regenerate files under `data/`.
Uses explicit seed `DEFAULT_SEED` and synthetic realistic fixed-income structures; never
hardcodes expected prices or yields.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from bondengine.config import DEFAULT_SEED

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"


def build_sample_curve() -> dict[str, Any]:
    """Generate a realistic upward-sloping sovereign/corporate zero curve (0.25Y to 30Y)."""
    # Continuous zero rates (e.g., 6.10% at 3M rising smoothly to 7.42% at 30Y)
    tenors = [
        ("0.25", "0.0610"),
        ("0.5", "0.0622"),
        ("1", "0.0638"),
        ("2", "0.0655"),
        ("3", "0.0672"),
        ("5", "0.0695"),
        ("7", "0.0710"),
        ("10", "0.0724"),
        ("15", "0.0734"),
        ("20", "0.0739"),
        ("30", "0.0742"),
    ]
    return {
        "curve_id": "IN_CORP_AAA_BENCHMARK",
        "as_of_date": "2025-07-15",
        "compounding": "CONTINUOUS",
        "pillars": [
            {"tenor_years": t, "zero_rate": r} for t, r in tenors
        ],
    }


def build_sample_bonds() -> list[dict[str, Any]]:
    """Generate 36 deterministic diverse bond evaluation cases covering all conventions."""
    cases: list[dict[str, Any]] = []

    # 1-12: Matrix across all 6 day-count conventions, 4 frequencies, and 3 calendars
    day_counts = [
        "30/360 US",
        "30E/360",
        "ACT/360",
        "ACT/365F",
        "ACT/ACT ISDA",
        "ACT/ACT ICMA",
    ]
    freqs = ["ANNUAL", "SEMI_ANNUAL", "QUARTERLY", "MONTHLY"]
    calendars = ["WEEKEND_ONLY", "IN_RBI", "US_SIFMA"]
    bdcs = ["MODIFIED_FOLLOWING", "FOLLOWING", "PRECEDING", "UNADJUSTED"]

    for i in range(12):
        dc = day_counts[i % len(day_counts)]
        freq = freqs[i % len(freqs)]
        cal = calendars[i % len(calendars)]
        bdc = bdcs[i % len(bdcs)]
        issue = date(2022 + (i % 3), 1 + (i % 6), 15)
        maturity = date(issue.year + 3 + (i % 7), issue.month, 15)
        settle = date(2025, 7, 15)
        coupon = f"0.0{6 + (i % 4)}{(i * 15) % 100:02d}"
        entry: dict[str, Any] = {
            "bond": {
                "bond_id": f"BULLET-{i + 1:02d}",
                "instrument_type": "FIXED_BULLET",
                "face_value": "100",
                "coupon_rate": coupon,
                "issue_date": issue.isoformat(),
                "maturity_date": maturity.isoformat(),
                "frequency": freq,
                "day_count": dc,
                "business_day_convention": bdc,
                "calendar_name": cal,
                "end_of_month": True,
            },
            "settlement_date": settle.isoformat(),
        }
        if i % 2 == 0:
            entry["quoted_yield"] = f"0.0{6 + ((i + 1) % 4)}25"
        else:
            entry["quoted_clean_price"] = f"{97 + (i % 7)}.2500"
        cases.append(entry)

    # 13-16: Zero-coupon bonds (including negative and distressed yield quotes)
    zc_specs = [
        ("ZC-2Y-POS", "2024-06-01", "2027-06-01", "ACT/365F", "2025-07-15", "quoted_yield", "0.0680"),
        ("ZC-5Y-NEG", "2024-01-15", "2029-01-15", "ACT/ACT ISDA", "2025-07-15", "quoted_yield", "-0.0125"),
        ("ZC-10Y-HIGH", "2023-03-10", "2033-03-10", "ACT/360", "2025-07-15", "quoted_yield", "0.1850"),
        ("ZC-PRICE-SOLVE", "2024-05-01", "2028-05-01", "30/360 US", "2025-07-15", "quoted_clean_price", "81.4500"),
    ]
    for bid, iss, mat, dc, stl, qk, qv in zc_specs:
        cases.append(
            {
                "bond": {
                    "bond_id": bid,
                    "instrument_type": "ZERO_COUPON",
                    "face_value": "100",
                    "coupon_rate": "0",
                    "issue_date": iss,
                    "maturity_date": mat,
                    "frequency": "ZERO",
                    "day_count": dc,
                    "business_day_convention": "MODIFIED_FOLLOWING",
                    "calendar_name": "WEEKEND_ONLY",
                },
                "settlement_date": stl,
                qk: qv,
            }
        )

    # 17-20: Amortizing bonds (equal and stepped principal repayment schedules)
    cases.append(
        {
            "bond": {
                "bond_id": "AMORT-EQUAL-4Y",
                "instrument_type": "AMORTIZING",
                "face_value": "1000",
                "coupon_rate": "0.0825",
                "issue_date": "2024-01-15",
                "maturity_date": "2028-01-15",
                "frequency": "ANNUAL",
                "day_count": "30/360 US",
                "calendar_name": "IN_RBI",
                "amortization_schedule": [
                    {"payment_date": "2025-01-15", "principal_amount": "250"},
                    {"payment_date": "2026-01-15", "principal_amount": "250"},
                    {"payment_date": "2027-01-15", "principal_amount": "250"},
                    {"payment_date": "2028-01-15", "principal_amount": "250"},
                ],
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0790",
        }
    )
    cases.append(
        {
            "bond": {
                "bond_id": "AMORT-STEP-SEMI",
                "instrument_type": "AMORTIZING",
                "face_value": "1000",
                "coupon_rate": "0.0910",
                "issue_date": "2025-01-15",
                "maturity_date": "2027-01-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/ACT ICMA",
                "calendar_name": "US_SIFMA",
                "amortization_schedule": [
                    {"payment_date": "2026-01-15", "principal_amount": "200"},
                    {"payment_date": "2026-07-15", "principal_amount": "300"},
                    {"payment_date": "2027-01-15", "principal_amount": "500"},
                ],
            },
            "settlement_date": "2025-07-15",
            "quoted_clean_price": "1012.0000",
        }
    )

    # 21-30: Explicit stubs, EOM leap Feb 29, ex-coupon, 0%-coupon bullet, 100Y ultra-long, single CF, matured
    special_cases: list[dict[str, Any]] = [
        {
            "bond": {
                "bond_id": "EOM-LEAP-FEB29",
                "face_value": "100",
                "coupon_rate": "0.0740",
                "issue_date": "2024-02-29",
                "maturity_date": "2028-02-29",
                "frequency": "SEMI_ANNUAL",
                "day_count": "30/360 US",
                "end_of_month": True,
            },
            "settlement_date": "2025-08-31",
            "quoted_yield": "0.0740",
        },
        {
            "bond": {
                "bond_id": "SHORT-FRONT-STUB",
                "face_value": "100",
                "coupon_rate": "0.0685",
                "issue_date": "2025-03-01",
                "first_coupon_date": "2025-07-15",
                "maturity_date": "2030-07-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/ACT ICMA",
                "stub_direction": "BACKWARD",
            },
            "settlement_date": "2025-05-15",
            "quoted_yield": "0.0700",
        },
        {
            "bond": {
                "bond_id": "LONG-FRONT-STUB",
                "face_value": "100",
                "coupon_rate": "0.0760",
                "issue_date": "2024-10-15",
                "first_coupon_date": "2025-08-15",
                "maturity_date": "2029-08-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/ACT ICMA",
            },
            "settlement_date": "2025-06-15",
            "quoted_yield": "0.0725",
        },
        {
            "bond": {
                "bond_id": "SHORT-BACK-STUB",
                "face_value": "100",
                "coupon_rate": "0.0650",
                "issue_date": "2024-01-15",
                "penultimate_coupon_date": "2028-01-15",
                "maturity_date": "2028-04-01",
                "frequency": "SEMI_ANNUAL",
                "day_count": "30E/360",
                "stub_direction": "FORWARD",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0660",
        },
        {
            "bond": {
                "bond_id": "EX-COUPON-GILT",
                "face_value": "100",
                "coupon_rate": "0.0550",
                "issue_date": "2023-07-20",
                "maturity_date": "2033-07-20",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/ACT ICMA",
                "ex_coupon_days": 7,
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0580",
        },
        {
            "bond": {
                "bond_id": "SETTLE-ON-COUPON",
                "face_value": "100",
                "coupon_rate": "0.0700",
                "issue_date": "2023-07-15",
                "maturity_date": "2030-07-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "30/360 US",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0700",
        },
        {
            "bond": {
                "bond_id": "SINGLE-REMAINING-CF",
                "face_value": "100",
                "coupon_rate": "0.0800",
                "issue_date": "2022-09-15",
                "maturity_date": "2025-09-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/365F",
            },
            "settlement_date": "2025-07-15",
            "quoted_clean_price": "100.1200",
        },
        {
            "bond": {
                "bond_id": "ZERO-CPN-BULLET-HIGH-Y",
                "face_value": "100",
                "coupon_rate": "0",
                "issue_date": "2024-01-15",
                "maturity_date": "2029-01-15",
                "frequency": "ANNUAL",
                "day_count": "ACT/365F",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.4500",
        },
        {
            "bond": {
                "bond_id": "ULTRA-LONG-100Y",
                "face_value": "100",
                "coupon_rate": "0.0625",
                "issue_date": "2020-01-15",
                "maturity_date": "2120-01-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "ACT/ACT ICMA",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0675",
        },
        {
            "bond": {
                "bond_id": "MATURED-BOND",
                "face_value": "100",
                "coupon_rate": "0.0750",
                "issue_date": "2020-07-15",
                "maturity_date": "2025-07-15",
                "frequency": "SEMI_ANNUAL",
                "day_count": "30/360 US",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.0750",
        },
    ]
    cases.extend(special_cases)

    # 31-36: Seeded random realistic corporate/sovereign bonds across remaining combos
    rng = random.Random(DEFAULT_SEED)
    for idx in range(len(cases), 36):
        dc = rng.choice(day_counts)
        freq = rng.choice(freqs)
        cal = rng.choice(calendars)
        bdc = rng.choice(bdcs)
        iss = date(2022, 1, 1) + timedelta(days=rng.randint(0, 700))
        mat = date(iss.year + rng.randint(2, 15), iss.month, min(iss.day, 28))
        cpn = f"0.0{rng.randint(4, 9)}{rng.randint(0, 99):02d}"
        yld = f"0.0{rng.randint(4, 9)}{rng.randint(0, 99):02d}"
        cases.append(
            {
                "bond": {
                    "bond_id": f"SEEDED-{idx + 1:02d}",
                    "face_value": "100",
                    "coupon_rate": cpn,
                    "issue_date": iss.isoformat(),
                    "maturity_date": mat.isoformat(),
                    "frequency": freq,
                    "day_count": dc,
                    "business_day_convention": bdc,
                    "calendar_name": cal,
                },
                "settlement_date": "2025-07-15",
                "quoted_yield": yld,
            }
        )

    # Add a clear 10Y benchmark bond matching the sample orderbook
    cases[0] = {
        "bond": {
            "bond_id": "YUBI-10Y-BENCHMARK",
            "instrument_type": "FIXED_BULLET",
            "face_value": "100",
            "coupon_rate": "0.0725",
            "issue_date": "2025-07-15",
            "maturity_date": "2035-07-15",
            "frequency": "SEMI_ANNUAL",
            "day_count": "ACT/ACT ICMA",
            "business_day_convention": "MODIFIED_FOLLOWING",
            "calendar_name": "IN_RBI",
            "end_of_month": True,
        },
        "settlement_date": "2025-07-15",
        "quoted_yield": "0.0725",
    }
    return cases


def build_sample_orderbook() -> dict[str, Any]:
    """Generate a realistic downward-sloping book-building order book for YUBI-10Y-BENCHMARK.

    Follows constant-elasticity demand (~ -4.5 price elasticity around par) with realistic
    seeded institutional lot variation.
    """
    rng = random.Random(DEFAULT_SEED + 1)
    target_size = 50000
    base_price = 100.0
    p_levels = [round(101.60 - 0.20 * i, 2) for i in range(16)]

    # Generate incremental bid sizes so cumulative demand exhibits realistic ~ -4.5 elasticity
    bids: list[dict[str, str]] = []
    prev_cum = 0.0
    for idx, p in enumerate(p_levels):
        target_cum = 38000.0 * ((p / base_price) ** (-5.0))
        inc = max(1200.0, (target_cum - prev_cum) * rng.uniform(0.88, 1.12))
        lot_rounded = int(round(inc / 100.0) * 100)
        prev_cum += lot_rounded
        bids.append(
            {
                "bid_id": f"INST-BID-{idx + 1:02d}",
                "limit_price": f"{p:.2f}",
                "quantity": str(lot_rounded),
            }
        )

    return {
        "orderbook_id": "BOOK-YUBI-10Y-AUCTION",
        "bond_id": "YUBI-10Y-BENCHMARK",
        "settlement_date": "2025-07-15",
        "is_clean_price": True,
        "target_issue_size": str(target_size),
        "bids": bids,
    }


def main() -> None:
    """Write generated sample curve, bonds, and order book JSON files to `data/`."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "sample_curve.json").write_text(
        json.dumps(build_sample_curve(), indent=2) + "\n", encoding="utf-8"
    )
    (DATA_DIR / "sample_bonds.json").write_text(
        json.dumps(build_sample_bonds(), indent=2) + "\n", encoding="utf-8"
    )
    (DATA_DIR / "sample_orderbook.json").write_text(
        json.dumps(build_sample_orderbook(), indent=2) + "\n", encoding="utf-8"
    )
    print(f"Generated sample_curve.json, sample_bonds.json ({len(build_sample_bonds())} bonds), and sample_orderbook.json in {DATA_DIR}")


if __name__ == "__main__":
    main()
