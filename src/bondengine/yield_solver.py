"""Bracketed Newton-Raphson yield-to-maturity solver with bisection fallback.

Guaranteed convergence inside any valid bracket where P_dirty(low) >= target >= P_dirty(high),
handling negative yields, high distressed yields, zero-coupon bonds, and single remaining flows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondengine.cashflows import (
    CashFlow,
    CashFlowSchedule,
    build_cashflows,
    calculate_accrued_interest,
)
from bondengine.config import (
    DECIMAL_CONTEXT,
    DEFAULT_ROUNDING_POLICY,
    ONE,
    SOLVER_MAX_ITER,
    SOLVER_TOL,
    TWO,
    YIELD_BRACKET_HIGH,
    YIELD_BRACKET_LOW,
    ZERO,
    RoundingPolicy,
    round_decimal,
    to_decimal,
)
from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar, validate_supported_date
from bondengine.errors import ConvergenceError, ValidationError
from bondengine.instruments import BondTermSheet
from bondengine.pricing import (
    compute_remaining_flows_and_times,
    effective_compounding_frequency,
    price_from_yield_components,
)


@dataclass(frozen=True)
class YieldSolveResult:
    """Deterministic yield-to-maturity solve summary."""

    bond_id: str
    settlement_date: date
    yield_rate: Decimal
    yield_rate_exact: Decimal
    target_dirty_price: Decimal
    implied_dirty_price: Decimal
    implied_clean_price: Decimal
    accrued_interest: Decimal
    iterations: int
    used_bisection_fallback: bool


def _bracket_yield(
    flows_with_times: tuple[tuple[CashFlow, Decimal, Decimal], ...],
    target_dirty: Decimal,
    comp_freq: int,
    low_init: Decimal,
    high_init: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Find `[lo, hi]` with `P(lo) - target >= 0 >= P(hi) - target` or raise ConvergenceError."""
    f_dec = Decimal(comp_freq)
    min_yield = DECIMAL_CONTEXT.add(DECIMAL_CONTEXT.minus(f_dec), Decimal("0.000001"))

    lo = max(low_init, min_yield)
    hi = high_init

    def obj(y: Decimal) -> Decimal:
        p, _, _, _ = price_from_yield_components(flows_with_times, y, comp_freq)
        return DECIMAL_CONTEXT.subtract(p, target_dirty)

    f_lo = obj(lo)
    # Expand lower bound toward -f if target price exceeds P(low_init) (deep negative yields).
    for _ in range(30):
        if f_lo >= ZERO:
            break
        lo = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, min_yield), TWO)
        f_lo = obj(lo)

    f_hi = obj(hi)
    # Expand upper bound exponentially if target price is ultra-distressed (< P(high_init)).
    for _ in range(25):
        if f_hi <= ZERO:
            break
        hi = DECIMAL_CONTEXT.multiply(hi, TWO)
        f_hi = obj(hi)

    if f_lo < ZERO or f_hi > ZERO:
        raise ConvergenceError(
            f"Unable to bracket target dirty price {target_dirty} in [{lo}, {hi}] (f_lo={f_lo}, f_hi={f_hi})"
        )
    return lo, hi, f_lo, f_hi


def solve_yield_from_price(
    bond: BondTermSheet,
    settlement_date: date,
    price: Decimal | int | str,
    *,
    is_clean: bool = True,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
    initial_guess: Decimal | int | str | None = None,
    tol: Decimal = SOLVER_TOL,
    max_iter: int = SOLVER_MAX_ITER,
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> YieldSolveResult:
    """Solve annual yield-to-maturity from clean or dirty price via safeguarded Newton-Raphson.

    Accepts exact Decimal/str/int `price`. When `is_clean=True`, adds exact accrued interest
    before discounting. Falls back to bisection whenever a Newton step jumps outside the
    maintained root bracket or stalls, guaranteeing convergence within `tol`.
    """
    price_dec = to_decimal(price, "price")
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )
    if settlement_date >= bond.maturity_date:
        raise ValidationError(
            f"Cannot solve yield on matured bond {bond.bond_id} at {settlement_date}"
        )

    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    accrued_exact, _ = calculate_accrued_interest(bond, sched, settlement_date)
    target_dirty = DECIMAL_CONTEXT.add(price_dec, accrued_exact) if is_clean else price_dec
    if target_dirty <= ZERO:
        raise ValidationError(
            f"Target dirty price must be strictly positive, got {target_dirty}"
        )

    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    if not flows_with_times:
        raise ValidationError(f"No remaining cash flows for bond {bond.bond_id} at {settlement_date}")

    comp_freq = effective_compounding_frequency(bond)
    lo, hi, f_lo, f_hi = _bracket_yield(
        flows_with_times, target_dirty, comp_freq, YIELD_BRACKET_LOW, YIELD_BRACKET_HIGH
    )

    if f_lo == ZERO:
        y = lo
        iters = 0
        used_bisect = False
    elif f_hi == ZERO:
        y = hi
        iters = 0
        used_bisect = False
    else:
        guess = (
            to_decimal(initial_guess, "initial_guess")
            if initial_guess is not None
            else bond.coupon_rate
        )
        if guess <= lo or guess >= hi:
            y = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), TWO)
        else:
            y = guess

        prev_step = DECIMAL_CONTEXT.subtract(hi, lo)
        cur_step = prev_step
        used_bisect = False
        iters = 0
        converged = False

        scale = max(ONE, DECIMAL_CONTEXT.divide(target_dirty, Decimal("100")))
        eff_tol = DECIMAL_CONTEXT.multiply(tol, scale)

        for it in range(1, max_iter + 1):
            iters = it
            p_val, dp_val, _, _ = price_from_yield_components(flows_with_times, y, comp_freq)
            f_val = DECIMAL_CONTEXT.subtract(p_val, target_dirty)

            if f_val > ZERO:
                lo = y
            elif f_val < ZERO:
                hi = y
            else:
                converged = True
                break

            if abs(f_val) <= eff_tol or DECIMAL_CONTEXT.subtract(hi, lo) <= tol:
                converged = True
                break

            # Try safeguarded Newton step; fall back to bisection if outside bracket or slow.
            take_bisect = False
            if dp_val == ZERO:
                take_bisect = True
                cand = ZERO
            else:
                delta = DECIMAL_CONTEXT.divide(f_val, dp_val)
                cand = DECIMAL_CONTEXT.subtract(y, delta)
                if cand <= lo or cand >= hi or abs(delta) > DECIMAL_CONTEXT.multiply(Decimal("0.5"), prev_step):
                    take_bisect = True

            if take_bisect:
                used_bisect = True
                y_next = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), TWO)
                cur_step = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(hi, lo), TWO)
            else:
                y_next = cand
                cur_step = abs(DECIMAL_CONTEXT.subtract(y_next, y))

            prev_step = cur_step
            y = y_next
            if cur_step <= tol:
                p_chk, _, _, _ = price_from_yield_components(flows_with_times, y, comp_freq)
                if abs(DECIMAL_CONTEXT.subtract(p_chk, target_dirty)) <= DECIMAL_CONTEXT.multiply(eff_tol, Decimal("100")):
                    converged = True
                    break

        if not converged:
            raise ConvergenceError(
                f"Yield solver failed to converge for bond {bond.bond_id} within {max_iter} iterations"
            )

    implied_dirty, _, _, _ = price_from_yield_components(flows_with_times, y, comp_freq)
    implied_clean = DECIMAL_CONTEXT.subtract(implied_dirty, accrued_exact)

    return YieldSolveResult(
        bond_id=bond.bond_id,
        settlement_date=settlement_date,
        yield_rate=round_decimal(y, rounding_policy.rate_quantizer),
        yield_rate_exact=y,
        target_dirty_price=target_dirty,
        implied_dirty_price=round_decimal(implied_dirty, rounding_policy.price_quantizer),
        implied_clean_price=round_decimal(implied_clean, rounding_policy.price_quantizer),
        accrued_interest=round_decimal(accrued_exact, rounding_policy.price_quantizer),
        iterations=iters,
        used_bisection_fallback=used_bisect,
    )
