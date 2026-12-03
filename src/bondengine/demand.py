"""Order-book price elasticity of demand, OLS log-log calibration, and market clearing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from bondengine.conventions.calendars import WEEKEND_ONLY, HolidayCalendar
from bondengine.errors import ElasticityError
from bondengine.instruments import BondTermSheet, ExactDecimal, StrictDate
from bondengine.yield_solver import solve_yield_from_price


class OrderBid(BaseModel):
    """Single institutional or retail bid in a primary/secondary bond order book."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bid_id: str = Field(min_length=1)
    limit_price: ExactDecimal
    quantity: ExactDecimal

    @model_validator(mode="after")
    def _validate_bid(self) -> OrderBid:
        if self.limit_price <= Decimal("0"):
            raise ElasticityError(f"Bid {self.bid_id} limit_price must be > 0, got {self.limit_price}")
        if self.quantity <= Decimal("0"):
            raise ElasticityError(f"Bid {self.bid_id} quantity must be > 0, got {self.quantity}")
        return self


class OrderBookSpec(BaseModel):
    """Validated order-book snapshot coupled to a reference bond for yield discovery."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    orderbook_id: str = Field(min_length=1)
    bond_id: str = Field(min_length=1)
    settlement_date: StrictDate
    is_clean_price: bool = True
    target_issue_size: ExactDecimal
    bids: tuple[OrderBid, ...] = ()

    @model_validator(mode="after")
    def _validate_book(self) -> OrderBookSpec:
        if self.target_issue_size <= Decimal("0"):
            raise ElasticityError(
                f"target_issue_size must be > 0, got {self.target_issue_size}"
            )
        seen_ids: set[str] = set()
        for b in self.bids:
            if b.bid_id in seen_ids:
                raise ElasticityError(f"Duplicate bid_id in order book: {b.bid_id!r}")
            seen_ids.add(b.bid_id)
        return self


@dataclass(frozen=True)
class CumulativeDemandLevel:
    """Single distinct price tier on the aggregated cumulative demand step curve."""

    price: float
    marginal_quantity: float
    cumulative_quantity: float


@dataclass(frozen=True)
class ConstantElasticityFit:
    """OLS fit of `ln(Q) = ln(Q0) + eps * ln(P / P0)` across cumulative demand tiers."""

    p0: float
    q0: float
    elasticity: float
    standard_error: float | None
    ci_95_low: float | None
    ci_95_high: float | None
    r_squared: float
    n_levels: int


@dataclass(frozen=True)
class OrderBookAnalysisResult:
    """Full order-book demand elasticity, market-clearing price/yield, and impact metrics."""

    orderbook_id: str
    bond_id: str
    settlement_date: date
    target_issue_size: float
    total_bid_quantity: float
    is_undersubscribed: bool
    clearing_price: Decimal | None
    clearing_yield: Decimal | None
    clearing_cumulative_quantity: float | None
    empirical_point_elasticity: float | None
    empirical_marginal_price_impact: float | None
    parametric_marginal_price_impact: float | None
    ols_fit: ConstantElasticityFit | None
    demand_curve: tuple[CumulativeDemandLevel, ...]


def _betacf(a: float, b: float, x: float) -> float:
    """Evaluate regularized incomplete beta continued fraction (Numerical Recipes Lentz)."""
    max_iter = 200
    eps = 3.0e-14
    fpmin = 1.0e-300

    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d

    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c

        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """Compute regularized incomplete beta function I_x(a, b) for x in [0, 1]."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_critical_975(df: int) -> float:
    """Compute exact two-tailed 95% Student-t critical value t_{0.975, df} via bisection."""
    if df <= 0:
        raise ElasticityError(f"Degrees of freedom must be >= 1, got {df}")
    if df == 1:
        return 12.706204736174696
    lo = 1.95
    hi = 15.0
    target_two_tail = 0.05
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        x = df / (df + mid * mid)
        two_tail = _regularized_incomplete_beta(0.5 * df, 0.5, x)
        if two_tail > target_two_tail:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def build_cumulative_demand_curve(
    bids: tuple[OrderBid, ...],
) -> tuple[list[tuple[Decimal, Decimal, Decimal]], tuple[CumulativeDemandLevel, ...]]:
    """Aggregate bids into descending distinct price tiers with non-increasing cumulative demand."""
    if not bids:
        raise ElasticityError("Cannot build demand curve from an empty order book")

    qty_by_price: dict[Decimal, Decimal] = {}
    for b in bids:
        qty_by_price[b.limit_price] = qty_by_price.get(b.limit_price, Decimal("0")) + b.quantity

    sorted_prices = sorted(qty_by_price.keys(), reverse=True)
    exact_tiers: list[tuple[Decimal, Decimal, Decimal]] = []
    levels: list[CumulativeDemandLevel] = []

    cum_q = Decimal("0")
    for p in sorted_prices:
        marg_q = qty_by_price[p]
        cum_q = cum_q + marg_q
        exact_tiers.append((p, marg_q, cum_q))
        levels.append(
            CumulativeDemandLevel(
                price=float(p),
                marginal_quantity=float(marg_q),
                cumulative_quantity=float(cum_q),
            )
        )
    return exact_tiers, tuple(levels)


def fit_constant_elasticity_ols(
    levels: tuple[CumulativeDemandLevel, ...],
) -> ConstantElasticityFit | None:
    """Fit `Q = Q0 * (P / P0)^eps` by OLS on `(ln P, ln Q)`.

    Returns None when fewer than 2 distinct price tiers exist (degenerate slope).
    When `n_levels >= 3`, computes exact OLS standard error and 95% Student-t CI.
    """
    n = len(levels)
    if n < 2:
        return None

    xs = [math.log(lvl.price) for lvl in levels]
    ys = [math.log(lvl.cumulative_quantity) for lvl in levels]

    x_bar = sum(xs) / n
    y_bar = sum(ys) / n
    s_xx = sum((x - x_bar) ** 2 for x in xs)
    s_xy = sum((x - x_bar) * (y - y_bar) for x, y in zip(xs, ys, strict=True))
    s_yy = sum((y - y_bar) ** 2 for y in ys)

    if s_xx <= 0.0:
        return None

    eps = s_xy / s_xx
    alpha = y_bar - eps * x_bar
    p0 = math.exp(x_bar)
    q0 = math.exp(alpha + eps * x_bar)  # equals exp(y_bar) by centering at P0

    sse = sum((y - (alpha + eps * x)) ** 2 for x, y in zip(xs, ys, strict=True))
    r_squared = 1.0 - (sse / s_yy) if s_yy > 0.0 else 1.0
    r_squared = max(0.0, min(1.0, r_squared))

    if n >= 3:
        df = n - 2
        se = math.sqrt(max(0.0, sse) / (df * s_xx))
        t_crit = student_t_critical_975(df)
        ci_low = eps - t_crit * se
        ci_high = eps + t_crit * se
    else:
        se = None
        ci_low = None
        ci_high = None

    return ConstantElasticityFit(
        p0=p0,
        q0=q0,
        elasticity=eps,
        standard_error=se,
        ci_95_low=ci_low,
        ci_95_high=ci_high,
        r_squared=r_squared,
        n_levels=n,
    )


def analyze_order_book_demand(
    orderbook: OrderBookSpec,
    bond: BondTermSheet | None = None,
    *,
    calendar: HolidayCalendar = WEEKEND_ONLY,
) -> OrderBookAnalysisResult:
    """Analyze order-book price elasticity of demand and solve market-clearing price & yield.

    - Finds the highest price level `P*` at which cumulative bid demand >= `target_issue_size`.
    - Solves the corresponding market-clearing yield via `solve_yield_from_price` when `bond` is supplied.
    - Computes empirical step point elasticity `eps(P*) = (P*/Q*) * (dQ/dP)` and marginal price
      impact `dP/dQ`, alongside the constant-elasticity OLS fit with SE and 95% CI.
    """
    exact_tiers, levels = build_cumulative_demand_curve(orderbook.bids)
    ols_fit = fit_constant_elasticity_ols(levels)
    total_qty = float(exact_tiers[-1][2])

    clearing_idx: int | None = None
    for idx, (_, _, cum_q) in enumerate(exact_tiers):
        if cum_q >= orderbook.target_issue_size:
            clearing_idx = idx
            break

    if clearing_idx is None:
        return OrderBookAnalysisResult(
            orderbook_id=orderbook.orderbook_id,
            bond_id=orderbook.bond_id,
            settlement_date=orderbook.settlement_date,
            target_issue_size=float(orderbook.target_issue_size),
            total_bid_quantity=total_qty,
            is_undersubscribed=True,
            clearing_price=None,
            clearing_yield=None,
            clearing_cumulative_quantity=None,
            empirical_point_elasticity=None,
            empirical_marginal_price_impact=None,
            parametric_marginal_price_impact=None,
            ols_fit=ols_fit,
            demand_curve=levels,
        )

    clearing_price_dec, _, clearing_cum_dec = exact_tiers[clearing_idx]
    clearing_price_flt = float(clearing_price_dec)
    clearing_cum_flt = float(clearing_cum_dec)

    clearing_yield_dec: Decimal | None = None
    if bond is not None:
        if bond.bond_id != orderbook.bond_id:
            raise ElasticityError(
                f"OrderBook bond_id ({orderbook.bond_id}) does not match BondTermSheet ({bond.bond_id})"
            )
        solved = solve_yield_from_price(
            bond,
            orderbook.settlement_date,
            clearing_price_dec,
            is_clean=orderbook.is_clean_price,
            calendar=calendar,
        )
        clearing_yield_dec = solved.yield_rate

    # Empirical secant slope dQ/dP across neighboring distinct tiers around clearing_idx.
    emp_elast: float | None = None
    emp_impact: float | None = None
    if len(levels) >= 2:
        if 0 < clearing_idx < len(levels) - 1:
            hi_lvl = levels[clearing_idx - 1]
            lo_lvl = levels[clearing_idx + 1]
        elif clearing_idx == 0:
            hi_lvl = levels[0]
            lo_lvl = levels[1]
        else:
            hi_lvl = levels[-2]
            lo_lvl = levels[-1]

        dp = hi_lvl.price - lo_lvl.price  # > 0
        dq = hi_lvl.cumulative_quantity - lo_lvl.cumulative_quantity  # <= 0
        if dp > 0.0:
            dq_dp = dq / dp
            emp_elast = (clearing_price_flt / clearing_cum_flt) * dq_dp
            emp_impact = (dp / dq) if dq < 0.0 else None

    param_impact: float | None = None
    if ols_fit is not None and ols_fit.elasticity < 0.0:
        param_impact = clearing_price_flt / (ols_fit.elasticity * clearing_cum_flt)

    return OrderBookAnalysisResult(
        orderbook_id=orderbook.orderbook_id,
        bond_id=orderbook.bond_id,
        settlement_date=orderbook.settlement_date,
        target_issue_size=float(orderbook.target_issue_size),
        total_bid_quantity=total_qty,
        is_undersubscribed=False,
        clearing_price=clearing_price_dec,
        clearing_yield=clearing_yield_dec,
        clearing_cumulative_quantity=clearing_cum_flt,
        empirical_point_elasticity=emp_elast,
        empirical_marginal_price_impact=emp_impact,
        parametric_marginal_price_impact=param_impact,
        ols_fit=ols_fit,
        demand_curve=levels,
    )
