"""Strict JSON and CSV input loaders and schema validators.

All JSON numbers are decoded directly via `parse_float=Decimal` so inputs never pass
through IEEE-754 float before reaching the Decimal reference pricing path.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from bondengine.curve import DiscountCurve, DiscountCurveSpec
from bondengine.demand import OrderBookSpec
from bondengine.errors import BondEngineError, ValidationError
from bondengine.instruments import BondEvaluationCase


def _format_bond_id_note(raw_id: Any) -> str:
    """Format an optional `(bond_id=...)` fragment when `raw_id` is present."""
    if raw_id is not None and str(raw_id).strip() != "":
        return f" (bond_id={str(raw_id)!r})"
    return ""


def _extract_json_bond_id(entry: Any) -> Any:
    """Best-effort extraction of `entry['bond']['bond_id']` for JSON validation errors."""
    if isinstance(entry, dict):
        bond = entry.get("bond")
        if isinstance(bond, dict):
            return bond.get("bond_id")
    return None


def _load_json_exact(path: Path) -> Any:
    """Read and parse JSON converting numeric floats directly to Decimal tokens."""
    if not path.exists():
        raise ValidationError(f"Input file does not exist: {path}")
    try:
        text = path.read_text(encoding="utf-8")
        return json.loads(text, parse_float=Decimal)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Malformed JSON in {path}: {exc}") from exc


def load_bonds_file(path: Path) -> list[BondEvaluationCase]:
    """Load and validate bond evaluation cases from JSON (list or `{'bonds': [...]}`) or CSV."""
    if not path.exists():
        raise ValidationError(f"Bonds file does not exist: {path}")

    if path.suffix.lower() == ".csv":
        return _load_bonds_csv(path)

    raw = _load_json_exact(path)
    items = raw.get("bonds") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValidationError(f"Bonds JSON {path} must be a list of bond cases or {{'bonds': [...]}}")

    cases: list[BondEvaluationCase] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(items):
        try:
            case = BondEvaluationCase.model_validate(entry)
        except (PydanticValidationError, BondEngineError) as exc:
            bond_id_note = _format_bond_id_note(_extract_json_bond_id(entry))
            raise ValidationError(
                f"Invalid bond entry at index {idx}{bond_id_note} in {path}: {exc}"
            ) from exc
        if case.bond.bond_id in seen_ids:
            raise ValidationError(f"Duplicate bond_id {case.bond.bond_id!r} in {path}")
        seen_ids.add(case.bond.bond_id)
        cases.append(case)
    return cases


def _parse_csv_bool(raw: str | None, field_name: str, row_idx: int) -> bool:
    """Parse an optional CSV boolean value with strict validation."""
    if raw is None:
        return False
    norm = raw.strip().lower()
    if norm == "" or norm in {"false", "0", "no"}:
        return False
    if norm in {"true", "1", "yes"}:
        return True
    raise ValidationError(
        f"Invalid CSV boolean for {field_name} at row {row_idx}: {raw!r}"
    )


def _load_bonds_csv(path: Path) -> list[BondEvaluationCase]:
    """Load flat bullet/zero-coupon bond cases from a UTF-8 CSV file."""
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValidationError(f"Empty or headerless CSV file: {path}")
            required = {"bond_id", "coupon_rate", "issue_date", "maturity_date", "frequency", "day_count", "settlement_date"}
            missing = required - set(reader.fieldnames)
            if missing:
                raise ValidationError(f"CSV {path} missing required columns: {sorted(missing)}")
            rows = list(reader)
    except OSError as exc:
        raise ValidationError(f"Failed reading CSV {path}: {exc}") from exc

    cases: list[BondEvaluationCase] = []
    seen_ids: set[str] = set()
    for idx, row in enumerate(rows):
        bond_id_note = _format_bond_id_note(row.get("bond_id"))
        try:
            bond_dict: dict[str, Any] = {
                "bond_id": row["bond_id"],
                "instrument_type": row.get("instrument_type") or "FIXED_BULLET",
                "face_value": row.get("face_value") or "100",
                "coupon_rate": row["coupon_rate"],
                "issue_date": row["issue_date"],
                "maturity_date": row["maturity_date"],
                "frequency": row["frequency"],
                "day_count": row["day_count"],
                "business_day_convention": row.get("business_day_convention") or "MODIFIED_FOLLOWING",
                "calendar_name": row.get("calendar_name") or "WEEKEND_ONLY",
                "end_of_month": _parse_csv_bool(row.get("end_of_month"), "end_of_month", idx),
            }
            case_dict: dict[str, Any] = {
                "bond": bond_dict,
                "settlement_date": row["settlement_date"],
            }
            if row.get("quoted_yield"):
                case_dict["quoted_yield"] = row["quoted_yield"]
            elif row.get("quoted_clean_price"):
                case_dict["quoted_clean_price"] = row["quoted_clean_price"]
            elif row.get("quoted_dirty_price"):
                case_dict["quoted_dirty_price"] = row["quoted_dirty_price"]

            case = BondEvaluationCase.model_validate(case_dict)
        except (PydanticValidationError, BondEngineError) as exc:
            raise ValidationError(
                f"Invalid CSV bond row {idx}{bond_id_note} in {path}: {exc}"
            ) from exc
        if case.bond.bond_id in seen_ids:
            raise ValidationError(f"Duplicate bond_id {case.bond.bond_id!r} in {path}")
        seen_ids.add(case.bond.bond_id)
        cases.append(case)
    return cases


def load_curve_file(path: Path) -> DiscountCurve:
    """Load and validate a DiscountCurve from JSON."""
    raw = _load_json_exact(path)
    try:
        spec = DiscountCurveSpec.model_validate(raw)
    except (PydanticValidationError, BondEngineError) as exc:
        raise ValidationError(f"Invalid curve JSON {path}: {exc}") from exc
    return DiscountCurve(spec)


def load_orderbook_file(path: Path) -> OrderBookSpec:
    """Load and validate an OrderBookSpec from JSON."""
    raw = _load_json_exact(path)
    try:
        return OrderBookSpec.model_validate(raw)
    except (PydanticValidationError, BondEngineError) as exc:
        raise ValidationError(f"Invalid orderbook JSON {path}: {exc}") from exc
