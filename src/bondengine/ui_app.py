"""Optional Streamlit interactive demo UI for live bond pricing and demand elasticity.

Kept strictly decoupled in the `[project.optional-dependencies] ui` extra so `make run`,
`make test`, and the production Dockerfile never require Streamlit.
Run via: `make ui` or `uv run --extra ui streamlit run src/bondengine/ui_app.py`.
"""

from __future__ import annotations

import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from bondengine.conventions.business_day import BusinessDayConvention
from bondengine.conventions.calendars import CalendarRegistry
from bondengine.conventions.daycount import DayCountConvention
from bondengine.demand import analyze_order_book_demand
from bondengine.instruments import BondTermSheet, InstrumentType
from bondengine.io import load_bonds_file, load_curve_file, load_orderbook_file
from bondengine.pricing import price_bond_from_yield
from bondengine.risk import compute_risk_metrics
from bondengine.schedule import Frequency


def compute_price_yield_curve(
    bond: BondTermSheet,
    settlement_date: date,
    yields_bps: list[int],
    *,
    calendars_dir: Path = Path("data"),
) -> list[dict[str, float]]:
    """Compute clean/dirty price and duration coordinates across yield grid points."""
    cal_reg = CalendarRegistry.from_directory(calendars_dir)
    cal = cal_reg.get(bond.calendar_name)
    points: list[dict[str, float]] = []
    for bps in yields_bps:
        y = Decimal(bps) / Decimal("10000")
        p = price_bond_from_yield(bond, settlement_date, y, calendar=cal)
        r = compute_risk_metrics(bond, settlement_date, y, calendar=cal)
        points.append(
            {
                "yield_pct": float(y * Decimal("100")),
                "clean_price": float(p.clean_price),
                "dirty_price": float(p.dirty_price),
                "modified_duration": float(r.modified_duration),
            }
        )
    return points


def run_streamlit_app() -> None:
    """Render the interactive Streamlit pricing, risk, and order-book elasticity UI."""
    try:
        st: Any = importlib.import_module("streamlit")
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Streamlit is not installed. Run `uv sync --extra ui` or `make ui`."
        ) from exc

    st.set_page_config(page_title="Yubi Bond Pricing Engine", layout="wide")
    st.title("Yubi High-Precision Deterministic Bond Pricing Engine")
    st.caption("Decimal (prec=34) Reference Engine | NumPy Vectorized Fast Path | Order-Book Elasticity")

    data_dir = Path("data")
    cal_reg = CalendarRegistry.from_directory(data_dir)

    tab_pricer, tab_batch, tab_elasticity = st.tabs(
        ["Single Bond Pricer", "Batch & Curve Valuation", "Price Elasticity of Demand"]
    )

    with tab_pricer:
        col1, col2, col3 = st.columns(3)
        with col1:
            coupon_pct = st.number_input("Coupon Rate (%)", min_value=0.0, max_value=30.0, value=7.25, step=0.25)
            yield_pct = st.number_input("Yield to Maturity (%)", min_value=-5.0, max_value=50.0, value=7.50, step=0.10)
            face = st.number_input("Face Value", min_value=1.0, max_value=1000000.0, value=100.0, step=100.0)
        with col2:
            issue_dt = st.date_input("Issue Date", value=date(2024, 1, 15))
            settle_dt = st.date_input("Settlement Date", value=date(2025, 7, 15))
            mat_dt = st.date_input("Maturity Date", value=date(2034, 1, 15))
        with col3:
            freq_label = st.selectbox("Frequency", ["ANNUAL", "SEMI_ANNUAL", "QUARTERLY", "MONTHLY", "ZERO"], index=1)
            dc_label = st.selectbox("Day Count", [d.value for d in DayCountConvention], index=5)
            cal_name = st.selectbox("Calendar", list(cal_reg.names), index=0)

        is_zero = freq_label == "ZERO"
        bond = BondTermSheet(
            bond_id="INTERACTIVE-BOND",
            instrument_type=InstrumentType.ZERO_COUPON if is_zero else InstrumentType.FIXED_BULLET,
            face_value=Decimal(f"{face:.6f}"),
            coupon_rate=Decimal("0") if is_zero else Decimal(f"{coupon_pct / 100.0:.8f}"),
            issue_date=issue_dt,
            maturity_date=mat_dt,
            frequency=Frequency.parse(freq_label),
            day_count=DayCountConvention.parse(dc_label),
            business_day_convention=BusinessDayConvention.MODIFIED_FOLLOWING,
            calendar_name=cal_name,
            end_of_month=False,
        )
        cal = cal_reg.get(cal_name)
        y_dec = Decimal(f"{yield_pct / 100.0:.8f}")
        res = price_bond_from_yield(bond, settle_dt, y_dec, calendar=cal)
        risk = compute_risk_metrics(bond, settle_dt, y_dec, calendar=cal)

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Clean Price", f"{res.clean_price}")
        m2.metric("Dirty Price", f"{res.dirty_price}")
        m3.metric("Accrued Interest", f"{res.accrued_interest}")
        m4.metric("Modified Duration", f"{risk.modified_duration}")
        m5.metric("Yield Elasticity", f"{risk.price_elasticity_to_yield}")

        grid = compute_price_yield_curve(
            bond, settle_dt, list(range(100, 1501, 50)), calendars_dir=data_dir
        )
        st.line_chart(grid, x="yield_pct", y=["clean_price", "dirty_price"])

    with tab_batch:
        sample_bonds_path = data_dir / "sample_bonds.json"
        sample_curve_path = data_dir / "sample_curve.json"
        if sample_bonds_path.exists() and sample_curve_path.exists():
            from bondengine.batch import evaluate_cases

            cases = load_bonds_file(sample_bonds_path)
            curve = load_curve_file(sample_curve_path)
            recs = evaluate_cases(cases, calendars=cal_reg, curve=curve, mode="both")
            st.dataframe([
                {
                    "bond_id": r.bond_id,
                    "yield": str(r.yield_rate),
                    "clean": str(r.clean_price),
                    "dirty": str(r.dirty_price),
                    "mod_dur": str(r.modified_duration),
                    "z_spread": str(r.z_spread),
                }
                for r in recs
            ])

    with tab_elasticity:
        sample_book_path = data_dir / "sample_orderbook.json"
        sample_bonds_path = data_dir / "sample_bonds.json"
        if sample_book_path.exists() and sample_bonds_path.exists():
            book = load_orderbook_file(sample_book_path)
            cases = load_bonds_file(sample_bonds_path)
            ref = next((c.bond for c in cases if c.bond.bond_id == book.bond_id), None)
            elast_res = analyze_order_book_demand(book, ref, calendar=cal_reg.get("IN_RBI"))
            st.write(
                {
                    "clearing_price": str(elast_res.clearing_price),
                    "clearing_yield": str(elast_res.clearing_yield),
                    "ols_elasticity": elast_res.ols_fit.elasticity if elast_res.ols_fit else None,
                    "empirical_point_elasticity": elast_res.empirical_point_elasticity,
                }
            )
            st.line_chart(
                [{"price": lvl.price, "cumulative_quantity": lvl.cumulative_quantity} for lvl in elast_res.demand_curve],
                x="price",
                y="cumulative_quantity",
            )


if __name__ == "__main__":
    run_streamlit_app()
