"""Zero/discount curve interpolation (log-linear discount factors) and Z-spread engine."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    Z_SPREAD_BRACKET_HIGH,
    Z_SPREAD_BRACKET_LOW,
    ZERO,
    RoundingPolicy,
    round_decimal,
    to_decimal,
)
from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar, validate_supported_date
from bondengine.errors import ConvergenceError, CurveError, ValidationError
from bondengine.instruments import BondTermSheet, ExactDecimal
from bondengine.pricing import compute_remaining_flows_and_times


class DiscountCurvePillar(BaseModel):
    """Single tenor pillar on a zero/discount curve."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenor_years: ExactDecimal
    discount_factor: ExactDecimal | None = None
    zero_rate: ExactDecimal | None = None

    @model_validator(mode="after")
    def _validate_pillar(self) -> DiscountCurvePillar:
        if self.tenor_years < ZERO:
            raise CurveError(f"Curve tenor_years must be >= 0, got {self.tenor_years}")
        if (self.discount_factor is None) == (self.zero_rate is None):
            raise CurveError("Each curve pillar must provide exactly one of discount_factor or zero_rate")
        if self.discount_factor is not None and self.discount_factor <= ZERO:
            raise CurveError(f"discount_factor must be > 0, got {self.discount_factor}")
        return self


class DiscountCurveSpec(BaseModel):
    """Validated discount curve specification loaded from JSON or Python inputs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    curve_id: str = Field(min_length=1)
    as_of_date: date
    compounding: Literal["CONTINUOUS", "ANNUAL", "SEMI_ANNUAL"] = "CONTINUOUS"
    pillars: tuple[DiscountCurvePillar, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_curve(self) -> DiscountCurveSpec:
        validate_supported_date(self.as_of_date, "as_of_date")
        prev_t: Decimal | None = None
        for p in self.pillars:
            if prev_t is not None and p.tenor_years <= prev_t:
                raise CurveError(
                    f"Curve {self.curve_id} tenors must be strictly increasing ({p.tenor_years} after {prev_t})"
                )
            prev_t = p.tenor_years
        return self


@dataclass(frozen=True)
class CurvePricingResult:
    """Bond valuation under a discount curve plus optional Z-spread."""

    bond_id: str
    curve_id: str
    settlement_date: date
    z_spread: Decimal
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    dirty_price_exact: Decimal
    clean_price_exact: Decimal
    accrued_interest_exact: Decimal
    is_matured: bool


@dataclass(frozen=True)
class ZSpreadSolveResult:
    """Result of solving continuous Z-spread over a discount curve."""

    bond_id: str
    curve_id: str
    settlement_date: date
    z_spread: Decimal
    z_spread_exact: Decimal
    target_dirty_price: Decimal
    implied_dirty_price: Decimal
    iterations: int
    used_bisection_fallback: bool


class DiscountCurve:
    """Immutable zero/discount curve with log-linear discount factor interpolation.

    Log-linear DF interpolation:
        For t in [t_i, t_{i+1}], alpha = (t - t_i) / (t_{i+1} - t_i),
        DF(t) = DF(t_i) * (DF(t_{i+1}) / DF(t_i)) ^ alpha.
    Beyond t_max, extrapolates with constant last forward rate along the final segment.
    """

    def __init__(self, spec: DiscountCurveSpec) -> None:
        self.curve_id: str = spec.curve_id
        self.as_of_date: date = spec.as_of_date

        tenors: list[Decimal] = []
        dfs: list[Decimal] = []

        for p in spec.pillars:
            if p.discount_factor is not None:
                df = p.discount_factor
            else:
                assert p.zero_rate is not None
                df = self._zero_rate_to_df(p.tenor_years, p.zero_rate, spec.compounding)
            if p.tenor_years == ZERO and df != ONE:
                raise CurveError(f"Curve {spec.curve_id} must have DF(0) == 1, got {df}")
            tenors.append(p.tenor_years)
            dfs.append(df)

        if tenors[0] > ZERO:
            tenors.insert(0, ZERO)
            dfs.insert(0, ONE)

        if len(tenors) < 2:
            raise CurveError(f"Curve {spec.curve_id} needs at least one positive-tenor pillar")

        self._tenors: tuple[Decimal, ...] = tuple(tenors)
        self._dfs: tuple[Decimal, ...] = tuple(dfs)

    @staticmethod
    def _zero_rate_to_df(
        tenor: Decimal, rate: Decimal, compounding: Literal["CONTINUOUS", "ANNUAL", "SEMI_ANNUAL"]
    ) -> Decimal:
        if tenor == ZERO:
            return ONE
        if compounding == "CONTINUOUS":
            return DECIMAL_CONTEXT.exp(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(rate, tenor)))
        freq = Decimal(1) if compounding == "ANNUAL" else Decimal(2)
        base = DECIMAL_CONTEXT.add(ONE, DECIMAL_CONTEXT.divide(rate, freq))
        if base <= ZERO:
            raise CurveError(f"Zero rate {rate} gives non-positive compounding base {base}")
        return DECIMAL_CONTEXT.power(base, DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(freq, tenor)))

    @property
    def pillars(self) -> tuple[tuple[Decimal, Decimal], ...]:
        """Return normalized `(tenor_years, discount_factor)` pillar pairs."""
        return tuple(zip(self._tenors, self._dfs, strict=True))

    def discount_factor(self, tenor_years: Decimal | int | str) -> Decimal:
        """Interpolate discount factor DF(t) using exact log-linear DF interpolation."""
        t = to_decimal(tenor_years, "tenor_years")
        if t < ZERO:
            raise CurveError(f"Cannot query curve at negative tenor t={t}")
        if t == ZERO:
            return ONE

        n = len(self._tenors)
        if t >= self._tenors[-1]:
            i = n - 2
        else:
            idx = bisect_right(self._tenors, t)
            i = max(0, min(idx - 1, n - 2))

        t0 = self._tenors[i]
        t1 = self._tenors[i + 1]
        df0 = self._dfs[i]
        df1 = self._dfs[i + 1]

        if t == t0:
            return df0
        if t == t1:
            return df1

        alpha = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.subtract(t, t0), DECIMAL_CONTEXT.subtract(t1, t0)
        )
        ratio = DECIMAL_CONTEXT.divide(df1, df0)
        return DECIMAL_CONTEXT.multiply(df0, DECIMAL_CONTEXT.power(ratio, alpha))

    def continuous_zero_rate(self, tenor_years: Decimal | int | str) -> Decimal:
        """Return continuously compounded zero rate `-ln(DF(t)) / t` at `tenor_years > 0`."""
        t = to_decimal(tenor_years, "tenor_years")
        if t <= ZERO:
            raise CurveError("continuous_zero_rate requires tenor_years > 0")
        df = self.discount_factor(t)
        return DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.ln(df)), t)


def _curve_price_and_deriv(
    flows_with_times: tuple[tuple[CashFlow, Decimal, Decimal], ...],
    curve: DiscountCurve,
    z_spread: Decimal,
) -> tuple[Decimal, Decimal]:
    """Compute `P_curve(s) = sum CF_k * DF(t_k) * exp(-s * t_k)` and `dP_ds`."""
    total = ZERO
    dp_ds = ZERO
    for _, amt, t_k in flows_with_times:
        df_base = curve.discount_factor(t_k)
        spread_factor = DECIMAL_CONTEXT.exp(
            DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(z_spread, t_k))
        )
        pv = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(amt, df_base), spread_factor)
        total = DECIMAL_CONTEXT.add(total, pv)
        dp_ds = DECIMAL_CONTEXT.add(
            dp_ds, DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(t_k, pv))
        )
    return total, dp_ds


def price_bond_from_curve(
    bond: BondTermSheet,
    settlement_date: date,
    curve: DiscountCurve,
    *,
    z_spread: Decimal | int | str = ZERO,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> CurvePricingResult:
    """Price a bond against a DiscountCurve with an additive continuous Z-spread."""
    spread_dec = to_decimal(z_spread, "z_spread")
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )

    if settlement_date >= bond.maturity_date:
        z0 = round_decimal(ZERO, rounding_policy.price_quantizer)
        return CurvePricingResult(
            bond_id=bond.bond_id,
            curve_id=curve.curve_id,
            settlement_date=settlement_date,
            z_spread=round_decimal(spread_dec, rounding_policy.rate_quantizer),
            dirty_price=z0,
            clean_price=z0,
            accrued_interest=z0,
            dirty_price_exact=ZERO,
            clean_price_exact=ZERO,
            accrued_interest_exact=ZERO,
            is_matured=True,
        )

    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    accrued_exact, _ = calculate_accrued_interest(bond, sched, settlement_date)
    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    dirty_exact, _ = _curve_price_and_deriv(flows_with_times, curve, spread_dec)
    clean_exact = DECIMAL_CONTEXT.subtract(dirty_exact, accrued_exact)

    return CurvePricingResult(
        bond_id=bond.bond_id,
        curve_id=curve.curve_id,
        settlement_date=settlement_date,
        z_spread=round_decimal(spread_dec, rounding_policy.rate_quantizer),
        dirty_price=round_decimal(dirty_exact, rounding_policy.price_quantizer),
        clean_price=round_decimal(clean_exact, rounding_policy.price_quantizer),
        accrued_interest=round_decimal(accrued_exact, rounding_policy.price_quantizer),
        dirty_price_exact=dirty_exact,
        clean_price_exact=clean_exact,
        accrued_interest_exact=accrued_exact,
        is_matured=False,
    )


def solve_z_spread(
    bond: BondTermSheet,
    settlement_date: date,
    price: Decimal | int | str,
    curve: DiscountCurve,
    *,
    is_clean: bool = True,
    calendar: HolidayCalendar = WEEKEND_ONLY,
    schedule: CashFlowSchedule | None = None,
    tol: Decimal = SOLVER_TOL,
    max_iter: int = SOLVER_MAX_ITER,
    rounding_policy: RoundingPolicy = DEFAULT_ROUNDING_POLICY,
) -> ZSpreadSolveResult:
    """Solve continuous Z-spread `s` so `sum CF_k * DF(t_k) * exp(-s * t_k) == target_dirty`."""
    price_dec = to_decimal(price, "price")
    validate_supported_date(settlement_date, "settlement_date")
    if settlement_date < bond.issue_date:
        raise ValidationError(
            f"settlement_date ({settlement_date}) cannot precede issue_date ({bond.issue_date})"
        )
    if settlement_date >= bond.maturity_date:
        raise ValidationError(f"Cannot solve Z-spread on matured bond {bond.bond_id}")

    sched = schedule if schedule is not None else build_cashflows(bond, calendar)
    accrued_exact, _ = calculate_accrued_interest(bond, sched, settlement_date)
    target_dirty = DECIMAL_CONTEXT.add(price_dec, accrued_exact) if is_clean else price_dec
    if target_dirty <= ZERO:
        raise ValidationError(f"Target dirty price must be > 0, got {target_dirty}")

    flows_with_times, _ = compute_remaining_flows_and_times(bond, sched, settlement_date)
    lo = Z_SPREAD_BRACKET_LOW
    hi = Z_SPREAD_BRACKET_HIGH

    def obj(s: Decimal) -> Decimal:
        p, _ = _curve_price_and_deriv(flows_with_times, curve, s)
        return DECIMAL_CONTEXT.subtract(p, target_dirty)

    f_lo = obj(lo)
    for _ in range(20):
        if f_lo >= ZERO:
            break
        lo = DECIMAL_CONTEXT.multiply(lo, TWO)
        f_lo = obj(lo)

    f_hi = obj(hi)
    for _ in range(20):
        if f_hi <= ZERO:
            break
        hi = DECIMAL_CONTEXT.multiply(hi, TWO)
        f_hi = obj(hi)

    if f_lo < ZERO or f_hi > ZERO:
        raise ConvergenceError(
            f"Unable to bracket Z-spread for {bond.bond_id} in [{lo}, {hi}]"
        )

    s = ZERO if lo < ZERO < hi else DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), TWO)
    prev_step = DECIMAL_CONTEXT.subtract(hi, lo)
    used_bisect = False
    iters = 0
    converged = False
    scale = max(ONE, DECIMAL_CONTEXT.divide(target_dirty, Decimal("100")))
    eff_tol = DECIMAL_CONTEXT.multiply(tol, scale)

    for it in range(1, max_iter + 1):
        iters = it
        p_val, dp_ds = _curve_price_and_deriv(flows_with_times, curve, s)
        f_val = DECIMAL_CONTEXT.subtract(p_val, target_dirty)

        if f_val > ZERO:
            lo = s
        elif f_val < ZERO:
            hi = s
        else:
            converged = True
            break

        if abs(f_val) <= eff_tol or DECIMAL_CONTEXT.subtract(hi, lo) <= tol:
            converged = True
            break

        take_bisect = False
        if dp_ds == ZERO:
            take_bisect = True
            cand = ZERO
        else:
            delta = DECIMAL_CONTEXT.divide(f_val, dp_ds)
            cand = DECIMAL_CONTEXT.subtract(s, delta)
            if cand <= lo or cand >= hi or abs(delta) > DECIMAL_CONTEXT.multiply(Decimal("0.5"), prev_step):
                take_bisect = True

        if take_bisect:
            used_bisect = True
            s_next = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), TWO)
            cur_step = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(hi, lo), TWO)
        else:
            s_next = cand
            cur_step = abs(DECIMAL_CONTEXT.subtract(s_next, s))

        prev_step = cur_step
        s = s_next
        if cur_step <= tol:
            p_chk, _ = _curve_price_and_deriv(flows_with_times, curve, s)
            if abs(DECIMAL_CONTEXT.subtract(p_chk, target_dirty)) <= DECIMAL_CONTEXT.multiply(eff_tol, Decimal("100")):
                converged = True
                break

    if not converged:
        raise ConvergenceError(
            f"Z-spread solver failed to converge for {bond.bond_id} within {max_iter} iterations"
        )

    implied_dirty, _ = _curve_price_and_deriv(flows_with_times, curve, s)
    return ZSpreadSolveResult(
        bond_id=bond.bond_id,
        curve_id=curve.curve_id,
        settlement_date=settlement_date,
        z_spread=round_decimal(s, rounding_policy.rate_quantizer),
        z_spread_exact=s,
        target_dirty_price=target_dirty,
        implied_dirty_price=round_decimal(implied_dirty, rounding_policy.price_quantizer),
        iterations=iters,
        used_bisection_fallback=used_bisect,
    )
