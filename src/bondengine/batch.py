"""Vectorized NumPy batch pricing/yield/risk engine and deterministic multiprocessing sharding."""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from bondengine.cashflows import build_cashflows, calculate_accrued_interest
from bondengine.config import (
    DEFAULT_ROUNDING_POLICY,
    DEFAULT_SEED,
    ZERO,
    RoundingPolicy,
    round_decimal,
)
from bondengine.conventions.calendars import CalendarRegistry, HolidayCalendar
from bondengine.curve import DiscountCurve, price_bond_from_curve, solve_z_spread
from bondengine.errors import ConvergenceError, ValidationError
from bondengine.instruments import BondEvaluationCase
from bondengine.pricing import (
    compute_remaining_flows_and_times,
    effective_compounding_frequency,
    price_bond_from_yield,
)
from bondengine.risk import compute_risk_metrics
from bondengine.yield_solver import solve_yield_from_price

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]


@dataclass(frozen=True)
class VectorizedBatchInput:
    """Compact Structure-of-Arrays (SoA) batch representation for NumPy vectorization."""

    bond_ids: tuple[str, ...]
    cf_amounts: FloatArray      # shape (N, M)
    cf_times: FloatArray        # shape (N, M)
    accrued: FloatArray         # shape (N,)
    freq: FloatArray            # shape (N,)
    coupon_rate: FloatArray     # shape (N,)
    quote_values: FloatArray    # shape (N,) yield, clean price, or dirty price
    quote_mode: IntArray        # shape (N,) 0=yield, 1=clean_price, 2=dirty_price
    is_matured: BoolArray       # shape (N,)


@dataclass(frozen=True)
class VectorizedBatchOutput:
    """Aligned float64 batch valuation, solved yield, and risk output arrays."""

    bond_ids: tuple[str, ...]
    yields: FloatArray
    dirty_prices: FloatArray
    clean_prices: FloatArray
    accrued: FloatArray
    macaulay_duration: FloatArray
    modified_duration: FloatArray
    convexity: FloatArray
    dv01: FloatArray
    yield_elasticity: FloatArray
    is_matured: BoolArray


@dataclass(frozen=True)
class EvaluatedBondRecord:
    """Canonical per-bond evaluation output bridging exact Decimal and NumPy fast paths."""

    bond_id: str
    settlement_date: date
    is_matured: bool
    is_ex_coupon: bool
    compounding_frequency: int
    yield_rate: Decimal | None
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal
    price_elasticity_to_yield: Decimal
    curve_dirty_price: Decimal | None
    curve_clean_price: Decimal | None
    z_spread: Decimal | None
    numpy_dirty_price: float | None
    numpy_clean_price: float | None
    numpy_yield_rate: float | None
    numpy_abs_price_diff: float | None


def _price_and_deriv_numpy(
    cf_amounts: FloatArray,
    cf_times: FloatArray,
    freq: FloatArray,
    y: FloatArray,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Evaluate vectorized `(dirty, dP/dy, d2P/dy2)` across `(N, M)` cash flows."""
    f_col = freq[:, None]
    base = 1.0 + (y / freq)[:, None]
    active_flows = (cf_amounts != 0.0) | (cf_times > 0.0)
    safe_times = np.where(active_flows, cf_times, 0.0)
    df = np.where(active_flows, np.power(base, -f_col * safe_times), 0.0)
    pv = cf_amounts * df
    dirty = np.sum(pv, axis=1)
    inv_base = 1.0 / base[:, 0]
    dp_dy = -np.sum(safe_times * pv, axis=1) * inv_base
    d2p_dy2 = np.sum(safe_times * (safe_times + (1.0 / f_col)) * pv, axis=1) * (inv_base * inv_base)
    return dirty, dp_dy, d2p_dy2


def evaluate_vectorized_chunk(
    cf_amounts: FloatArray,
    cf_times: FloatArray,
    accrued: FloatArray,
    freq: FloatArray,
    coupon_rate: FloatArray,
    quote_values: FloatArray,
    quote_mode: IntArray,
    is_matured: BoolArray,
    *,
    tol: float = 1e-12,
    max_iter: int = 80,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    """Price yield-quoted rows and solve yields via vectorized bracketed Newton-Raphson.

    Note: operates strictly per-row so chunk boundaries never change floating-point results.
    """
    n = cf_amounts.shape[0]
    y_out = np.zeros(n, dtype=np.float64)
    dirty_out = np.zeros(n, dtype=np.float64)
    clean_out = np.zeros(n, dtype=np.float64)
    mac_out = np.zeros(n, dtype=np.float64)
    mod_out = np.zeros(n, dtype=np.float64)
    conv_out = np.zeros(n, dtype=np.float64)
    dv01_out = np.zeros(n, dtype=np.float64)
    elast_out = np.zeros(n, dtype=np.float64)

    live_mask = ~is_matured
    if not np.any(live_mask):
        return y_out, dirty_out, clean_out, mac_out, mod_out, conv_out, dv01_out, elast_out

    # 1. Directly assign known yields where quote_mode == 0.
    y_mask = live_mask & (quote_mode == 0)
    if np.any(y_mask):
        y_out[y_mask] = quote_values[y_mask]

    # 2. Vectorized bracketed Newton-Raphson + bisection for price-quoted rows (quote_mode in {1, 2}).
    solve_idx = np.flatnonzero(live_mask & (quote_mode != 0))
    if solve_idx.size > 0:
        s_cf = cf_amounts[solve_idx]
        s_t = cf_times[solve_idx]
        s_f = freq[solve_idx]
        s_acc = accrued[solve_idx]
        s_target = np.where(quote_mode[solve_idx] == 1, quote_values[solve_idx] + s_acc, quote_values[solve_idx])
        if np.any(s_target <= 0.0):
            raise ValidationError("Target dirty price in NumPy batch must be strictly positive")

        min_y = -s_f + 1e-5
        lo = np.maximum(-0.20, min_y)
        hi = np.full(solve_idx.size, 5.0, dtype=np.float64)

        for _ in range(25):
            p_lo, _, _ = _price_and_deriv_numpy(s_cf, s_t, s_f, lo)
            need = p_lo < s_target
            if not np.any(need):
                break
            lo = np.where(need, 0.5 * (lo + min_y), lo)

        for _ in range(20):
            p_hi, _, _ = _price_and_deriv_numpy(s_cf, s_t, s_f, hi)
            need = p_hi > s_target
            if not np.any(need):
                break
            hi = np.where(need, hi * 2.0, hi)

        p_lo, _, _ = _price_and_deriv_numpy(s_cf, s_t, s_f, lo)
        p_hi, _, _ = _price_and_deriv_numpy(s_cf, s_t, s_f, hi)
        if np.any(p_lo < s_target) or np.any(p_hi > s_target):
            raise ConvergenceError("NumPy batch yield solver failed to bracket target prices")

        y = np.where(
            (coupon_rate[solve_idx] > lo) & (coupon_rate[solve_idx] < hi),
            coupon_rate[solve_idx],
            0.5 * (lo + hi),
        )
        prev_step = hi - lo
        active = np.ones(solve_idx.size, dtype=np.bool_)
        scale = np.maximum(1.0, s_target / 100.0)
        eff_tol = tol * scale

        for _ in range(max_iter):
            act_pos = np.flatnonzero(active)
            if act_pos.size == 0:
                break
            p_a, dp_a, _ = _price_and_deriv_numpy(s_cf[act_pos], s_t[act_pos], s_f[act_pos], y[act_pos])
            f_a = p_a - s_target[act_pos]

            lo_a = np.where(f_a > 0.0, y[act_pos], lo[act_pos])
            hi_a = np.where(f_a < 0.0, y[act_pos], hi[act_pos])
            lo[act_pos] = lo_a
            hi[act_pos] = hi_a

            done_a = (np.abs(f_a) <= eff_tol[act_pos]) | ((hi_a - lo_a) <= tol)
            if np.all(done_a):
                active[act_pos] = False
                break

            rem_local = np.flatnonzero(~done_a)
            rem_idx = act_pos[rem_local]
            f_r = f_a[rem_local]
            dp_r = dp_a[rem_local]
            lo_r = lo_a[rem_local]
            hi_r = hi_a[rem_local]
            y_r = y[rem_idx]
            prev_r = prev_step[rem_idx]

            safe_dp = np.where(dp_r != 0.0, dp_r, 1.0)
            cand = y_r - (f_r / safe_dp)
            use_newton = (dp_r != 0.0) & (cand > lo_r) & (cand < hi_r) & (np.abs(cand - y_r) <= 0.5 * prev_r)
            y_next = np.where(use_newton, cand, 0.5 * (lo_r + hi_r))
            prev_step[rem_idx] = np.where(use_newton, np.abs(y_next - y_r), 0.5 * (hi_r - lo_r))
            y[rem_idx] = y_next
            active[act_pos[done_a]] = False

        if np.any(active):
            raise ConvergenceError("NumPy batch yield solver exceeded max_iter on active rows")
        y_out[solve_idx] = y

    # 3. Single vectorized evaluation pass for exact prices and risk measures on all live rows.
    live_idx = np.flatnonzero(live_mask)
    dirty_l, dp_l, d2p_l = _price_and_deriv_numpy(
        cf_amounts[live_idx], cf_times[live_idx], freq[live_idx], y_out[live_idx]
    )
    dirty_out[live_idx] = dirty_l
    clean_out[live_idx] = dirty_l - accrued[live_idx]
    mod_l = -dp_l / dirty_l
    mod_out[live_idx] = mod_l
    mac_out[live_idx] = mod_l * (1.0 + y_out[live_idx] / freq[live_idx])
    conv_out[live_idx] = d2p_l / dirty_l
    dv01_out[live_idx] = mod_l * dirty_l * 0.0001
    elast_out[live_idx] = -mod_l * y_out[live_idx]

    return y_out, dirty_out, clean_out, mac_out, mod_out, conv_out, dv01_out, elast_out


def _worker_evaluate_chunk(
    task: tuple[
        int,
        FloatArray,
        FloatArray,
        FloatArray,
        FloatArray,
        FloatArray,
        FloatArray,
        IntArray,
        BoolArray,
    ],
) -> tuple[
    int,
    tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray],
]:
    """Top-level picklable worker evaluating one indexed slice of a vectorized batch."""
    start_idx, cf_a, cf_t, acc, freq, cpn, qv, qm, mat = task
    res = evaluate_vectorized_chunk(cf_a, cf_t, acc, freq, cpn, qv, qm, mat)
    return start_idx, res


def price_vectorized_batch(
    batch: VectorizedBatchInput,
    *,
    workers: int = 1,
    chunk_size: int = 32768,
) -> VectorizedBatchOutput:
    """Evaluate a VectorizedBatchInput in bounded-memory chunks with optional worker sharding.

    Results are merged strictly by original index `(start_idx)` so outputs remain
    bit-for-bit identical for any `workers >= 1` and any `chunk_size >= 1`.
    """
    if workers < 1:
        raise ValidationError(f"workers must be >= 1, got {workers}")
    if chunk_size < 1:
        raise ValidationError(f"chunk_size must be >= 1, got {chunk_size}")

    n = len(batch.bond_ids)
    if n == 0:
        empty = np.zeros(0, dtype=np.float64)
        return VectorizedBatchOutput(
            bond_ids=(),
            yields=empty,
            dirty_prices=empty,
            clean_prices=empty,
            accrued=empty,
            macaulay_duration=empty,
            modified_duration=empty,
            convexity=empty,
            dv01=empty,
            yield_elasticity=empty,
            is_matured=np.zeros(0, dtype=np.bool_),
        )

    y_all = np.zeros(n, dtype=np.float64)
    dirty_all = np.zeros(n, dtype=np.float64)
    clean_all = np.zeros(n, dtype=np.float64)
    mac_all = np.zeros(n, dtype=np.float64)
    mod_all = np.zeros(n, dtype=np.float64)
    conv_all = np.zeros(n, dtype=np.float64)
    dv01_all = np.zeros(n, dtype=np.float64)
    elast_all = np.zeros(n, dtype=np.float64)

    eff_chunk = chunk_size
    if workers > 1 and n < workers * chunk_size:
        eff_chunk = max(1, (n + workers - 1) // workers)

    tasks = [
        (
            start,
            batch.cf_amounts[start : start + eff_chunk],
            batch.cf_times[start : start + eff_chunk],
            batch.accrued[start : start + eff_chunk],
            batch.freq[start : start + eff_chunk],
            batch.coupon_rate[start : start + eff_chunk],
            batch.quote_values[start : start + eff_chunk],
            batch.quote_mode[start : start + eff_chunk],
            batch.is_matured[start : start + eff_chunk],
        )
        for start in range(0, n, eff_chunk)
    ]

    if workers == 1 or len(tasks) == 1:
        chunk_outputs = [_worker_evaluate_chunk(t) for t in tasks]
    else:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            chunk_outputs = list(pool.map(_worker_evaluate_chunk, tasks))

    # Deterministic reassembly strictly by original starting index.
    for start_idx, (y_c, d_c, c_c, mac_c, mod_c, conv_c, dv_c, el_c) in sorted(
        chunk_outputs, key=lambda item: item[0]
    ):
        end_idx = start_idx + y_c.shape[0]
        y_all[start_idx:end_idx] = y_c
        dirty_all[start_idx:end_idx] = d_c
        clean_all[start_idx:end_idx] = c_c
        mac_all[start_idx:end_idx] = mac_c
        mod_all[start_idx:end_idx] = mod_c
        conv_all[start_idx:end_idx] = conv_c
        dv01_all[start_idx:end_idx] = dv_c
        elast_all[start_idx:end_idx] = el_c

    return VectorizedBatchOutput(
        bond_ids=batch.bond_ids,
        yields=y_all,
        dirty_prices=dirty_all,
        clean_prices=clean_all,
        accrued=batch.accrued.copy(),
        macaulay_duration=mac_all,
        modified_duration=mod_all,
        convexity=conv_all,
        dv01=dv01_all,
        yield_elasticity=elast_all,
        is_matured=batch.is_matured.copy(),
    )


def generate_synthetic_bullet_batch(
    n_bonds: int,
    *,
    seed: int = DEFAULT_SEED,
    max_periods: int = 20,
    yield_quoted_fraction: float = 0.5,
) -> VectorizedBatchInput:
    """Generate `n_bonds` deterministic synthetic bullet cash-flow matrices directly in NumPy.

    Designed for high-scale (100k to 1M) stress and worker-scaling benchmarks without
    creating millions of Python objects in memory.
    """
    if n_bonds < 0:
        raise ValidationError(f"n_bonds must be >= 0, got {n_bonds}")
    rng = np.random.default_rng(seed)

    freqs = rng.choice(np.array([1.0, 2.0, 4.0], dtype=np.float64), size=n_bonds)
    n_periods = rng.integers(2, max_periods + 1, size=n_bonds)
    coupons = rng.uniform(0.02, 0.12, size=n_bonds)
    w_frac = rng.uniform(0.05, 1.0, size=n_bonds) / freqs
    true_yields = rng.uniform(-0.01, 0.25, size=n_bonds)

    col_idx = np.arange(max_periods, dtype=np.float64)[None, :]
    active = col_idx < n_periods[:, None]
    is_last = col_idx == (n_periods[:, None] - 1)

    cf_times = np.where(active, w_frac[:, None] + col_idx / freqs[:, None], 0.0)
    per_coupon = (100.0 * coupons / freqs)[:, None]
    cf_amounts = np.where(active, per_coupon, 0.0) + np.where(is_last, 100.0, 0.0)
    accrued = 100.0 * coupons * ((1.0 / freqs) - w_frac)

    is_yield_quote = rng.random(size=n_bonds) < yield_quoted_fraction
    quote_mode = np.where(is_yield_quote, 0, 1).astype(np.int64)
    dirty_true, _, _ = _price_and_deriv_numpy(cf_amounts, cf_times, freqs, true_yields)
    quote_values = np.where(is_yield_quote, true_yields, dirty_true - accrued)

    bond_ids = tuple(f"SYNTH-{i:07d}" for i in range(n_bonds))
    return VectorizedBatchInput(
        bond_ids=bond_ids,
        cf_amounts=cf_amounts,
        cf_times=cf_times,
        accrued=accrued,
        freq=freqs,
        coupon_rate=coupons,
        quote_values=quote_values,
        quote_mode=quote_mode,
        is_matured=np.zeros(n_bonds, dtype=np.bool_),
    )


def cases_to_vectorized_input(
    cases: list[BondEvaluationCase],
    calendars: CalendarRegistry,
) -> VectorizedBatchInput:
    """Convert validated Pydantic BondEvaluationCases into aligned NumPy batch arrays."""
    n = len(cases)
    if n == 0:
        empty = np.zeros(0, dtype=np.float64)
        return VectorizedBatchInput(
            bond_ids=(),
            cf_amounts=np.zeros((0, 1), dtype=np.float64),
            cf_times=np.zeros((0, 1), dtype=np.float64),
            accrued=empty,
            freq=empty,
            coupon_rate=empty,
            quote_values=empty,
            quote_mode=np.zeros(0, dtype=np.int64),
            is_matured=np.zeros(0, dtype=np.bool_),
        )

    per_bond_flows: list[tuple[tuple[float, float], ...]] = []
    accrued_arr = np.zeros(n, dtype=np.float64)
    freq_arr = np.zeros(n, dtype=np.float64)
    cpn_arr = np.zeros(n, dtype=np.float64)
    qval_arr = np.zeros(n, dtype=np.float64)
    qmode_arr = np.zeros(n, dtype=np.int64)
    mat_arr = np.zeros(n, dtype=np.bool_)
    max_len = 1

    for i, case in enumerate(cases):
        cal = calendars.get(case.bond.calendar_name)
        sched = build_cashflows(case.bond, cal)
        freq_arr[i] = float(effective_compounding_frequency(case.bond))
        cpn_arr[i] = float(case.bond.coupon_rate)

        if case.settlement_date >= case.bond.maturity_date:
            mat_arr[i] = True
            per_bond_flows.append(())
        else:
            acc, _ = calculate_accrued_interest(case.bond, sched, case.settlement_date)
            flows_t, _ = compute_remaining_flows_and_times(case.bond, sched, case.settlement_date)
            accrued_arr[i] = float(acc)
            pairs = tuple((float(amt), float(t_k)) for _, amt, t_k in flows_t)
            per_bond_flows.append(pairs)
            max_len = max(max_len, len(pairs))

        if case.quoted_yield is not None:
            qmode_arr[i] = 0
            qval_arr[i] = float(case.quoted_yield)
        elif case.quoted_clean_price is not None:
            qmode_arr[i] = 1
            qval_arr[i] = float(case.quoted_clean_price)
        elif case.quoted_dirty_price is not None:
            qmode_arr[i] = 2
            qval_arr[i] = float(case.quoted_dirty_price)
        else:
            qmode_arr[i] = 0
            qval_arr[i] = float(case.bond.coupon_rate)

    cf_amounts = np.zeros((n, max_len), dtype=np.float64)
    cf_times = np.zeros((n, max_len), dtype=np.float64)
    for i, pairs in enumerate(per_bond_flows):
        for j, (amt_f, t_f) in enumerate(pairs):
            cf_amounts[i, j] = amt_f
            cf_times[i, j] = t_f

    return VectorizedBatchInput(
        bond_ids=tuple(c.bond.bond_id for c in cases),
        cf_amounts=cf_amounts,
        cf_times=cf_times,
        accrued=accrued_arr,
        freq=freq_arr,
        coupon_rate=cpn_arr,
        quote_values=qval_arr,
        quote_mode=qmode_arr,
        is_matured=mat_arr,
    )


def _evaluate_decimal_case(
    args: tuple[int, BondEvaluationCase, HolidayCalendar, DiscountCurve | None, RoundingPolicy],
) -> tuple[int, EvaluatedBondRecord, float]:
    """Evaluate one BondEvaluationCase via exact Decimal pricing, solver, risk, and curve."""
    idx, case, cal, curve, policy = args
    bond = case.bond
    settle = case.settlement_date
    sched = build_cashflows(bond, cal)
    comp_freq = effective_compounding_frequency(bond)

    if settle >= bond.maturity_date:
        z_price = round_decimal(ZERO, policy.price_quantizer)
        curve_p = (
            price_bond_from_curve(bond, settle, curve, calendar=cal, schedule=sched, rounding_policy=policy)
            if curve is not None
            else None
        )
        return idx, EvaluatedBondRecord(
            bond_id=bond.bond_id,
            settlement_date=settle,
            is_matured=True,
            is_ex_coupon=False,
            compounding_frequency=comp_freq,
            yield_rate=None,
            dirty_price=z_price,
            clean_price=z_price,
            accrued_interest=z_price,
            macaulay_duration=z_price,
            modified_duration=z_price,
            convexity=z_price,
            dv01=z_price,
            price_elasticity_to_yield=z_price,
            curve_dirty_price=curve_p.dirty_price if curve_p is not None else None,
            curve_clean_price=curve_p.clean_price if curve_p is not None else None,
            z_spread=None,
            numpy_dirty_price=None,
            numpy_clean_price=None,
            numpy_yield_rate=None,
            numpy_abs_price_diff=None,
        ), 0.0

    if case.quoted_yield is not None:
        y_exact = case.quoted_yield
        priced = price_bond_from_yield(
            bond, settle, y_exact, calendar=cal, schedule=sched, rounding_policy=policy
        )
    elif case.quoted_clean_price is not None:
        solved = solve_yield_from_price(
            bond, settle, case.quoted_clean_price, is_clean=True, calendar=cal, schedule=sched, rounding_policy=policy
        )
        y_exact = solved.yield_rate_exact
        priced = price_bond_from_yield(
            bond, settle, y_exact, calendar=cal, schedule=sched, rounding_policy=policy
        )
    elif case.quoted_dirty_price is not None:
        solved = solve_yield_from_price(
            bond, settle, case.quoted_dirty_price, is_clean=False, calendar=cal, schedule=sched, rounding_policy=policy
        )
        y_exact = solved.yield_rate_exact
        priced = price_bond_from_yield(
            bond, settle, y_exact, calendar=cal, schedule=sched, rounding_policy=policy
        )
    else:
        y_exact = bond.coupon_rate
        priced = price_bond_from_yield(
            bond, settle, y_exact, calendar=cal, schedule=sched, rounding_policy=policy
        )

    risk = compute_risk_metrics(
        bond, settle, y_exact, calendar=cal, schedule=sched, rounding_policy=policy
    )

    curve_dirty: Decimal | None = None
    curve_clean: Decimal | None = None
    z_spread_val: Decimal | None = None
    if curve is not None:
        crv_res = price_bond_from_curve(
            bond, settle, curve, calendar=cal, schedule=sched, rounding_policy=policy
        )
        z_res = solve_z_spread(
            bond,
            settle,
            priced.dirty_price_exact,
            curve,
            is_clean=False,
            calendar=cal,
            schedule=sched,
            rounding_policy=policy,
        )
        curve_dirty = crv_res.dirty_price
        curve_clean = crv_res.clean_price
        z_spread_val = z_res.z_spread

    return idx, EvaluatedBondRecord(
        bond_id=bond.bond_id,
        settlement_date=settle,
        is_matured=False,
        is_ex_coupon=priced.is_ex_coupon,
        compounding_frequency=comp_freq,
        yield_rate=priced.yield_rate,
        dirty_price=priced.dirty_price,
        clean_price=priced.clean_price,
        accrued_interest=priced.accrued_interest,
        macaulay_duration=risk.macaulay_duration,
        modified_duration=risk.modified_duration,
        convexity=risk.convexity,
        dv01=risk.dv01,
        price_elasticity_to_yield=risk.price_elasticity_to_yield,
        curve_dirty_price=curve_dirty,
        curve_clean_price=curve_clean,
        z_spread=z_spread_val,
        numpy_dirty_price=None,
        numpy_clean_price=None,
        numpy_yield_rate=None,
        numpy_abs_price_diff=None,
    ), float(priced.dirty_price_exact)


def evaluate_cases(
    cases: list[BondEvaluationCase],
    *,
    calendars: CalendarRegistry | None = None,
    curve: DiscountCurve | None = None,
    workers: int = 1,
    mode: Literal["decimal", "numpy", "both"] = "both",
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> tuple[EvaluatedBondRecord, ...]:
    """Evaluate a list of BondEvaluationCase items deterministically and return sorted by bond_id.

    Rejects duplicate bond_ids. Merges multiprocessing worker results by original index
    and sorts canonically by `bond_id` so shuffled input order yields identical output.
    """
    if workers < 1:
        raise ValidationError(f"workers must be >= 1, got {workers}")
    if not cases:
        return ()

    seen_ids: set[str] = set()
    for c in cases:
        if c.bond.bond_id in seen_ids:
            raise ValidationError(f"Duplicate bond_id in input batch: {c.bond.bond_id!r}")
        seen_ids.add(c.bond.bond_id)

    cal_reg = calendars if calendars is not None else CalendarRegistry()
    # Sort canonically by bond_id BEFORE sharding so worker results and Decimal/NumPy
    # parity are completely independent of input ordering.
    canonical_cases = sorted(cases, key=lambda c: c.bond.bond_id)

    tasks = [
        (idx, c, cal_reg.get(c.bond.calendar_name), curve, rounding_policy)
        for idx, c in enumerate(canonical_cases)
    ]

    if mode == "numpy":
        vec_in = cases_to_vectorized_input(canonical_cases, cal_reg)
        vec_out = price_vectorized_batch(vec_in, workers=workers)
        numpy_records: list[EvaluatedBondRecord] = []
        for i, c in enumerate(canonical_cases):
            matured = bool(vec_out.is_matured[i])
            numpy_records.append(
                EvaluatedBondRecord(
                    bond_id=c.bond.bond_id,
                    settlement_date=c.settlement_date,
                    is_matured=matured,
                    is_ex_coupon=False,
                    compounding_frequency=effective_compounding_frequency(c.bond),
                    yield_rate=None if matured else round_decimal(Decimal(f"{vec_out.yields[i]:.12f}"), rounding_policy.rate_quantizer),
                    dirty_price=round_decimal(Decimal(f"{vec_out.dirty_prices[i]:.10f}"), rounding_policy.price_quantizer),
                    clean_price=round_decimal(Decimal(f"{vec_out.clean_prices[i]:.10f}"), rounding_policy.price_quantizer),
                    accrued_interest=round_decimal(Decimal(f"{vec_out.accrued[i]:.10f}"), rounding_policy.price_quantizer),
                    macaulay_duration=round_decimal(Decimal(f"{vec_out.macaulay_duration[i]:.10f}"), rounding_policy.price_quantizer),
                    modified_duration=round_decimal(Decimal(f"{vec_out.modified_duration[i]:.10f}"), rounding_policy.price_quantizer),
                    convexity=round_decimal(Decimal(f"{vec_out.convexity[i]:.10f}"), rounding_policy.price_quantizer),
                    dv01=round_decimal(Decimal(f"{vec_out.dv01[i]:.10f}"), rounding_policy.price_quantizer),
                    price_elasticity_to_yield=round_decimal(Decimal(f"{vec_out.yield_elasticity[i]:.10f}"), rounding_policy.price_quantizer),
                    curve_dirty_price=None,
                    curve_clean_price=None,
                    z_spread=None,
                    numpy_dirty_price=float(vec_out.dirty_prices[i]),
                    numpy_clean_price=float(vec_out.clean_prices[i]),
                    numpy_yield_rate=None if matured else float(vec_out.yields[i]),
                    numpy_abs_price_diff=0.0,
                )
            )
        return tuple(numpy_records)

    if workers == 1 or len(tasks) < 4:
        dec_indexed = [_evaluate_decimal_case(t) for t in tasks]
    else:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            dec_indexed = list(pool.map(_evaluate_decimal_case, tasks))

    dec_ordered = [(rec, exact_dirty_f) for _, rec, exact_dirty_f in sorted(dec_indexed, key=lambda item: item[0])]
    if mode == "decimal":
        return tuple(rec for rec, _ in dec_ordered)

    vec_in = cases_to_vectorized_input(canonical_cases, cal_reg)
    vec_out = price_vectorized_batch(vec_in, workers=workers)

    merged: list[EvaluatedBondRecord] = []
    for i, (rec, exact_dirty_f) in enumerate(dec_ordered):
        np_dirty = float(vec_out.dirty_prices[i])
        np_clean = float(vec_out.clean_prices[i])
        np_yield = None if rec.is_matured else float(vec_out.yields[i])
        diff = abs(exact_dirty_f - np_dirty)
        merged.append(
            EvaluatedBondRecord(
                bond_id=rec.bond_id,
                settlement_date=rec.settlement_date,
                is_matured=rec.is_matured,
                is_ex_coupon=rec.is_ex_coupon,
                compounding_frequency=rec.compounding_frequency,
                yield_rate=rec.yield_rate,
                dirty_price=rec.dirty_price,
                clean_price=rec.clean_price,
                accrued_interest=rec.accrued_interest,
                macaulay_duration=rec.macaulay_duration,
                modified_duration=rec.modified_duration,
                convexity=rec.convexity,
                dv01=rec.dv01,
                price_elasticity_to_yield=rec.price_elasticity_to_yield,
                curve_dirty_price=rec.curve_dirty_price,
                curve_clean_price=rec.curve_clean_price,
                z_spread=rec.z_spread,
                numpy_dirty_price=np_dirty,
                numpy_clean_price=np_clean,
                numpy_yield_rate=np_yield,
                numpy_abs_price_diff=diff,
            )
        )
    return tuple(merged)
