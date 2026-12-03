# AI Assistance Audit Log

This log records genuine bugs, flawed assumptions, or subtle numerical/financial issues encountered and fixed during construction of **Problem 1 — High-Precision Bond Pricing Engine**. Every entry reflects an actual observed failure or design correction during autonomous development.

## Toolchain
- Assistant: Antigravity IDE Agent (Gemini 4 Hydrogen XHigh)
- Verification harness: `pytest`, `hypothesis`, `mypy --strict`, `ruff`, and standalone stdlib hand-verification scripts.

## Entries
_(Real entries will be appended chronologically as issues or revised assumptions occur.)_

### Entry 1 — Stage 3: Global `decimal.getcontext()` Truncation via Unary Negation (`-x`)
- **What was generated**: Expressions such as `-DECIMAL_CONTEXT.multiply(...)`, `-dp_dy`, and `+=` inside `cashflows.py`, `instruments.py`, `pricing.py`, `yield_solver.py`, `risk.py`, and `curve.py`.
- **Symptom**: `test_z_spread_round_trip_and_flat_curve_parity` failed with a `5.924e-28` discrepancy against `< 1e-29` tolerance, and `test_analytic_risk_matches_central_finite_differences_f7` showed 28-digit truncation (`1.42e-30` vs `< 1e-30`) despite `DECIMAL_CONTEXT.prec == 34`.
- **Root-cause diagnosis**: Python's `Decimal.__neg__()` (`-x`) and infix `+=` read the thread-local global `decimal.getcontext()` (default `prec=28`) rather than the explicit `DECIMAL_CONTEXT` (`prec=34`), silently rounding 34-digit intermediate results down to 28 digits whenever unary minus ran.
- **Fix**: Replaced all unary negations and `+=` operations on `Decimal` across `src/bondengine/` with `DECIMAL_CONTEXT.minus(...)` and `DECIMAL_CONTEXT.add(...)`, verified with a codebase regex scan.
- **Guarded by**: `tests/test_risk.py::test_analytic_risk_matches_central_finite_differences_f7` and `tests/test_curve.py::test_z_spread_round_trip_and_flat_curve_parity`.

### Entry 2 — Stage 6: External Reference Fixture Verification & Closed-Form Fixture Correction
- **Context / Assumption Change**: `QuantLib-Python` is excluded from the locked runtime/dev environment to avoid heavy C++ binary wheel constraints; `tools/verify_quantlib.py` skips cleanly when QuantLib is absent. Independently derived closed-form textbook (Fabozzi, Hull) and ICMA Rule 251 / SIA Street Convention reference vectors are stored in `tests/fixtures/external_bond_references.json`.
- **What was generated**: In the 4th fixture (`STREET_MID_PERIOD_30_360`), a mental pre-estimate of `99.655220` was initially recorded instead of computing $\sum_{k=1}^3 \text{CF}_k / 1.05^{k-0.5}$ explicitly.
- **Symptom**: `test_external_closed_form_and_icma_fixtures_f9` failed asserting `99.679009 == 99.655220`.
- **Root-cause diagnosis**: Independent stdlib calculation confirmed $\frac{4}{\sqrt{1.05}} + \frac{4}{1.05^{1.5}} + \frac{104}{1.05^{2.5}} = 99.679009$ (the engine's Decimal result was exact).
- **Fix**: Corrected the fixture expected values to the exact closed-form result (`dirty=99.679009`, `clean=97.679009`).
- **Guarded by**: `tests/test_external_fixtures.py::test_external_closed_form_and_icma_fixtures_f9`.
