# Technical Defense Preparation (28 Q&A)

Use this sheet right before your live defense with Yubi's core platform engineering team. Every answer references exact modules and verified behavior in your repository.

### Architecture & Tech Stack
1. **Why Python (`Decimal` + `NumPy`) instead of Rust or C++?**
   - Dual-path separation keeps audit math readable and exact (`Decimal`, `prec=34`, zero external C++ deps) while `NumPy` vectorization (`batch.py`) reaches `209k–338k bonds/s` (1,569x speedup). In production, `evaluate_vectorized_chunk` is cleanly isolated behind a single function boundary so a PyO3/Rust kernel can swap in without changing schedules, validation, or invariants.
2. **Why keep `Decimal` and `NumPy` both instead of only `NumPy`?**
   - `float64` cannot represent `0.01` or `1/3` exactly and fails audit-grade rounding rules (`ROUND_HALF_EVEN` to exact cent boundaries). `Decimal` serves as the immutable financial oracle; `NumPy` serves bulk pricing and is continuously tested against `Decimal` (`<= 1e-8` per 100 face).
3. **Why did `Decimal` still lose precision in Stage 3 even with `DECIMAL_CONTEXT = Context(prec=34)`?**
   - Python's unary `-x` (`__neg__`) and `+=` invoke the thread-local global `decimal.getcontext()` (`prec=28`), silently truncating 34-digit values. Using explicit `DECIMAL_CONTEXT.minus(...)` and `.add(...)` eliminated the bug (`AI_LOG.md` Entry 1).
4. **Why not set `decimal.setcontext(...)` globally?**
   - Mutating global thread state breaks composability with third-party libraries (like Pydantic or Streamlit) and leaks across tests. Passing one immutable `DECIMAL_CONTEXT` in `config.py` eliminates hidden global mutable state.
5. **Why `uv` + `requirements.lock` with hashes + multi-stage `Dockerfile`?**
   - Guarantees zero unpinned transitive drift (`--require-hashes`), offline runtime execution (`--network=none`), non-root container execution (`appuser`), and explicit Python 3.12 matching `.python-version`.

### Financial Conventions & Edge Cases
6. **What happens if Yubi adds a new day-count convention live (e.g., `ACT/365L` or `BUS/252`)?**
   - Add one enum value in `DayCountConvention` (`conventions/daycount.py`) and one branch in `year_fraction_exact` returning a `fractions.Fraction`. For `BUS/252`, pass `calendar` into `year_fraction_exact` to count `is_business_day` days over `[start, end)`. Everything downstream (`cashflows.py`, `pricing.py`, `yield_solver.py`, `risk.py`, `batch.py`) adapts automatically with zero changes.
7. **How do you handle a holiday falling on a coupon date?**
   - `generate_schedule` keeps unadjusted `accrual_start`/`accrual_end` (configurable via `adjust_accrual_dates=False`) for day-count accrual per standard market convention while adjusting `payment_date` using `adjust_business_day` (`UNADJUSTED`, `FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING`) against data-driven JSON calendars (`IN_RBI`, `US_SIFMA`).
8. **Why do fixed-rate regular periods (including `EOM-LEAP-FEB29` under `30/360 US`) always pay `outstanding * coupon_rate / f` while accrued interest still uses `DCF`?**
   - On `EOM-LEAP-FEB29`, `2025-08-31 -> 2026-02-28` under `30/360 US` has `d1=30, d2=28` (`178/360`), and on `30E/360` EOM `Feb 28 -> Aug 31` has `182/360`. Multiplying regular coupons by `DCF(period)` causes unequal alternating coupons and breaks par-bond `100.000000` pricing. Standard fixed-rate convention pays flat `outstanding * coupon_rate / f` for all regular periods (`not is_stub`), restricting `DCF` proration to stub coupons and accrued interest — so `EOM-LEAP-FEB29` settles at exact `100.000000` on `2025-08-31`.
9. **How do you prevent date drift on 30th/31st or Feb 29 schedules?**
   - `add_months(anchor, k * step_months, end_of_month)` always offsets directly from the schedule's anchor date rather than chaining period-by-period steps (`Aug 31 -> Feb 29 -> Aug 31` stays on the 31st).
10. **How does `ACT/ACT ICMA` work on short and long stubs?**
    - `CouponPeriod` stores notional regular reference boundaries `(ref_start, ref_end)`. For short stubs (`[start, end]` inside `[ref_start, ref_end]`), ICMA returns `days / (freq * ref_days)`. For long stubs spanning multiple notional periods, `_act_act_icma_fraction` splits the span across stepped notional reference periods and sums exact `Fraction` terms.
11. **How is ex-coupon handled?**
    - `shift_business_days(payment_date, -ex_coupon_days, calendar)` sets `ex_coupon_date`. If `settlement_date >= ex_coupon_date`, the buyer forfeits the upcoming coupon (`eff_amt` keeps principal only) and accrued interest becomes negative (`-outstanding * coupon * DCF(settlement, accrual_end)`).
12. **What happens on a matured bond (`settlement_date >= maturity_date`)?**
    - Returns a defined `PricingResult` / `RiskMetrics` with `is_matured=True` and zero prices/risk (never a crash), while `solve_yield_from_price` raises typed `ValidationError` because no future cash flows exist to invert.

### Solvers, Curves & Risk
13. **Why bracketed Newton-Raphson + bisection instead of pure Newton or `scipy.brentq`?**
    - Pure Newton diverges or steps into `1 + y/f <= 0` on distressed/steep bonds. Maintaining an adaptive root bracket `[lo, hi]` and falling back to bisection whenever a step leaves `(lo, hi)` or shrinks `< 0.5 * prev_step` guarantees quadratic speed normally and global convergence on `-20%` to `+500%+` yields without SciPy.
14. **Why log-linear discount factor interpolation on `DiscountCurve`?**
    - Interpolating linearly on $\ln DF(t)$ guarantees strictly positive discount factors (`DF(t) > 0`), positive implied forward rates whenever $DF$ decreases, and closed-form evaluation in `Decimal` via `DF0 * (DF1/DF0)^alpha` (`curve.py`).
15. **How is Z-spread defined and solved?**
    - Continuous spread $s$ solving $\sum_k \text{CF}_k \cdot DF(t_k) \cdot e^{-s t_k} = P_{\text{dirty}}$. Using $e^{-s t_k}$ keeps the discount factor positive for all real $s$ and yields exact analytic derivative $dP/ds$.
16. **How did you validate analytic Duration, Convexity, and DV01?**
    - `test_analytic_risk_matches_central_finite_differences_f7` tests 60 Hypothesis-generated bonds across `-2%` to `+30%` yields against 0.1 bp central finite-difference bumps (`< 1e-5` relative error).

### Price Elasticity of Demand
17. **What does "price elasticity of demand" mean in fixed income, and why implement two definitions?**
    - In primary bond auctions / Yubi order books, investors submit price-limit bids $Q(P)$, yielding demand elasticity $\varepsilon_d = (P/Q)(dQ/dP) \le 0$ and market-clearing price/yield (`demand.py`). In secondary duration risk, price elasticity to yield is $(dP/dy)(y/P) = -\text{ModDur} \cdot y$ (`risk.py`). Implementing both covers every institutional interpretation.
18. **How is the 95% confidence interval on OLS elasticity computed without SciPy?**
    - `student_t_critical_975(df)` in `demand.py` solves $I_{\nu/(\nu+t^2)}(\nu/2, 1/2) = 0.05$ via bisection over a Lentz continued-fraction regularized incomplete beta (`math.lgamma`), exact for any sample size `n >= 3`.
19. **How is the market-clearing yield obtained?**
    - `analyze_order_book_demand` finds the highest limit price $P^*$ with cumulative demand $\ge Q_{\text{target}}$ and directly calls `solve_yield_from_price(bond, settlement_date, P*)` so clearing yield uses exact term-sheet conventions.
20. **What if an order book is empty, single-tiered, or undersubscribed?**
    - Empty bids raise typed `ElasticityError`; 1-tier books skip OLS (`ols_fit=None`) while still computing `clearing_price`; undersubscribed books return `is_undersubscribed=True, clearing_price=None` without crashing.

### Determinism, Scaling & Live Modifications
21. **How do you guarantee bit-identical output across 1/2/4/8 workers and shuffled inputs?**
    - `evaluate_cases` rejects duplicate IDs, sorts inputs canonically by `bond_id` prior to sharding, computes each row independently in `float64` (never cross-row state), merges worker results strictly by `start_idx`, and writes sorted JSON keys with zero timestamps (`report.py`).
22. **Why did 100k bonds slow down (`0.50x`) with 2–8 workers while 1M bonds sped up (`1.74x` at 4w)?**
    - Windows `multiprocessing` uses `spawn`, paying ~0.5–0.7s process boot + `(N, 20)` array pickling overhead over pipes. At 100k bonds (`0.51s` compute), IPC dominates; at 1M bonds (`5.11s`), compute outweighs IPC up to 4 workers before memory/pipe bandwidth saturates.
23. **What breaks first at 10x scale (10M bonds) and how do you fix it?**
    - `(10M, 20)` `float64` pickling (~3.2 GB IPC traffic) and Python schedule-building overhead. Remediation: (1) zero-copy `multiprocessing.shared_memory` / Arrow buffers, (2) Rust/PyO3 SIMD kernel for `evaluate_vectorized_chunk`, (3) pre-allocated persistent worker pool + Parquet/Arrow streaming.
24. **How would you add floating-rate notes (FRNs) or callable bonds live?**
    - **FRNs:** Add `index_curve` / `reset_lag` / `spread` to `BondTermSheet`, project forward coupons from `DiscountCurve` forward rates in `cashflows.py`, and compute discount margin in `yield_solver.py`. **Callables:** Add `call_schedule` and build a short-rate binomial lattice (BDT/Hull-White) over the `CouponPeriod` grid to compute OAS and Yield-to-Worst (`min` over call/maturity exercises).
25. **How did you prevent JSON float contamination on the Decimal path?**
    - `io.py` decodes every JSON file with `json.loads(text, parse_float=Decimal)`, and `config.to_decimal` explicitly raises `ValidationError` if any Python `float` reaches the Decimal path.
26. **What did the QuantLib 1.44 cross-check establish, including where numbers differ?**
    - Across `20,000` random pairs (`tools/quantlib_parity.py`), day counts match QuantLib exactly (`0` diff for `30/360 US`, `30E/360`, `ACT/360`, `ACT/365F`; `1.4e-14` for `ACT/ACT ISDA`). On regular mid-month fixed-rate bonds, `ACT/ACT ICMA`, `30/360 US`, and `30E/360` prices match QuantLib to `4e-13` (`0 / 200` above `1e-9`), and `0 / 3,000` targeted `30/360` stress bonds settling on `{28, 29, 30, 31}` differ (`<= 9.4e-13`). Default QuantLib `FixedRateBond` instances pay day-count-prorated coupons for `ACT/360` and `ACT/365F`; using explicit flat `100 * coupon / freq` coupon legs with ISMA discounting brings both within `6e-13` (`0 / 200 > 1e-9`). Under the same flat-coupon + ISMA setup, `ACT/ACT ISDA` differs from QuantLib by up to `5.5e-3` per 100 face on `56` of `200` test bonds (`35` annual, `12` semi-annual, `9` quarterly; Top 5 worst all annual), all with a current coupon period crossing a calendar-year boundary (`25` also containing Feb 29), while accrued interest matches to `1e-14`. Cause established (`tools/quantlib_parity.py`, branch `isda-diag`): the engine weights the first fractional period by ISDA fractions (`ISDA(settle, next) / ISDA(last, next)`), while QuantLib uses a plain day ratio (`days(settle, next) / days(last, next)`); an independent rewrite of the engine's formula matches the engine to `4.5e-13` and matches QuantLib's leg prices to `1.7e-13` when the day ratio is used. The engine's choice keeps accrued + remaining fractions additive to one period, and switching would be a one-line change in `compute_remaining_flows_and_times`; the engine was NOT changed because doing so would alter `ACT/ACT ISDA` prices and the output SHA-256 hash — it is a documented convention choice.
27. **How does the CLI validate malformed inputs, explicit optional paths, and quote-less bonds?**
    - Across all 16 tested adversarial cases, invalid inputs never leak raw stack traces: validation, convention, and order-book failures raise typed `BondEngineError` subclasses caught by `cli.py` to print `ERROR [ClassName]: ...` to `stderr` and return exit code `2`. Loader validation errors include `bond_id` (`entry["bond"]["bond_id"]` or CSV `row["bond_id"]`) alongside the entry/row index. Under the explicit-path rule (`cli.py`), passing a nonexistent `--curve`, `--orderbook`, or `--calendars-dir` raises `ValidationError` (exit `2`), whereas omitting those flags falls back to `data/sample_curve.json`, `data/sample_orderbook.json`, and `data/` with a `stderr` `NOTE` (or skips cleanly if absent). Live bonds with no quote (`quoted_yield`, `quoted_clean_price`, `quoted_dirty_price` all absent) log a `WARNING` to `stderr` naming up to 10 `bond_id`s before pricing at `yield = coupon_rate`.
28. **How do large batches perform under default `--engine both` vs `--engine numpy --no-curve`?**
    - While the 36-bond `make run` pipeline executes in `~0.6 s` CLI time (`~3 s` via `make run`), `500` mixed out-of-sample bonds (including monthly `30Y` schedules) under `--engine both --curve` take `43 s` (`1` worker) / `16 s` (`4` workers), because default `--engine both` executes the pure-Python 34-digit `Decimal` pricing, risk, and Z-spread solvers for every bond in addition to NumPy parity checking. With `--engine numpy --no-curve`, `50,000` mixed unseen bonds complete in `~98 s` (`1` worker) / `~94 s` (`4` workers), where serial Python schedule construction (`cases_to_vectorized_input`) dominates while only the NumPy kernel is sharded across `--workers`. For `> 1,000` bonds, `--engine both` prints a `stderr` `NOTE` advising `--engine numpy --no-curve`.
