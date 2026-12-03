# Build Log

Chronological stage completion log:

- Stage 0: Repo skeleton, Python 3.12.16 (`uv 0.13.12`), `uv.lock`, hashed `requirements.lock` / `requirements-dev.lock`, multi-stage `Dockerfile` pinned with real digest `python:3.12.16-slim-bookworm@sha256:44cf1793...`, CI workflow, and core stubs. Tests: 3 passed (74% coverage), ruff clean, mypy strict clean. Note: Docker daemon not installed locally; container build deferred to CI/evaluator.
- Stage 1: Exact rational day-count conventions (30/360 US w/ Feb EOM, 30E/360, ACT/360, ACT/365F, ACT/ACT ISDA, ACT/ACT ICMA), data-driven JSON holiday calendars (IN_RBI, US_SIFMA), business-day conventions, and deterministic stub/EOM/ex-coupon schedule generator. Tests: 17 passed (89% total coverage, 98% daycount, 92% schedule), ruff clean, mypy clean.
- Stage 2: Pydantic v2 term sheets, cash-flow projection (bullet, zero-coupon, amortizing, ex-coupon), accrued interest, exact Decimal reference pricing, and safeguarded Newton-Raphson + bisection yield solver. Tests: 25 passed (88% total coverage), ruff clean, mypy clean.
- Stage 3: Analytic risk measures (Macaulay/Modified duration, convexity, DV01, yield elasticity) verified against central finite differences, and log-linear DiscountCurve + safeguarded Newton/bisection Z-spread solver. Fixed 28-digit unary-minus context leak (logged in AI_LOG.md). Tests: 31 passed (89% total coverage), ruff clean, mypy clean.
