"""Deterministic JSON/CSV output serialization and structured terminal reporting."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from bondengine.batch import EvaluatedBondRecord
from bondengine.demand import OrderBookAnalysisResult


def _dec_str(val: Any) -> str | None:
    if val is None:
        return None
    return str(val)


def build_deterministic_payload(
    records: tuple[EvaluatedBondRecord, ...],
    demand_result: OrderBookAnalysisResult | None = None,
    *,
    curve_id: str | None = None,
) -> dict[str, Any]:
    """Assemble a strictly deterministic JSON-serializable report dictionary.

    All entries are sorted by `bond_id` and contain zero non-deterministic timestamps
    or wall-clock measurements so identical inputs produce byte-identical output hashes.
    """
    ordered_records = sorted(records, key=lambda r: r.bond_id)
    bond_dicts: list[dict[str, Any]] = []
    max_parity_diff = 0.0
    for r in ordered_records:
        if r.numpy_abs_price_diff is not None and r.numpy_abs_price_diff > max_parity_diff:
            max_parity_diff = r.numpy_abs_price_diff
        bond_dicts.append(
            {
                "accrued_interest": _dec_str(r.accrued_interest),
                "bond_id": r.bond_id,
                "clean_price": _dec_str(r.clean_price),
                "compounding_frequency": r.compounding_frequency,
                "convexity": _dec_str(r.convexity),
                "curve_clean_price": _dec_str(r.curve_clean_price),
                "curve_dirty_price": _dec_str(r.curve_dirty_price),
                "dirty_price": _dec_str(r.dirty_price),
                "dv01": _dec_str(r.dv01),
                "is_ex_coupon": r.is_ex_coupon,
                "is_matured": r.is_matured,
                "macaulay_duration": _dec_str(r.macaulay_duration),
                "modified_duration": _dec_str(r.modified_duration),
                "numpy_abs_price_diff": f"{r.numpy_abs_price_diff:.12f}" if r.numpy_abs_price_diff is not None else None,
                "numpy_clean_price": f"{r.numpy_clean_price:.6f}" if r.numpy_clean_price is not None else None,
                "numpy_dirty_price": f"{r.numpy_dirty_price:.6f}" if r.numpy_dirty_price is not None else None,
                "numpy_yield_rate": f"{r.numpy_yield_rate:.8f}" if r.numpy_yield_rate is not None else None,
                "price_elasticity_to_yield": _dec_str(r.price_elasticity_to_yield),
                "settlement_date": r.settlement_date.isoformat(),
                "yield_rate": _dec_str(r.yield_rate),
                "z_spread": _dec_str(r.z_spread),
            }
        )

    demand_dict: dict[str, Any] | None = None
    if demand_result is not None:
        ols = demand_result.ols_fit
        demand_dict = {
            "bond_id": demand_result.bond_id,
            "clearing_cumulative_quantity": f"{demand_result.clearing_cumulative_quantity:.2f}"
            if demand_result.clearing_cumulative_quantity is not None
            else None,
            "clearing_price": _dec_str(demand_result.clearing_price),
            "clearing_yield": _dec_str(demand_result.clearing_yield),
            "empirical_marginal_price_impact": f"{demand_result.empirical_marginal_price_impact:.6f}"
            if demand_result.empirical_marginal_price_impact is not None
            else None,
            "empirical_point_elasticity": f"{demand_result.empirical_point_elasticity:.6f}"
            if demand_result.empirical_point_elasticity is not None
            else None,
            "is_undersubscribed": demand_result.is_undersubscribed,
            "ols_fit": {
                "ci_95_high": f"{ols.ci_95_high:.6f}" if ols.ci_95_high is not None else None,
                "ci_95_low": f"{ols.ci_95_low:.6f}" if ols.ci_95_low is not None else None,
                "elasticity": f"{ols.elasticity:.6f}",
                "n_levels": ols.n_levels,
                "p0": f"{ols.p0:.6f}",
                "q0": f"{ols.q0:.2f}",
                "r_squared": f"{ols.r_squared:.6f}",
                "standard_error": f"{ols.standard_error:.6f}" if ols.standard_error is not None else None,
            }
            if ols is not None
            else None,
            "orderbook_id": demand_result.orderbook_id,
            "parametric_marginal_price_impact": f"{demand_result.parametric_marginal_price_impact:.6f}"
            if demand_result.parametric_marginal_price_impact is not None
            else None,
            "settlement_date": demand_result.settlement_date.isoformat(),
            "target_issue_size": f"{demand_result.target_issue_size:.2f}",
            "total_bid_quantity": f"{demand_result.total_bid_quantity:.2f}",
        }

    return {
        "bonds": bond_dicts,
        "curve_id": curve_id,
        "max_decimal_vs_numpy_diff": f"{max_parity_diff:.12f}",
        "orderbook_elasticity": demand_dict,
        "schema_version": "1.0",
        "total_bonds": len(bond_dicts),
    }


def serialize_payload_json(payload: dict[str, Any]) -> str:
    """Serialize payload with sorted keys and fixed formatting."""
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def payload_sha256(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest of serialized deterministic output."""
    return hashlib.sha256(serialize_payload_json(payload).encode("utf-8")).hexdigest()


def write_results_file(payload: dict[str, Any], output_path: Path) -> None:
    """Write deterministic JSON or CSV output file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.suffix.lower() == ".csv":
        bonds = payload["bonds"]
        fieldnames = list(bonds[0].keys()) if bonds else ["bond_id"]
        with output_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in bonds:
                writer.writerow(row)
        return
    output_path.write_text(serialize_payload_json(payload), encoding="utf-8")


def format_terminal_report(
    records: tuple[EvaluatedBondRecord, ...],
    demand_result: OrderBookAnalysisResult | None,
    *,
    output_hash: str,
    elapsed_ms: float,
    workers: int,
    curve_id: str | None,
) -> str:
    """Format a concise, readable terminal summary report."""
    lines: list[str] = []
    lines.append("=" * 96)
    lines.append("YUBI HIGH-PRECISION BOND PRICING ENGINE — EVALUATION REPORT")
    lines.append("=" * 96)
    lines.append(
        f"Bonds evaluated: {len(records)} | Curve: {curve_id or 'None'} | Workers: {workers} | Elapsed: {elapsed_ms:.2f} ms"
    )
    lines.append(f"Output SHA-256 : {output_hash}")
    lines.append("-" * 96)
    lines.append(
        f"{'BOND_ID':<24} {'YIELD':>10} {'CLEAN':>12} {'DIRTY':>12} {'ACCRUED':>10} {'MOD_DUR':>9} {'DV01':>9} {'Z_SPRD':>10}"
    )
    lines.append("-" * 96)

    for r in records[:20]:
        y_s = str(r.yield_rate) if r.yield_rate is not None else "MATURED"
        z_s = str(r.z_spread) if r.z_spread is not None else "-"
        lines.append(
            f"{r.bond_id:<24} {y_s:>10} {r.clean_price!s:>12} {r.dirty_price!s:>12} "
            f"{r.accrued_interest!s:>10} {r.modified_duration!s:>9} {r.dv01!s:>9} {z_s:>10}"
        )
    if len(records) > 20:
        lines.append(f"... ({len(records) - 20} additional bonds written to output file)")

    diffs = [r.numpy_abs_price_diff for r in records if r.numpy_abs_price_diff is not None]
    if diffs:
        lines.append("-" * 96)
        lines.append(
            f"Decimal vs NumPy Parity: max |diff| = {max(diffs):.3e}, mean |diff| = {sum(diffs) / len(diffs):.3e}"
        )

    if demand_result is not None:
        lines.append("-" * 96)
        lines.append(
            f"Order-Book Elasticity ({demand_result.orderbook_id} -> {demand_result.bond_id}):"
        )
        lines.append(
            f"  Target Size = {demand_result.target_issue_size:,.2f} | Total Bids = {demand_result.total_bid_quantity:,.2f} | "
            f"Clearing Price = {demand_result.clearing_price} | Clearing Yield = {demand_result.clearing_yield}"
        )
        if demand_result.ols_fit is not None:
            ols = demand_result.ols_fit
            ci_str = (
                f"[{ols.ci_95_low:.4f}, {ols.ci_95_high:.4f}]"
                if ols.ci_95_low is not None and ols.ci_95_high is not None
                else "N/A"
            )
            se_str = f"{ols.standard_error:.4f}" if ols.standard_error is not None else "N/A"
            lines.append(
                f"  OLS Constant Elasticity = {ols.elasticity:.4f} (SE={se_str}, 95% CI={ci_str}, R^2={ols.r_squared:.4f})"
            )
        lines.append(
            f"  Empirical Step Point Elasticity = {demand_result.empirical_point_elasticity:.4f} | "
            f"Marginal Price Impact dP/dQ = {demand_result.empirical_marginal_price_impact:.6f}"
            if demand_result.empirical_point_elasticity is not None
            and demand_result.empirical_marginal_price_impact is not None
            else "  Empirical Elasticity: N/A (single/undersubscribed tier)"
        )
    lines.append("=" * 96)
    return "\n".join(lines)
