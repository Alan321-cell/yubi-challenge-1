# AI Assistance Audit Log

This log records genuine bugs, flawed assumptions, or subtle numerical/financial issues encountered and fixed during construction of **Problem 1 — High-Precision Bond Pricing Engine**. Every entry reflects an actual observed failure or design correction during autonomous development.

## Toolchain
- Assistant: Antigravity IDE 44.9.1, model Gemini 4 Hydrogen Extra High
- Advisory / review tools: Claude (Anthropic) and ChatGPT (OpenAI) advised on design and reviewed outputs.
- Verification harness: `pytest`, `hypothesis`, `mypy --strict`, `ruff`, and standalone stdlib hand-verification scripts.

## Entries
### Entry 1 — Stage 3: Global `decimal.getcontext()` Truncation via Unary Negation (`-x`)
- **What was generated**: Expressions such as `-DECIMAL_CONTEXT.multiply(...)`, `-dp_dy`, and `+=` inside `cashflows.py`, `instruments.py`, `pricing.py`, `yield_solver.py`, `risk.py`, and `curve.py`.
- **Symptom**: `test_z_spread_round_trip_and_flat_curve_parity` failed with a `5.924e-28` discrepancy against `< 1e-29` tolerance, and `test_analytic_risk_matches_central_finite_differences_f7` showed 28-digit truncation (`1.42e-30` vs `< 1e-30`) despite `DECIMAL_CONTEXT.prec == 34`.
- **Root-cause diagnosis**: Python's `Decimal.__neg__()` (`-x`) and infix `+=` read the thread-local global `decimal.getcontext()` (default `prec=28`) rather than the explicit `DECIMAL_CONTEXT` (`prec=34`), silently rounding 34-digit intermediate results down to 28 digits whenever unary minus ran.
- **Fix**: Replaced all unary negations and `+=` operations on `Decimal` across `src/bondengine/` with `DECIMAL_CONTEXT.minus(...)` and `DECIMAL_CONTEXT.add(...)`, verified with a codebase regex scan.
- **Guarded by**: `tests/test_risk.py::test_analytic_risk_matches_central_finite_differences_f7` and `tests/test_curve.py::test_z_spread_round_trip_and_flat_curve_parity`.

### Entry 2 — Stage 6: External Reference Fixture Verification & Closed-Form Fixture Correction
- **Context / Assumption Change**: `QuantLib-Python` is excluded from the locked runtime/dev environment to avoid heavy C++ binary wheel constraints; `tools/verify_quantlib.py` skips cleanly when QuantLib is absent. Closed-form values computed by the same agent and hand-checked textbook (Fabozzi, Hull) and ICMA Rule 251 / SIA Street Convention reference vectors are stored in `tests/fixtures/external_bond_references.json`.
- **What was generated**: In the 4th fixture (`STREET_MID_PERIOD_30_360`), a mental pre-estimate of `99.655220` was initially recorded instead of computing $\sum_{k=1}^3 \text{CF}_k / 1.05^{k-0.5}$ explicitly.
- **Symptom**: `test_external_closed_form_and_icma_fixtures_f9` failed asserting `99.679009 == 99.655220`.
- **Root-cause diagnosis**: Independent stdlib calculation confirmed $\frac{4}{\sqrt{1.05}} + \frac{4}{1.05^{1.5}} + \frac{104}{1.05^{2.5}} = 99.679009$ (the engine's Decimal result was exact).
- **Fix**: Corrected the fixture expected values to the exact closed-form result (`dirty=99.679009`, `clean=97.679009`).
- **Guarded by**: `tests/test_external_fixtures.py::test_external_closed_form_and_icma_fixtures_f9`.

### Entry 3 — Independent Check Diagnosis: Regular-Period Coupon Amount Under EOM + `DCF != 1/f` Conventions
- **What was generated**: `src/bondengine/cashflows.py` computed `coupon_amount = outstanding * coupon_rate * DCF(period)` for every period unconditionally, and `src/bondengine/schedule.py` detected `is_stub` via one-step `add_months` from adjacent clamped dates instead of anchor-grid alignment.
- **Symptom**: An independent stdlib cross-check on a 10Y 5% semi-annual `30E/360` bond (`2019-02-28` to `2029-02-28`, settlement `2025-03-15`, yield `4.4%`) diverged in dirty price (`102.3891921082` engine vs `102.3890421494` non-EOM stdlib), hiding a partial cancellation between EOM date rolling (`102.3867296998` vs `102.3890421494`) and alternating unequal regular coupons (`2.5277777778` for `Feb 28 -> Aug 31` `182/360` vs `2.4722222222` for `Aug 31 -> Feb 28` `178/360`). The same bug also mispriced the `EOM-LEAP-FEB29` par bond (`c=y=7.4%` on coupon date `2025-08-31` under `30/360 US`) at `99.906349` instead of `100.000000`, and mispriced fixed-rate bonds under `ACT/360`, `ACT/365F`, and `ACT/ACT ISDA`.
- **Root-cause diagnosis**: Fixed-rate regular coupon periods (`not p.is_stub`) pay a flat contractual coupon `outstanding * coupon_rate / f`; only stub periods (`p.is_stub`) and accrued interest prorate via the day-count fraction. Additionally, non-EOM schedules anchored on the 29th or 30th (e.g. `Aug 29`/`Aug 30`) clamp to Feb 28/29, causing naive one-step `add_months(raw_end, -step)` checks to misclassify regular end periods as stubs.
- **Fix**: Updated `build_cashflows` in `src/bondengine/cashflows.py` to compute `outstanding * coupon_rate / f` when `not p.is_stub` (keeping `accrual_fraction=dcf` intact for street discounting `u = rem_dcf / full_dcf`), and updated `src/bondengine/schedule.py` so `_generate_backward_dates`/`_generate_forward_dates` track exact anchor-grid alignment for `is_stub`.
- **Guarded by**: `tests/test_pricing.py::test_bond_d_matches_stdlib_30e_360_within_1e_9`, `tests/test_pricing.py::test_equal_regular_coupons_all_daycounts_eom_and_anchors_29_30_31`, `tests/test_pricing.py::test_stub_periods_still_prorate_by_dcf_while_regular_stay_flat`, and strengthened `tests/test_adversarial.py::test_eom_schedules_starting_feb_28_29_30th_31st_f10`.

### Entry 4 — QuantLib 1.44 Parity Check: `30/360` Regular-Period Remaining-Time Non-Additivity
- Found by QuantLib 1.44 parity check: the remaining time from settlement to the next coupon was computed as an independent DCF(settlement, next coupon), which is not additive with accrued under 30/360 when settlement is on the 31st or Feb 29 (accrued+remaining = 91, 179 or 361 days instead of one period; 3 of 200 random bonds differed by up to 0.039 per 100 face). Fix: for 30/360 US and 30E/360 regular periods remaining = full-period DCF minus accrued DCF. Guarded by tests/test_thirty_360_additivity.py (its additivity assertion holds by construction; the independent evidence is the QuantLib parity run: 0 of 3,000 stress bonds differ by more than 1e-9). Sample output hash unchanged because no sample bond settles on those dates.
- Follow-up diagnostic (tools/quantlib_parity.py, branch isda-diag): ISDA residual is a first-period weighting convention, not a deviation from the engine's formula.

### Entry 5 — Fresh-Clone Evaluator Simulation: CLI Path/Quote Robustness and Error Context
- Found by a fresh-clone evaluator simulation on 500 unseen bonds plus 16 adversarial inputs: a missing `--curve` or `--calendars-dir` was skipped silently (exit 0), and a bond with no quote was priced at yield = coupon rate without notice. The AI-generated CLI treated absent files as optional. Fix: explicit paths now raise a typed error (exit 2), omitted paths use `data/` with a stderr NOTE, quote-less bonds print a WARNING, load errors name the `bond_id`. Guarded by `tests/test_cli_robustness.py`. A follow-up run of all 49 documented allowed values gave exit 0 for every one.

### Entry 6 — Final Evaluator Audit: NumPy Zero-Time Cash Flow Masking Bug (`t_0 = 0`)
- Found by the final evaluator-style audit on 200 unseen bonds: the NumPy kernel masked padding with `cf_times > 0.0`, dropping a real coupon due at `t = 0` (reachable under 30/360 when settlement is the 30th and the period ends on the 31st), while the Decimal path kept it; 0.444 per 100 face on one bond. Fix: mask on amount != 0 or time > 0. Earlier parity tests did not catch it because they used synthetic bullets and the 36 sample bonds. Guarded by `tests/test_numpy_zero_time_flow.py`.
