**Submission Header:** Problem 1 - High-Precision Bond Pricing Engine
**Candidate Name:** [PLACEHOLDER - human fills]
**Institution & Roll Identifier:** [PLACEHOLDER - College Name | Roll Number]
**GitHub Repository Link:** [PLACEHOLDER]
**Target Commit Hash:** [PLACEHOLDER - 7 to 40 char SHA]

## 1. Problem Definition
Institutional debt platforms require a deterministic, high-throughput bond pricing engine handling heterogeneous term sheets, day-count conventions, holiday calendars, yield curves, and demand elasticity while remaining immune to floating-point drift and solver divergence.

## 2. Solution Approach with Usecase
1. Submit term sheets (JSON/CSV), zero curves, holiday calendars, and order books via `make run` or `python -m bondengine --bonds ... --workers N`.
2. Pydantic v2 validates inputs (`parse_float=Decimal` blocks float leakage).
3. Exact schedules and rational day counts feed a dual-path engine: a 34-digit `Decimal` reference path (valuation, risk, Z-spread, clearing yield) paired with a vectorized NumPy `float64` batch path.
4. Results serialize canonically (sorted by `bond_id`, fixed decimals, zero timestamps) with an output SHA-256 hash.

**Decision Trade-off:** Separating `Decimal` accuracy from `NumPy` throughput costs extra code surface but guarantees `<= 1e-8` parity alongside a 1,569x speedup.

## 3. User Interface Design
Includes a structured terminal summary report (prices, YTM, risk, Z-spread, parity error, demand elasticity, SHA-256) and a decoupled optional Streamlit app (`src/bondengine/ui_app.py`, `[ui]` extra) for interactive price-yield curves, batch inspection, and order-book demand plots.

## 4. System Architecture & Technical Approach
- **Conventions & Schedules (`conventions/`, `schedule.py`):** Day counts (`30/360 US` w/ Feb EOM, `30E/360`, `ACT/360`, `ACT/365F`, `ACT/ACT ISDA`, `ACT/ACT ICMA`) use exact integer `fractions.Fraction` arithmetic converted once under `DECIMAL_CONTEXT` (`prec=34, ROUND_HALF_EVEN`). Anchor-relative `add_months` avoids Feb-28/31 drift; holidays load from `data/holidays_*.json`.
- **Pricing, Solver & Risk (`pricing.py`, `yield_solver.py`, `risk.py`, `curve.py`):** Street-convention discounting $P = \sum \text{CF}_k (1+y/f)^{-f t_k}$ with analytic $P', P''$. YTM and continuous Z-spread ($e^{-s t_k}$ over log-linear DF curves) solve via bracketed Newton-Raphson with bisection fallback.
- **Price Elasticity of Demand (`demand.py`, `risk.py`):** Supports both (a) order-book OLS fit $Q = Q_0 (P/P_0)^\varepsilon$ with Student-$t$ 95% CI, empirical step elasticity, clearing price/yield (`solve_yield_from_price`), and $dP/dQ$; and (b) price-to-yield elasticity $-\text{ModDur} \cdot y$.
- **Batch Engine (`batch.py`):** Structure-of-Arrays `float64` chunks (32k rows) with `spawn` multiprocessing reassembled by original index.

## 5. Invariants, Concurrency & Edge Conditions
Proven automatically across 50 pytest/Hypothesis tests:
- Round-trip `price(yield(price))` within `1e-10` from `-5%` to `+80%` yields.
- Dirty = Clean + Accrued (`<= 1e-9`), par clean == 100 on coupon dates, strict monotonicity ($P'<0$) and convexity ($P''>0$).
- Decimal vs NumPy parity `<= 1e-8` per 100 face across 10,000+ random bonds.
- Byte-identical SHA-256 hashes across repeated runs, shuffled inputs, chunk sizes, and 1/2/4/8 workers.
- Edge cases: leap EOM (Feb 29, 1900 vs 2000), short/long stubs, ex-coupon negative accrued, matured bonds, 100Y duration, single CF, negative yields, empty/single-tier/undersubscribed books, and typed validation errors.

## 6. Empirical Benchmarks & Performance Metrics
**Environment (`benchmarks/results_windows_ryzen5_6600h.json`):** AMD Ryzen 5 6600H (6C/12T), 15.24 GB RAM, Windows 11, Python 3.12.16, NumPy 2.5.5, seed `20261204` (50% yield-quoted / 50% clean-price-quoted, 2–20 periods):
- **Decimal (1k):** `133.4 bonds/s` (`7.497s`; p50 `7.181 ms`, p95 `16.200 ms`, p99 `19.587 ms`).
- **NumPy (1k / 100k / 1M, 1w):** `209,354 bonds/s` (`4.78 ms`, **1,569.4x speedup**), `187,531 bonds/s` (`0.533s`, p99 `539.6 ms`), `195,074 bonds/s` (`5.126s`, p99 `5.149 s`).
- **Worker Scaling (100k):** `1w=0.511s`, `2w=1.077s (0.50x)`, `4w=1.061s (0.50x)`, `8w=1.121s (0.48x)` (`spawn` IPC > compute).
- **Worker Scaling (1M):** `1w=5.110s`, `2w=3.971s (1.29x)`, `4w=2.951s (1.74x, 338,868 bonds/s)`, `8w=2.981s (1.72x)`.
- **Sample Pipeline:** `make run` processes 36 heterogeneous bonds + curve + orderbook in `582.40 ms` (Output SHA-256 `df4690d10d14a6eb44369b13ca47cf4ad0091dd6983a6e503347d25d8884730b`, `EOM-LEAP-FEB29=100.000000`, `max |diff| = 7.816e-13`; `clearing_price=99.20`, `clearing_yield=0.07364442`, OLS $\hat{\varepsilon}=-16.1507$, 95% CI `[-17.5470, -14.7544]`).

## 7. Trade-Off Analysis & Scalability Limits
Pure-Python `Decimal` enforces audit precision at ~1,570x lower speed than NumPy; `spawn` pickling (344.29 MiB measured IPC payload across 31 chunks at 1M rows) caps scaling past 4 workers. **At 10x scale (10M bonds):** (1) replace IPC pickling with `multiprocessing.shared_memory`/Arrow buffers, (2) move `evaluate_vectorized_chunk` to a Rust/PyO3 SIMD kernel, and (3) stream columnar Parquet via persistent worker pools.

## 8. AI Assistance Audit Log
**Tools:** Antigravity IDE `44.9.1` (`gemini-4-hydrogen-xhigh`), verified via `pytest`, `hypothesis`, `mypy --strict`, `ruff`, and stdlib checks.
- **Regular Coupons Under EOM (`AI_LOG` Entry 3):** Independent stdlib check on Bond (d) (`2019-02-28..2029-02-28`, 5% semi-annual `30E/360`, settle `2025-03-15`, y `4.4%`) exposed a `+1.5e-4` dirty mismatch (`102.389192` vs `102.389042`) from two partly cancelling effects: EOM rolling (`w=165/364` vs `163/360`, `-2.31e-3` to `102.386730`) and `coupon = outstanding*c*DCF` paying alternating `2.527778`/`2.472222` instead of `2.5` (`+2.46e-3`, mispricing `EOM-LEAP-FEB29` below par). Fixed `cashflows.py` (`outstanding*c/f` for regular periods, `DCF` only for stubs/accrued, preserving `accrual_fraction` for `w`) and `schedule.py` anchor alignment; added `<1e-9` Bond (d) and 6-convention EOM tests.
- **Context Truncation (`AI_LOG` Entry 1):** Replaced unary `-x`/`+=` (global `prec=28`) with `DECIMAL_CONTEXT.minus`/`.add` (`prec=34`), fixing `5.9e-28` drift.
