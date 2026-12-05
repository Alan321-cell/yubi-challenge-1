# Problem 1 — High-Precision Bond Pricing Engine

A deterministic, high-throughput fixed-income pricing, risk, yield-curve, and price-elasticity-of-demand engine built for the **Yubi Engineering Campus Challenge**.

## One-Command Execution

Run end-to-end (builds/syncs locked Python 3.12 runtime and evaluates all sample bonds, zero curve, and order-book demand elasticity in ~1 second):

```bash
make run
```

Or run completely offline inside the production container (pinned by tag + OCI digest and SHA-256 package hashes):

```bash
docker build -t yubi-p1 . && docker run --rm --network=none yubi-p1
```

---

## Architecture

```mermaid
flowchart LR
    A["Input JSON / CSV (data/)<br/>parse_float=Decimal"] --> B["Pydantic v2 Validators<br/>BondTermSheet / Curve / Book"]
    B --> C["Conventions & Schedule<br/>Rational Day Counts + JSON Calendars"]
    C --> D["Decimal Reference Path<br/>prec=34 ROUND_HALF_EVEN"]
    C --> E["NumPy Vectorized Fast Path<br/>float64 SoA + Worker Sharding"]
    D --> F["Yield Solver, Risk & Z-Spread<br/>Bracketed Newton + Bisection"]
    F --> G["Price Elasticity of Demand<br/>Order-Book OLS + ModDur * y"]
    E --> H["Deterministic Report<br/>Sorted JSON/CSV + SHA-256"]
    D --> H
    G --> H
```

```text
[JSON/CSV Inputs (parse_float=Decimal)]
   ├──► [CalendarRegistry & DayCount (Fraction)] ──► [Coupon/Amort Schedule]
   │         │
   │         ├──► [Exact Decimal Engine (prec=34)] ──► [Yield / Risk / Z-Spread]
   │         │                                                │
   │         └──► [NumPy Vectorized Batch + Sharding] ────────┤
   │                                                          ▼
   └──► [Order Book + Target Size] ──► [OLS Elasticity & Clearing Yield]
                                                              │
                                                              ▼
                                     [Deterministic Sorted Output + SHA-256]
```

## Module Map & Tech Stack Rationale

| Component / Tool | Purpose | Why Chosen |
| :--- | :--- | :--- |
| **Python 3.12 + `uv`** | Runtime & dependency locking (`uv.lock`, hashed `requirements*.lock`) | Reproducible multi-platform SHA-256 package pinning and explicit 3.12 toolchain isolation. |
| **`decimal.Decimal`** (`prec=34`) | Exact reference pricing, accrued, solver, risk, curve | Eliminates IEEE-754 float drift on monetary amounts (`config.py` single context). |
| **`numpy` (float64)** | Vectorized batch pricing & root-finding (`batch.py`) | ~1,570x speedup over per-bond Decimal loops while agreeing within `<= 1e-8` per 100 face. |
| **`pydantic` v2** | Strict schema validation (`instruments.py`, `curve.py`, `demand.py`) | Rejects float leakage, NaNs, bad dates, and mismatched amortization upfront. |
| **`pytest`, `hypothesis`, `pytest-cov`, `pytest-benchmark`** | Unit, property-based invariant, parity, and scale testing | Empirically verifies financial identities and randomized edge cases (F1–F12). |
| **`ruff` & `mypy --strict`** | Static linting and strict type verification | Enforces clean modular interfaces and zero untyped numeric boundaries. |
| **`streamlit` (`[ui]` extra)** | Optional interactive single-bond, curve, and elasticity UI (`ui_app.py`) | Isolated in optional extras so core `make run`, `make test`, and Docker never depend on it. |

### Source Layout
- `src/bondengine/config.py`: Canonical `DECIMAL_CONTEXT` (`prec=34`, `ROUND_HALF_EVEN`), quantizers, tolerances, seed.
- `src/bondengine/errors.py`: Typed exception hierarchy (`ValidationError`, `ScheduleError`, `ConvergenceError`, `CurveError`, `ElasticityError`).
- `src/bondengine/conventions/`: Exact `fractions.Fraction` day counts (`daycount.py`), data-driven JSON holiday calendars (`calendars.py`), business-day rolls (`business_day.py`).
- `src/bondengine/schedule.py`: Deterministic forward/backward schedules with EOM rules, short/long stubs, and ex-coupon dates.
- `src/bondengine/instruments.py` & `cashflows.py`: Fixed-rate bullet, zero-coupon, and amortizing cash flows & accrued interest.
- `src/bondengine/pricing.py` & `yield_solver.py`: Street-convention `Decimal` pricing and safeguarded Newton-Raphson + bisection YTM solver.
- `src/bondengine/risk.py` & `curve.py`: Analytic Macaulay/Modified duration, convexity, DV01, log-linear discount curve, and Z-spread solver.
- `src/bondengine/demand.py`: Order-book cumulative demand curve, constant-elasticity log-log OLS with Student-$t$ 95% CI, clearing price/yield, and marginal price impact.
- `src/bondengine/batch.py`, `io.py`, `report.py`, `cli.py`: Bounded-chunk NumPy batch engine with deterministic `spawn` sharding, JSON/CSV loaders, and SHA-256 report serializer.

---

## Commands & Feeding Custom Out-of-Sample Data

```bash
make setup    # Install Python 3.12 and sync locked dev dependencies
make run      # Sync runtime env and run full pipeline -> outputs/results.json
make test     # Run full pytest + Hypothesis suite with coverage report
make lint     # Run ruff check and strict mypy type checking
make bench    # Run 1k / 100k / 1M & 1/2/4/8-worker scaling benchmarks -> outputs/benchmarks.json
make ui       # Launch optional Streamlit interactive app (requires [ui] extra)
make clean    # Remove caches and generated outputs
```

To evaluate custom out-of-sample bonds, curves, holiday calendars, or order books:

```bash
uv run --locked python -m bondengine \
  --bonds path/to/bonds.csv \
  --curve path/to/curve.json \
  --orderbook path/to/orderbook.json \
  --calendars-dir path/to/calendars_dir \
  --workers 4 \
  --output outputs/custom_results.json
```

---

## Stated Modeling Assumptions

### Conventions
- **Regular vs. stub coupons**: Regular periods pay contractual `outstanding * coupon_rate / frequency` under every day-count convention; only stub periods and accrued interest prorate via the day-count fraction.
- **Discounting & final period**: Remaining cash flows discount as `(1 + y / f)^(-f * t)` down to maturity, with no simple-interest switch in the final period.
- **EOM default**: `end_of_month` defaults to `False` (coupons fall on the same day of month as maturity); set `true` to roll month-end maturities to month-end.
- **First-period fraction (`30/360` additivity & street discounting)**: For regular periods on EOM and non-EOM schedules, the first-period year fraction is `w = (DCF_remaining / DCF_full_period) / f` with `DCF_full_period = DCF(accrual_start, accrual_end)`. For `30/360 US` and `30E/360` regular periods, `DCF_remaining = DCF_full_period - DCF(accrual_start, settlement)` (`remaining = full - accrued`) so accrued + remaining always equals the full period; other conventions use `DCF(settlement, accrual_end)`.
- **QuantLib 1.44 parity check (`tools/quantlib_parity.py`)**: All five day counts match QuantLib across `20,000` random pairs (`0` diff for 30/360/ACT360/ACT365F, `<= 1.42e-14` for ISDA). Regular mid-month bond prices match QuantLib to `<= 4.12e-13` for `ACT/ACT ICMA`, `30/360 US`, and `30E/360` (`0 / 200` and `0 / 3,000` targeted stress bonds differ above `1e-9`). QuantLib's default `FixedRateBond` pays day-count-based coupons for `ACT/360` and `ACT/365F` so default prices differ, but with explicit flat `100 * coupon / freq` coupons and ISMA discounting the engine matches QuantLib to `6e-13` (`0 / 200 > 1e-9`). ACT/ACT ISDA differs from QuantLib by up to 5.5e-3 per 100 face on 56 of 200 test bonds (every one with a current coupon period crossing a calendar-year boundary). Cause established: the engine weights the first fractional period by ISDA fractions, ISDA(settle,next)/ISDA(last,next), while QuantLib uses a plain day ratio, days(settle,next)/days(last,next). An independent rewrite of the engine's formula matches the engine to 4.5e-13 and matches QuantLib's prices when the day ratio is used (1.7e-13). Accrued interest matches to 1e-14. The engine's choice keeps accrued + remaining fractions additive to one period. Switching to the day ratio is a one-line change in compute_remaining_flows_and_times and would change ISDA bond prices.

1. **Price Elasticity of Demand (Dual Implementation)**:
   - *(a) Primary / Secondary Order-Book Elasticity* (`demand.py`): Fits $Q = Q_0 (P/P_0)^{\varepsilon}$ via OLS on $(\ln P, \ln Q)$ across empirical cumulative demand tiers with Student-$t$ 95% confidence interval; also computes empirical secant step elasticity $\varepsilon(P^*) = (P^*/Q^*)(dQ/dP)$, highest clearing price $P^*$ achieving $Q(P^*) \ge Q_{\text{target}}$, clearing yield $y^*$ via `solve_yield_from_price`, and marginal price impact $dP/dQ$.
   - *(b) Yield-to-Price Sensitivity* (`risk.py`): Computes analytic bond price elasticity to yield $\varepsilon_y = (dP/dy)(y/P_{\text{dirty}}) = -\text{ModifiedDuration} \cdot y$.
2. **Street-Convention Periodic Discounting & Rounding**:
   - Coupon-bearing bonds discount remaining flows at $t_k = w + (k-1)/f$ under frequency $f$, where $w = (\text{DCF}_{\text{rem}} / \text{DCF}_{\text{period}}) / f$ for regular periods ($w = \text{DCF}_{\text{rem}}$ for stubs); zero-coupon bonds use $P = \text{Face}/(1 + y/f)^{f t}$ (`zero_compounding_frequency=2` default).
   - Intermediate math never rounds under `prec=34, ROUND_HALF_EVEN`; outputs round strictly at reporting boundaries (prices/accrued `6 dp`, cash `2 dp`, yields/Z-spread `8 dp`).
3. **Curve Extrapolation & Z-Spread**: Log-linear discount factor interpolation with constant forward extrapolation beyond the longest pillar; Z-spread uses continuous compounding $e^{-s t_k}$.

## Known Limitations

- Supports **fixed-rate bullet, zero-coupon, and deterministic amortizing** instruments; floating-rate notes, step-up coupons, embedded call/put options (OAS/YTW), Nelson-Siegel parametric fitting, and key-rate durations are deferred as future work.
- **End-to-end schedule bottleneck on uncached term sheets**: Across 10,000 cloned real sample cases (3-run median, 1 worker, Ryzen 5 6600H), `cases_to_vectorized_input` runs at `1,680.9 bonds/s` (`5.949s`) and `price_vectorized_batch` at `40,205.0 bonds/s` (`0.249s`), giving `1,554.0 bonds/s` (`6.435s`) for `evaluate_cases(mode="numpy")` because schedule construction is the end-to-end bottleneck.
- Windows `ProcessPoolExecutor` uses `spawn` semantics; as measured in `make bench`, process startup and IPC serialization exceed compute below ~300k bonds (`0.50x` at 100k vs `1.74x` at 1M on 4 workers).
- Docker build/run is verified by the CI workflow after pushing to GitHub; if Docker Desktop is not running locally, run `docker build -t yubi-p1 . && docker run --rm --network=none yubi-p1` in a Docker-enabled host.
