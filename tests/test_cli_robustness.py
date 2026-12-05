"""Tests for CLI optional-path error handling and loader bond_id error context."""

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
    """Explicit --curve pointing to a missing file must return 2 and name the path."""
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


def test_explicit_missing_orderbook_returns_2_and_reports_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Explicit --orderbook pointing to a missing file must return 2 and name the path."""
    missing_book = tmp_path / "missing_orderbook.json"
    rc = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--no-curve",
            "--orderbook",
            str(missing_book),
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(tmp_path / "out.json"),
        ]
    )
    err = capsys.readouterr().err
    assert rc == 2
    assert "--orderbook" in err
    assert str(missing_book) in err


def test_explicit_sample_files_run_returns_0(tmp_path: Path) -> None:
    """Normal CLI run with sample paths passed explicitly returns 0."""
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
    """Validation failure on a JSON bond entry must include its bond_id."""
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
    """Validation failure on a CSV bond row must include its bond_id."""
    bad_csv = tmp_path / "neg_face.csv"
    bad_csv.write_text(
        "bond_id,face_value,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield\n"
        "NEG-FACE-CSV,-100,0.05,2024-01-15,2029-01-15,SEMI_ANNUAL,30/360 US,2025-07-15,0.05\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_bonds_file(bad_csv)
    assert "NEG-FACE-CSV" in str(exc_info.value)


def test_omitted_optional_flags_fallback_and_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Omitted --curve/--orderbook log default usage when present and skip cleanly when absent."""
    monkeypatch.chdir(DATA_DIR.parent)
    out_with_defaults = tmp_path / "with_defaults.json"
    rc_defaults = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(out_with_defaults),
            "--quiet",
        ]
    )
    err_defaults = capsys.readouterr().err
    assert rc_defaults == 0
    assert "NOTE: using default sample curve data/sample_curve.json" in err_defaults
    assert "NOTE: using default sample orderbook data/sample_orderbook.json" in err_defaults

    monkeypatch.chdir(tmp_path)
    out_no_defaults = tmp_path / "no_defaults.json"
    rc_absent = main(
        [
            "--bonds",
            str(DATA_DIR / "sample_bonds.json"),
            "--calendars-dir",
            str(DATA_DIR),
            "--output",
            str(out_no_defaults),
            "--quiet",
        ]
    )
    assert rc_absent == 0
    parsed = json.loads(out_no_defaults.read_text(encoding="utf-8"))
    assert parsed["curve_id"] is None
    assert parsed["orderbook_elasticity"] is None
