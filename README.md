# Problem 1 — High-Precision Bond Pricing Engine

![CI](https://github.com/Alan321-cell/yubi-challenge-1/actions/workflows/ci.yml/badge.svg)

A deterministic, high-throughput fixed-income pricing, risk, yield-curve, and order-book demand elasticity engine built for the **Yubi Engineering Campus Challenge**.

Design write-up: [SUBMISSION.md](SUBMISSION.md). AI usage log: [AI_LOG.md](AI_LOG.md).

## Submission Details

- Candidate: Alan Pramod
- Institution & Roll Number: VIT Bhopal University | 23BSA10149
- Problem: Problem 1 - High-Precision Bond Pricing Engine
- Repository: https://github.com/Alan321-cell/yubi-challenge-1
- Code commit (CI-verified): 1b3248b2d419bf308155d1b90dee23efb2ab8012 (later commits change documentation only; src/ and tests/ are identical)

---

## Quick Start

Single command: `make run` (about 1 s of compute; the first run also builds the locked environment (about 10-15 s)):

```bash
make run
```

As an alternative, run completely offline inside the production container (pinned by tag + OCI digest and SHA-256 package hashes):

```bash
docker build -t yubi-p1 . && docker run --rm --network=none yubi-p1
```

Expected result: evaluates all `36` sample bonds against the sample discount curve (`IN_CORP_AAA_BENCHMARK`) and order book (`outputs/results.json`), producing deterministic output SHA-256 `df4690d10d14a6eb44369b13ca47cf4ad0091dd6983a6e503347d25d8884730b`. The container build and offline run are verified in CI on Linux (see the CI badge); if Docker Desktop is not installed or running locally, run the Docker command on any Docker-enabled host.

---

## Features

- **Exact `Decimal` financial oracle (`prec=34`, `ROUND_HALF_EVEN`)**: street-convention clean/dirty pricing, accrued interest, safeguarded Newton-Raphson + bisection YTM solver, analytic Macaulay/modified duration, convexity, DV01, yield elasticity, log-linear discount curve, and continuous Z-spread.
- **Vectorized NumPy batch engine**: Structure-of-Arrays (`float64`) evaluation with bounded 32k-row chunking and index-preserving `spawn` multiprocessing with parity within `1e-8` per `100` face on tested workloads against `Decimal`.
- **Six exact rational (`fractions.Fraction`) day counts & JSON holiday calendars**: `30/360 US` (with Feb EOM), `30E/360`, `ACT/360`, `ACT/365F`, `ACT/ACT ISDA`, and `ACT/ACT ICMA`; data-driven `IN_RBI` and `US_SIFMA` holiday calendars plus `WEEKEND_ONLY` fallback; forward/backward schedules, EOM rolling, short/long stubs, and ex-coupon periods.
- **Three instrument types & strict I/O**: `FIXED_BULLET`, `ZERO_COUPON`, and `AMORTIZING` bonds; JSON (`parse_float=Decimal` blocking Python `float` leakage) and CSV ingestion; canonical sorted outputs verified by SHA-256.
- **Order-book demand elasticity**: empirical cumulative demand curve, constant-elasticity log-log OLS with Student-`t` 95% confidence interval, empirical secant step elasticity, clearing price and clearing yield, and marginal price impact (`dP/dQ`), paired with analytic yield sensitivity.
- **Decoupled optional Streamlit UI**: interactive pricer, batch viewer, and demand curve visualization isolated in the `[ui]` extra.

---

## Architecture

```mermaid
flowchart LR
    A["Inputs: JSON / CSV, Curve, Order Book"] --> B["Calendars & Day Counts (Fraction)"]
    B --> C["Coupon & Amortization Schedule"]
    C --> D["Decimal Engine (prec=34)"]
    C --> E["NumPy Batch Engine (float64 SoA)"]
    D --> F["Risk, Z-Spread Curve & Elasticity"]
    E --> G["Deterministic Output (Sorted JSON/CSV + SHA-256)"]
    D --> G
    F --> G
```

---

## Module Map

| Component / Tool | Purpose | Why Chosen |
| :--- | :--- | :--- |
| **Python 3.12 + `uv`** | Runtime & dependency locking (`uv.lock`, hashed `requirements*.lock`) | Reproducible multi-platform SHA-256 package pinning and explicit 3.12 toolchain isolation. |
| **`decimal.Decimal`** (`prec=34`) | Exact reference pricing, accrued, solver, risk, curve | Eliminates IEEE-754 float drift on monetary amounts (`config.py` single context). |
| **`numpy` (`float64`)** | Vectorized batch pricing & root-finding (`batch.py`) | ~1,570x kernel-only speedup over per-bond Decimal (end-to-end gain is lower; see [Large batches](#large-batches)), with parity within `1e-8` per `100` face on tested workloads. |
| **`pydantic` v2** | Strict schema validation (`instruments.py`, `curve.py`, `demand.py`) | Rejects float leakage, NaNs, bad dates, and mismatched amortization upfront. |
| **`pytest`, `hypothesis`, `pytest-cov`, `pytest-benchmark`** | Unit, property-based invariant, parity, and scale testing | Empirically verifies financial identities and randomized edge cases via invariant tests. |
| **`ruff` & `mypy --strict`** | Static linting and strict type verification | Enforces clean modular interfaces and zero untyped numeric boundaries. |
| **`streamlit` (`[ui]` extra)** | Optional interactive single-bond, curve, and elasticity UI (`ui_app.py`) | Isolated in optional extras so core `make run`, `make test`, and Docker never depend on it. |

### Source Layout

- `src/bondengine/config.py`: Canonical `DECIMAL_CONTEXT` (`prec=34`, `ROUND_HALF_EVEN`), quantizers, tolerances, seed.
- `src/bondengine/errors.py`: Typed exception hierarchy (`ValidationError`, `ScheduleError`, `ConvergenceError`, `CurveError`, `ElasticityError`).
- `src/bondengine/conventions/`: Exact `fractions.Fraction` day counts (`daycount.py`), data-driven JSON holiday calendars (`calendars.py`), business-day rolls (`business_day.py`).
- `src/bondengine/schedule.py`: Deterministic forward/backward schedules with EOM rules, short/long stubs, and ex-coupon dates.
- `src/bondengine/instruments.py` & `cashflows.py`: Fixed-rate bullet, zero-coupon, and amortizing cash flows & accrued interest.
- `src/bondengine/pricing.py` & `yield_solver.py`: Street-convention `Decimal` pricing and safeguarded Newton-Raphson + bisection YTM solver.
- `src/bondengine/risk.py` & `curve.py`: Analytic Macaulay/Modified duration, convexity, DV01, yield elasticity, log-linear discount curve, and Z-spread solver.
- `src/bondengine/demand.py`: Order-book cumulative demand curve, constant-elasticity log-log OLS with Student-`t` 95% CI, clearing price/yield, and marginal price impact.
- `src/bondengine/batch.py`, `io.py`, `report.py`, `cli.py`: Bounded-chunk NumPy batch engine with deterministic `spawn` sharding, JSON/CSV loaders, and SHA-256 report serializer.
- `src/bondengine/ui_app.py`: Optional Streamlit UI (`make ui`).

---

## Results

### Test Suite & Sample Pipeline Verification

- **`67` tests passing (`make test`), `91%` coverage** (`ruff check` and `mypy --strict` clean via `make lint`), combining unit tests, closed-form/ICMA textbook fixtures (`tests/fixtures/external_bond_references.json`), CLI robustness tests (`tests/test_cli_robustness.py`), zero-time NumPy flow regression tests (`tests/test_numpy_zero_time_flow.py`), and property-based invariant tests verifying:
  - Price/yield solver round-trip within `1e-10` from `-5%` to `+80%` yields.
  - `dirty = clean + accrued` (`<= 1e-9`), par clean price `== 100` on coupon dates, strict price monotonicity (`P'(y) < 0`), and convexity (`P''(y) > 0`).
  - `Decimal` vs `NumPy` batch parity `<= 1e-8` per `100` face across `10,000+` random bonds.
  - Byte-identical SHA-256 output across repeated runs, shuffled inputs, chunk sizes, and `1` / `2` / `4` / `8` workers.
  - `30/360` regular-period `accrued + remaining == full period` additivity (`tests/test_thirty_360_additivity.py`).

  A separate one-off run of all 49 documented schema values (not part of the test suite) was accepted by the CLI.
- **Sample run (`make run`, `36` bonds + zero curve + order book)**:
  - `EOM-LEAP-FEB29` prices at exact `100.000000`, `Decimal` vs `NumPy` `max|diff| = 7.816e-13`.
  - Order book: `clearing_price = 99.20`, `clearing_yield = 0.07364442`, OLS elasticity `-16.1507` (95% Student-`t` CI `[-17.5470, -14.7544]`).
  - Output SHA-256: `df4690d10d14a6eb44369b13ca47cf4ad0091dd6983a6e503347d25d8884730b`.

### QuantLib 1.44 Parity (`tools/quantlib_parity.py`)

`QuantLib-Python` is excluded from the locked runtime/dev environments to avoid heavy C++ wheel constraints (`tools/verify_quantlib.py` skips cleanly when QuantLib is absent); CI runs `tools/quantlib_parity.py` on Ubuntu with `QuantLib==1.44`. Reproduce with tools/quantlib_parity.py; CI uploads the report as an artifact.

| Convention | What Was Compared | Result | Note |
| :--- | :--- | :--- | :--- |
| `30/360 US`, `30E/360`, `ACT/360`, `ACT/365F` (day counts) | Year fractions on `20,000` random date pairs | `0` max diff (`0 / 20,000` > `1e-12`) | Exact rational agreement (`fractions.Fraction`). |
| `ACT/ACT ISDA` (day count) | Year fractions on `20,000` random date pairs | `<= 1.42e-14` max diff (`0 / 20,000` > `1e-12`) | Matches QuantLib to machine epsilon. |
| `ACT/ACT ICMA`, `30/360 US`, `30E/360` (bond prices) | `200` regular mid-month fixed-rate bonds vs QuantLib `FixedRateBond` | `<= 4.12e-13` per `100` face (`0 / 200` > `1e-9`) | Matches default QuantLib `FixedRateBond` cleanly. |
| `30/360 US`, `30E/360` (month-end stress bonds) | `3,000` targeted regular bonds settling on days `{28, 29, 30, 31}` | `0 / 3,000` > `1e-9` | Enforces `remaining = full - accrued` so `accrued + remaining` equals one full period. |
| `ACT/360`, `ACT/365F` (bond prices) | `200` fixed-rate bonds vs explicit flat `100 * coupon / freq` legs with ISMA discounting | `<= 6e-13` per `100` face (`0 / 200` > `1e-9`) | QuantLib's default `FixedRateBond` pays day-count-prorated coupons for `ACT/360` and `ACT/365F`, so default `FixedRateBond` prices differ; flat coupons align both engines. |
| `ACT/ACT ISDA` (bond prices & accrued) | `200` fixed-rate bonds with flat `100 * coupon / freq` coupons and ISMA discounting | Up to `5.5e-3` price diff on `56 / 200` bonds; accrued matches to `1e-14` | Every differing bond has a current coupon period crossing a calendar-year boundary. |

**ISDA residual cause (`tools/quantlib_parity.py`)**: ACT/ACT ISDA differs from QuantLib by up to `5.5e-3` per `100` face on `56` of `200` test bonds (every one with a current coupon period crossing a calendar-year boundary). Cause established: the engine weights the first fractional period by ISDA fractions, `ISDA(settle, next) / ISDA(last, next)`, while QuantLib uses a plain day ratio, `days(settle, next) / days(last, next)`. An independent rewrite of the engine's formula matches the engine to `4.5e-13` and matches QuantLib's prices when the day ratio is used (`1.7e-13`). Accrued interest matches to `1e-14`. The engine's choice keeps accrued + remaining fractions additive to one period. Switching to the day ratio is a one-line change in `compute_remaining_flows_and_times` and would change ISDA bond prices.

### Benchmarks (Kernel-Only vs End-to-End)

**Measured machine (`benchmarks/results_windows_ryzen5_6600h.json`)**: AMD Ryzen 5 6600H (`6C / 12` logical CPUs), `15.24 GB` RAM, Windows 11 (`Windows-11-10.0.26200-SP0`, `AMD64`), Python `3.12.16`, NumPy `2.5.5`, seed `20261204` (`50%` yield-quoted / `50%` clean-price-quoted, `2–20` semi/annual/quarterly periods).

#### Kernel-Only (`make bench`, pre-built synthetic SoA batches)

| Benchmark | Workers | Throughput | Latency / Median Time | Notes |
| :--- | :--- | :--- | :--- | :--- |
| Decimal baseline (`1k` bonds) | `1` | `133.4 bonds/s` | `7.497 s` total (`p50=7.181 ms`, `p95=16.200 ms`, `p99=19.587 ms`) | 34-digit pure-Python oracle |
| NumPy kernel (`1k` bonds) | `1` | `209,354 bonds/s` | `4.78 ms` median (`p99=4.92 ms`) | **`1,569.4x` kernel-only speedup** vs Decimal `1k` |
| NumPy kernel (`100k` bonds) | `1` | `187,531 bonds/s` | `0.533 s` median (`p99=539.6 ms`) | Serial NumPy batch |
| NumPy worker scaling (`100k`) | `1` / `2` / `4` / `8` | `195.6k` / `92.8k` / `94.3k` / `89.2k bonds/s` | `0.511 s` / `1.077 s` (`0.50x`) / `1.061 s` (`0.50x`) / `1.121 s` (`0.48x`) | `spawn` + IPC overhead exceeds compute at 100k |
| NumPy kernel (`1M` bonds) | `1` | `195,074 bonds/s` | `5.126 s` median (`p99=5.149 s`) | Single-process baseline |
| NumPy worker scaling (`1M`) | `1` / `2` / `4` / `8` | `195.7k` / `251.8k` / `338.9k` / `335.5k bonds/s` | `5.110 s` / `3.971 s` (`1.29x`) / `2.951 s` (`1.74x`) / `2.981 s` (`1.72x`) | `344.29 MiB` IPC across `31` chunks |

#### End-to-End (including schedule construction, solvers, and I/O)

| Workload | Mode & Workers | Observed Runtime / Throughput | Bottleneck / Scope |
| :--- | :--- | :--- | :--- |
| `36` sample bonds (`make run`) | `--engine both`, `1` worker | `~0.6 s` CLI time (`~3 s` including env check) | Full pipeline + curve + order book + SHA-256 report |
| `10,000` cloned real sample cases (Ryzen 5 6600H, 3-run median) | `evaluate_cases(mode="numpy")`, `1` worker | `1,554.0 bonds/s` (`6.435 s`) total | `cases_to_vectorized_input`: `1,680.9 bonds/s` (`5.949 s`); `price_vectorized_batch`: `40,205.0 bonds/s` (`0.249 s`) |
| `500` mixed unseen bonds (incl. `30Y` monthly) | `--engine both --curve`, `1` / `4` workers | `43 s` (`1w`) / `16 s` (`4w`) | Default `--engine both` runs the 34-digit `Decimal` pricing, risk, and Z-spread path on every bond |
| `50,000` mixed unseen bonds | `--engine numpy --no-curve`, `1` / `4` workers | `~98 s` (`1w`) / `~94 s` (`4w`) | Serial Python schedule construction dominates while only the NumPy kernel shards across workers |

---

## Interactive UI Screenshots (`make ui`)

The Streamlit demo app (`src/bondengine/ui_app.py`) is packaged strictly as an optional `[ui]` extra (`make ui`); all charts and tables below render **synthetic sample data** bundled under `data/`.

| Single Bond Pricer | Batch & Curve Valuation |
| :---: | :---: |
| ![Single Bond Pricer on synthetic default inputs](docs/images/ui_single_bond.png) | ![Batch & Curve Valuation across all 36 synthetic sample bonds](docs/images/ui_batch.png) |
| *Optional UI (`make ui`): Single Bond Pricer on synthetic default bond inputs, showing five metrics and the price-yield chart.* | *Optional UI (`make ui`): Batch & Curve Valuation table across all 36 synthetic sample bonds (`data/sample_bonds.json`, `data/sample_curve.json`).* |

![Price Elasticity of Demand on synthetic sample order book](docs/images/ui_elasticity.png)
*Optional UI (`make ui`): Order-book demand elasticity metrics and cumulative demand curve from synthetic sample order book (`data/sample_orderbook.json`).*

---

## Input schema

### JSON Bond File (`BondEvaluationCase`)
Accepts either a JSON list (`[...]`) or `{"bonds": [...]}`. Each entry rejects unknown keys (`extra="forbid"`) and contains:
- `bond`: term sheet object (`BondTermSheet`, `extra="forbid"`):
  - `bond_id`: non-empty, non-whitespace string (required, unique per file).
  - `instrument_type`: `"FIXED_BULLET"` (default), `"ZERO_COUPON"`, or `"AMORTIZING"` (must be exact uppercase; lowercase variants are rejected).
  - `face_value`: positive decimal (default `"100"`).
  - `coupon_rate`: non-negative decimal (default `"0"`; must equal `0` for `ZERO_COUPON`).
  - `issue_date`, `maturity_date`: ISO-8601 date strings with `maturity_date > issue_date` (required).
  - `frequency` (required): string (`"ZERO"`, `"ZERO_COUPON"`, `"AT_MATURITY"`, `"ANNUAL"`, `"SEMI_ANNUAL"`, `"SEMIANNUAL"`, `"QUARTERLY"`, `"MONTHLY"`, case-insensitive with `-`/space normalized to `_`) or integer (`0`, `1`, `2`, `4`, `12`). `ZERO_COUPON` must use `ZERO`/`0`; other instruments cannot.
  - `day_count` (required, normalized case-insensitively with `_`/`-`/repeated whitespace collapsed to single spaces):
    - `30/360 US`: `"30/360 US"`, `"30/360"`, `"30U/360"`, `"30 360 US"`, `"THIRTY 360 US"`
    - `30E/360`: `"30E/360"`, `"30E 360"`, `"EUROBOND BASIS"`
    - `ACT/360`: `"ACT/360"`, `"ACTUAL/360"`, `"ACT 360"`
    - `ACT/365F`: `"ACT/365F"`, `"ACT/365 FIXED"`, `"ACTUAL/365 FIXED"`, `"ACTUAL/365F"`, `"ACT/365"`
    - `ACT/ACT ISDA`: `"ACT/ACT ISDA"`, `"ACTUAL/ACTUAL ISDA"`, `"ACT/ACT"`
    - `ACT/ACT ICMA`: `"ACT/ACT ICMA"`, `"ACTUAL/ACTUAL ICMA"`
  - `business_day_convention`: `"MODIFIED_FOLLOWING"` (default; aliases `"MOD_FOLLOWING"`, `"MODFOLLOWING"`), `"UNADJUSTED"` (alias `"NONE"`), `"FOLLOWING"`, `"PRECEDING"`.
  - `calendar_name`: case-insensitive calendar identifier (default `"WEEKEND_ONLY"`). Shipped calendars in `data/` plus built-in fallback: `"IN_RBI"` (`data/holidays_in_rbi.json`), `"US_SIFMA"` (`data/holidays_us_sifma.json`), `"WEEKEND_ONLY"` (no additional holiday files exist in `data/`; custom `holidays_*.json` files in `--calendars-dir` register additional calendars).
  - `first_coupon_date`, `penultimate_coupon_date`: optional ISO-8601 date strings (`null` default).
  - `stub_direction`: `"BACKWARD"` (default) or `"FORWARD"`.
  - **Case sensitivity**: `instrument_type` must be exact uppercase, whereas `frequency`, `day_count`, `business_day_convention`, `calendar_name`, and `stub_direction` are case-insensitive.
  - `end_of_month`: boolean (`false` default).
  - `ex_coupon_days`: non-negative integer (`0` default).
  - `redemption_pct`: positive decimal (`"100"` default).
  - `zero_compounding_frequency`: integer in `{1, 2, 4, 12}` (`2` default).
  - `amortization_schedule`: list of `{"payment_date": YYYY-MM-DD, "principal_amount": > 0}` objects (`[]` default; required non-empty with strictly increasing dates in `(issue_date, maturity_date]` summing to `face_value` for `AMORTIZING`; must be empty otherwise).
- `settlement_date`: required ISO-8601 date string (`>= bond.issue_date`).
- Quote fields (**at most one** of `quoted_yield`, `quoted_clean_price`, `quoted_dirty_price`; if none is given on a live bond with `settlement_date < maturity_date`, the bond is priced at `yield = coupon_rate` and a warning is printed to `stderr`).
- **Date format**: ISO-8601 `"YYYY-MM-DD"` within `[1900-01-01, 2200-12-31]`.
- **Numeric format**: decimal strings (recommended, e.g. `"100.25"`), integers, or JSON numbers decoded directly via `parse_float=Decimal`; non-finite (`NaN`/`Infinity`) and Python `float` values are rejected.

### CSV Bond File (`15` Columns vs `7` JSON-Only Fields)
- **Accepted CSV columns (`15`)**:
  - Required (`7`): `bond_id`, `coupon_rate`, `issue_date`, `maturity_date`, `frequency`, `day_count`, `settlement_date`.
  - Optional (`8`): `instrument_type` (default `"FIXED_BULLET"`), `face_value` (default `"100"`), `business_day_convention` (default `"MODIFIED_FOLLOWING"`), `calendar_name` (default `"WEEKEND_ONLY"`), `end_of_month` (`""`/missing/`"false"`/`"0"`/`"no"` -> `False`; `"true"`/`"1"`/`"yes"` -> `True`, case-insensitive), `quoted_yield`, `quoted_clean_price`, `quoted_dirty_price` (at most one non-empty).
- **JSON-only fields (`7`) CSV cannot express**: `first_coupon_date`, `penultimate_coupon_date`, `stub_direction`, `ex_coupon_days`, `redemption_pct`, `zero_compounding_frequency`, and `amortization_schedule`.

### Curve & Order Book JSON Schemas
- **Curve JSON (`DiscountCurveSpec`, `extra="forbid"`)**: `curve_id` (non-empty string), `as_of_date` (`YYYY-MM-DD`), `compounding` (`"CONTINUOUS"` default, `"ANNUAL"`, `"SEMI_ANNUAL"`), `pillars` (non-empty list of objects with strictly increasing `tenor_years >= 0` and exactly one of `discount_factor > 0` or `zero_rate`).
- **Order book JSON (`OrderBookSpec`, `extra="forbid"`)**: `orderbook_id` (non-empty string), `bond_id` (non-empty string), `settlement_date` (`YYYY-MM-DD`), `is_clean_price` (`bool`, default `true`), `target_issue_size` (`ExactDecimal > 0`), `bids` (list of `OrderBid` objects with unique non-empty `bid_id`, `limit_price > 0`, `quantity > 0`).

### Minimal examples

Both examples below represent the same 5-year 6% semi-annual `30/360 US` bond quoted by yield (`0.065`) and execute with exit code `0` under `--no-curve --no-orderbook --calendars-dir data`:

```json
[
  {
    "bond": {
      "bond_id": "EXAMPLE-5Y-6PCT",
      "face_value": "100",
      "coupon_rate": "0.06",
      "issue_date": "2024-01-15",
      "maturity_date": "2029-01-15",
      "frequency": "SEMI_ANNUAL",
      "day_count": "30/360 US"
    },
    "settlement_date": "2025-07-15",
    "quoted_yield": "0.065"
  }
]
```

```csv
bond_id,face_value,coupon_rate,issue_date,maturity_date,frequency,day_count,settlement_date,quoted_yield
EXAMPLE-5Y-6PCT,100,0.06,2024-01-15,2029-01-15,SEMI_ANNUAL,30/360 US,2025-07-15,0.065
```

---

## Large batches

- Timings measured on the development machine with ad-hoc scripts, not reproduced by make bench.
- The `36`-bond sample run (`make run`) completes in `~0.6 s` CLI time (`~3 s` including env check).
- On `500` mixed out-of-sample bonds (including monthly `30Y` bonds) with `--engine both --curve`, runtime is `43 s` (`1` worker) and `16 s` (`4` workers) because `--engine both` runs the 34-digit `Decimal` pricing, risk, and Z-spread path on every bond.
- On `50,000` mixed out-of-sample bonds with `--engine numpy --no-curve`, runtime is `~98 s` (`1` worker) and `~94 s` (`4` workers), because schedule construction (`cases_to_vectorized_input`) is serial and only the NumPy kernel is sharded across `--workers`.
- For batches exceeding `1,000` bonds, pass `--engine numpy --no-curve` (also `--no-orderbook` if order-book analysis is not needed) when full per-bond `Decimal` Z-spread/parity verification is not required.

---

## Modeling conventions

- **Regular vs. stub coupons**: Regular periods pay contractual `outstanding * coupon_rate / frequency` under every day-count convention; only stub periods and accrued interest prorate via the day-count fraction.
- **Discounting & final period**: Remaining cash flows discount as `(1 + y / f)^(-f * t)` down to maturity, with no simple-interest switch in the final period.
- **EOM default**: `end_of_month` defaults to `False` (coupons fall on the same day of month as maturity); set `true` to roll month-end maturities to month-end.
- **First-period fraction (`30/360` additivity & street discounting)**: For regular periods on EOM and non-EOM schedules, the first-period year fraction is `w = (DCF_remaining / DCF_full_period) / f` with `DCF_full_period = DCF(accrual_start, accrual_end)`. For `30/360 US` and `30E/360` regular periods, `DCF_remaining = DCF_full_period - DCF(accrual_start, settlement)` (`remaining = full - accrued`) so `accrued + remaining` always equals the full period; other conventions use `DCF(settlement, accrual_end)`.

1. **Price Elasticity of Demand (Dual Implementation)**:
   - *(a) Order-book demand elasticity* (`demand.py`): Fits `Q = Q0 * (P / P0)^eps` via OLS on `(ln P, ln Q)` across empirical cumulative demand tiers with Student-`t` 95% confidence interval; also computes empirical secant step elasticity `eps(P*) = (P*/Q*) * dQ/dP`, highest clearing price `P*` achieving `Q(P*) >= Q_target`, clearing yield `y*` via `solve_yield_from_price`, and marginal price impact `dP/dQ`.
   - *(b) Yield-to-Price Sensitivity* (`risk.py`): Computes analytic bond price elasticity to yield `eps_y = (dP/dy) * (y / P_dirty) = -ModifiedDuration * y`.
2. **Street-Convention Periodic Discounting & Rounding**:
   - Coupon-bearing bonds discount remaining flows at `t_k = w + (k - 1) / f` under frequency `f`, where `w = (DCF_rem / DCF_period) / f` for regular periods (`w = DCF_rem` for stubs); zero-coupon bonds use `P = Face / (1 + y / f)^(f * t)` (`zero_compounding_frequency=2` default).
   - Intermediate math never rounds under `prec=34, ROUND_HALF_EVEN`; outputs round strictly at reporting boundaries (prices/accrued `6 dp`, cash `2 dp`, yields/Z-spread `8 dp`). Reported yield_rate is rounded to 8 dp, so repricing from the rounded yield can differ by up to about 6e-6 per 100 face; solver results are exact before rounding.
3. **Curve Extrapolation & Z-Spread**: Log-linear discount factor interpolation with constant forward extrapolation beyond the longest pillar; Z-spread uses continuous compounding `exp(-s * t_k)`.

---

## Design Decisions and Trade-Offs

- **Dual `Decimal` + `NumPy` engines**: Pure-Python `Decimal` (`prec=34`, explicit `DECIMAL_CONTEXT` calls avoiding global 28-digit unary-minus/in-place truncation) guarantees exact `ROUND_HALF_EVEN` audit figures while trading raw throughput (~1,570x kernel-only difference); isolating `evaluate_vectorized_chunk` in `batch.py` provides parity within `1e-8` per `100` face on tested workloads and makes swapping in a Rust/PyO3 kernel non-invasive.
- **Zero-float JSON/input boundary**: `io.py` decodes JSON numbers with `parse_float=Decimal` and `to_decimal` rejects Python `float` instances, trading slightly slower ingestion for immunity against binary-float representation drift.
- **ISDA first-period weighting choice**: Keeping `w = (ISDA(settle, next) / ISDA(last, next)) / f` preserves period additivity (`accrued + remaining = 1 period`) instead of switching to QuantLib's plain day ratio, which would change ACT/ACT ISDA prices.
- **No `QuantLib-Python` runtime dependency**: Keeping QuantLib out of `pyproject.toml` and `uv.lock` avoids heavy C++ binary wheels and keeps the offline Docker image compact; QuantLib 1.44 parity runs separately in CI.
- **Deterministic chunked sharding**: Processing bounded `32,768`-row chunks and reassembling by original index guarantees identical outputs across `1` / `2` / `4` / `8` workers while trading extra pickling/IPC cost (`344.29 MiB` across `31` chunks at `1M` bonds).

---

## Known Limitations

- Supports **fixed-rate bullet, zero-coupon, and deterministic amortizing** instruments; floating-rate notes, step-up coupons, embedded call/put options (OAS/YTW), Nelson-Siegel parametric fitting, and key-rate durations are deferred as future work.
- **End-to-end schedule bottleneck on uncached term sheets**: Across `10,000` cloned real sample cases (3-run median, `1` worker, Ryzen 5 6600H), `cases_to_vectorized_input` runs at `1,680.9 bonds/s` (`5.949 s`) and `price_vectorized_batch` at `40,205.0 bonds/s` (`0.249 s`), giving `1,554.0 bonds/s` (`6.435 s`) for `evaluate_cases(mode="numpy")` because schedule construction is serial and dominates end-to-end execution.
- **`ProcessPoolExecutor` `spawn` overhead on Windows**: On Windows, `ProcessPoolExecutor` uses `spawn` semantics; as measured in `make bench`, process startup and IPC serialization exceed compute below `~300k` bonds (`0.50x` at `100k` vs `1.74x` at `1M` on `4` workers).
- **Default `--engine both` cost on large inputs**: `--engine both` runs the 34-digit `Decimal` pricing, risk, and Z-spread solvers per bond (`43 s` `1w` / `16 s` `4w` on `500` mixed unseen bonds); pass `--engine numpy --no-curve` for batches `> 1,000` bonds.
- **`ACT/ACT ISDA` first-period weighting**: Differs from QuantLib's plain day-ratio weighting by up to `5.5e-3` per `100` face on `56` of `200` bonds whose settlement period crosses a calendar-year boundary.

---

## Project Structure

```text
.
├── .github/workflows/ci.yml
├── AI_LOG.md
├── Dockerfile
├── Makefile
├── README.md
├── SUBMISSION.md
├── pyproject.toml
├── requirements-dev.lock
├── requirements.lock
├── uv.lock
├── benchmarks/
│   ├── bench.py
│   └── results_windows_ryzen5_6600h.json
├── data/
│   ├── holidays_in_rbi.json
│   ├── holidays_us_sifma.json
│   ├── sample_bonds.json
│   ├── sample_curve.json
│   └── sample_orderbook.json
├── docs/images/
│   ├── ui_batch.png
│   ├── ui_elasticity.png
│   └── ui_single_bond.png
├── src/bondengine/
│   ├── __main__.py
│   ├── batch.py
│   ├── cashflows.py
│   ├── cli.py
│   ├── config.py
│   ├── conventions/
│   │   ├── business_day.py
│   │   ├── calendars.py
│   │   └── daycount.py
│   ├── curve.py
│   ├── demand.py
│   ├── errors.py
│   ├── instruments.py
│   ├── io.py
│   ├── pricing.py
│   ├── report.py
│   ├── risk.py
│   ├── schedule.py
│   ├── ui_app.py
│   └── yield_solver.py
├── tests/
│   ├── fixtures/external_bond_references.json
│   └── test_*.py (17 test modules)
└── tools/
    ├── generate_sample_data.py
    ├── quantlib_parity.py
    └── verify_quantlib.py
```

---

## Development Commands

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

If `--curve`, `--orderbook`, or `--calendars-dir` is passed explicitly and does not exist, the CLI fails fast with exit code `2`; when omitted, the defaults (`data/sample_curve.json`, `data/sample_orderbook.json`, and `data/`) are used if present (noted to `stderr`) and skipped otherwise (or pass `--no-curve` / `--no-orderbook` to disable them explicitly).
