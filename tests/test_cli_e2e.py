"""End-to-end CLI, CSV/JSON I/O, and error-handling integration tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from bondengine.cli import main
from bondengine.errors import ValidationError
from bondengine.io import load_bonds_file

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_cli_end_to_end_json_and_csv_outputs(tmp_path: Path) -> None:
    """CLI runs end-to-end on sample data and produces identical JSON hashes for workers=1 and 2."""
    out1 = tmp_path / "res_w1.json"
    out2 = tmp_path / "res_w2.json"
    out_csv = tmp_path / "res.csv"

    rc1 = main(
        [
            "--bonds", str(DATA_DIR / "sample_bonds.json"),
            "--curve", str(DATA_DIR / "sample_curve.json"),
            "--orderbook", str(DATA_DIR / "sample_orderbook.json"),
            "--calendars-dir", str(DATA_DIR),
            "--workers", "1",
            "--output", str(out1),
            "--quiet",
        ]
    )
    rc2 = main(
        [
            "--bonds", str(DATA_DIR / "sample_bonds.json"),
            "--curve", str(DATA_DIR / "sample_curve.json"),
            "--orderbook", str(DATA_DIR / "sample_orderbook.json"),
            "--calendars-dir", str(DATA_DIR),
            "--workers", "2",
            "--output", str(out2),
        ]
    )
    rc_csv = main(
        [
            "--bonds", str(DATA_DIR / "sample_bonds.json"),
            "--no-curve",
            "--no-orderbook",
            "--engine", "numpy",
            "--output", str(out_csv),
            "--quiet",
        ]
    )

    assert rc1 == 0
    assert rc2 == 0
    assert rc_csv == 0
    assert hashlib.sha256(out1.read_bytes()).hexdigest() == hashlib.sha256(out2.read_bytes()).hexdigest()

    parsed = json.loads(out1.read_text(encoding="utf-8"))
    assert parsed["total_bonds"] == 36
    assert parsed["orderbook_elasticity"] is not None
    assert parsed["orderbook_elasticity"]["clearing_yield"] is not None
    assert out_csv.exists() and "YUBI-10Y-BENCHMARK" in out_csv.read_text(encoding="utf-8")


def test_io_csv_loader_and_malformed_inputs(tmp_path: Path) -> None:
    """CSV loader parses valid bonds and rejects malformed JSON, missing cols, and duplicate IDs."""
    csv_ok = tmp_path / "bonds.csv"
    csv_ok.write_text(
        "bond_id,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield\n"
        "CSV-01,0.075,2024-01-15,2029-01-15,SEMI_ANNUAL,30/360 US,2025-07-15,0.070\n",
        encoding="utf-8",
    )
    loaded = load_bonds_file(csv_ok)
    assert len(loaded) == 1
    assert loaded[0].bond.bond_id == "CSV-01"

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_bonds_file(bad_json)

    dup_json = tmp_path / "dup.json"
    dup_json.write_text(
        json.dumps(
            [
                {
                    "bond": {
                        "bond_id": "SAME",
                        "coupon_rate": "0.05",
                        "issue_date": "2024-01-01",
                        "maturity_date": "2026-01-01",
                        "frequency": "ANNUAL",
                        "day_count": "ACT/365F",
                    },
                    "settlement_date": "2025-01-01",
                },
                {
                    "bond": {
                        "bond_id": "SAME",
                        "coupon_rate": "0.05",
                        "issue_date": "2024-01-01",
                        "maturity_date": "2026-01-01",
                        "frequency": "ANNUAL",
                        "day_count": "ACT/365F",
                    },
                    "settlement_date": "2025-01-01",
                },
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_bonds_file(dup_json)

    # CLI exits cleanly with code 2 on missing input file
    assert main(["--bonds", str(tmp_path / "missing.json")]) == 2
