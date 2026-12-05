"""Tests for CLI path resolution, warnings/notes, and loader bond_id error messages."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bondengine.cli import main
from bondengine.errors import ValidationError
from bondengine.io import load_bonds_file

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_explicit_missing_curve_returns_2_and_reports_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Explicit missing --curve must return exit code 2 and name the path."""
    missing_curve = tmp_path / "missing_curve.json"
    rc = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--curve",
            str(missing_curve),
            "--no-orderbook",
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(tmp_path / "out.json"),
        ]
    )
    err = capsys.readouterr().err
    assert rc == 2
    assert "--curve" in err
    assert str(missing_curve) in err


def test_explicit_missing_orderbook_and_calendars_dir_return_2_and_report_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Explicit missing --orderbook or --calendars-dir must return exit code 2 and name the path."""
    missing_book = tmp_path / "missing_orderbook.json"
    rc_book = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--no-curve",
            "--orderbook",
            str(missing_book),
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(tmp_path / "out_book.json"),
        ]
    )
    err_book = capsys.readouterr().err
    assert rc_book == 2
    assert "--orderbook" in err_book
    assert str(missing_book) in err_book

    missing_cals = tmp_path / "missing_calendars_dir"
    rc_cals = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--no-curve",
            "--no-orderbook",
            "--calendars-dir",
            str(missing_cals),
            "--output",
            str(tmp_path / "out_cals.json"),
        ]
    )
    err_cals = capsys.readouterr().err
    assert rc_cals == 2
    assert "--calendars-dir" in err_cals
    assert str(missing_cals) in err_cals


def test_explicit_existing_files_run_returns_0(tmp_path: Path) -> None:
    """Normal run with explicit existing sample paths returns exit code 0."""
    out_file = tmp_path / "results.json"
    rc = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--curve",
            str(DATA_DIR / "sample_curve.json"),
            "--orderbook",
            str(DATA_DIR / "sample_orderbook.json"),
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(out_file),
            "--quiet",
        ]
    )
    assert rc == 0
    assert out_file.exists()


def test_json_negative_face_value_error_includes_bond_id(tmp_path: Path) -> None:
    """JSON validation error on a bond entry includes its bond_id."""
    bad_json = tmp_path / "neg_face.json"
    bad_json.write_text(
        json.dumps(
            [
                {
                    "bond": {
                        "bond_id": "NEG-FACE-JSON",
                        "face_value": "-100",
                        "coupon_rate": "0.05",
                        "issue_date": "2024-01-15",
                        "maturity_date": "2029-01-15",
                        "frequency": "SEMI_ANNUAL",
                        "day_count": "30/360 US",
                    },
                    "settlement_date": "2025-07-15",
                    "quoted_yield": "0.05",
                }
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_bonds_file(bad_json)
    assert "NEG-FACE-JSON" in str(exc_info.value)


def test_csv_negative_face_value_error_includes_bond_id(tmp_path: Path) -> None:
    """CSV validation error on a bond row includes its bond_id."""
    bad_csv = tmp_path / "neg_face.csv"
    bad_csv.write_text(
        "bond_id,face_value,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield\n"
        "NEG-FACE-CSV,-100,0.05,2024-01-15,2029-01-15,SEMI_ANNUAL,30/360 US,2025-07-15,0.05\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_bonds_file(bad_csv)
    assert "NEG-FACE-CSV" in str(exc_info.value)


def test_no_quote_bond_prints_warning_to_stderr_and_returns_0(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Live bond with no quote prints a WARNING to stderr and completes with exit code 0."""
    bonds_path = tmp_path / "no_quote.json"
    bonds_path.write_text(
        json.dumps(
            [
                {
                    "bond": {
                        "bond_id": "NO-QUOTE-01",
                        "face_value": "100",
                        "coupon_rate": "0.0625",
                        "issue_date": "2024-01-15",
                        "maturity_date": "2029-01-15",
                        "frequency": "SEMI_ANNUAL",
                        "day_count": "30/360 US",
                    },
                    "settlement_date": "2025-07-15",
                }
            ]
        ),
        encoding="utf-8",
    )
    out_file = tmp_path / "out_no_quote.json"
    rc = main(
        [
            "--bonds",
            str(bonds_path),
            "--no-curve",
            "--no-orderbook",
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(out_file),
            "--quiet",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 0
    assert "WARNING: 1 bond(s) have no quote and are priced at yield = coupon rate: NO-QUOTE-01" in err
    parsed = json.loads(out_file.read_text(encoding="utf-8"))
    assert parsed["bonds"][0]["yield_rate"] == "0.06250000"


def test_omitted_optional_flags_use_defaults_or_skip_and_warn_large_both(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Omitted optional paths log defaults when present, skip when absent, and warn for >1000 --engine both."""
    monkeypatch.chdir(DATA_DIR.parent)
    out_def = tmp_path / "with_defaults.json"
    rc_def = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--output",
            str(out_def),
            "--quiet",
        ]
    )
    err_def = capsys.readouterr().err
    assert rc_def == 0
    assert "NOTE: using default calendars directory data/" in err_def
    assert "NOTE: using default curve data/sample_curve.json" in err_def
    assert "NOTE: using default orderbook data/sample_orderbook.json" in err_def

    # Absent defaults in empty cwd
    monkeypatch.chdir(tmp_path)
    single_bond = tmp_path / "one.json"
    single_bond.write_text(
        json.dumps(
            [
                {
                    "bond": {
                        "bond_id": "ABSENT-DEFAULTS",
                        "face_value": "100",
                        "coupon_rate": "0.05",
                        "issue_date": "2024-01-15",
                        "maturity_date": "2029-01-15",
                        "frequency": "ANNUAL",
                        "day_count": "ACT/365F",
                    },
                    "settlement_date": "2025-07-15",
                    "quoted_yield": "0.05",
                }
            ]
        ),
        encoding="utf-8",
    )
    out_abs = tmp_path / "absent.json"
    rc_abs = main(["--bonds", str(single_bond), "--output", str(out_abs), "--quiet"])
    assert rc_abs == 0
    parsed_abs = json.loads(out_abs.read_text(encoding="utf-8"))
    assert parsed_abs["curve_id"] is None
    assert parsed_abs["orderbook_elasticity"] is None

    # >1000 bonds under --engine both triggers large-batch NOTE to stderr without changing stdout
    many_bonds = [
        {
            "bond": {
                "bond_id": f"BIG-{i:04d}",
                "face_value": "100",
                "coupon_rate": "0.05",
                "issue_date": "2024-01-15",
                "maturity_date": "2026-01-15",
                "frequency": "ANNUAL",
                "day_count": "ACT/365F",
            },
            "settlement_date": "2025-07-15",
            "quoted_yield": "0.05",
        }
        for i in range(1001)
    ]
    big_path = tmp_path / "big.json"
    big_path.write_text(json.dumps(many_bonds), encoding="utf-8")
    out_big = tmp_path / "out_big.json"
    rc_big = main(
        [
            "--bonds",
            str(big_path),
            "--no-curve",
            "--no-orderbook",
            "--calendars-dir",
            str(DATA_DIR),
            "--workers",
            "4",
            "--engine",
            "both",
            "--output",
            str(out_big),
            "--quiet",
        ]
    )
    captured_big = capsys.readouterr()
    assert rc_big == 0
    assert captured_big.out == ""
    assert "NOTE: --engine both runs the Decimal path on every bond; for large batches use --engine numpy --no-curve (see README, Large batches)" in captured_big.err
