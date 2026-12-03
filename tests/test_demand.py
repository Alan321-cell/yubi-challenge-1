"""Tests for order-book demand curve, OLS elasticity fit, CI, and market clearing (F11)."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

import pytest

from bondengine.conventions.daycount import DayCountConvention
from bondengine.demand import (
    OrderBid,
    OrderBookSpec,
    analyze_order_book_demand,
    build_cumulative_demand_curve,
    fit_constant_elasticity_ols,
    student_t_critical_975,
)
from bondengine.errors import ElasticityError
from bondengine.instruments import BondTermSheet
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency


def _benchmark_bond() -> BondTermSheet:
    return BondTermSheet(
        bond_id="TEST-AUCTION-BOND",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.07"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2035, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )


def test_student_t_critical_matches_standard_values() -> None:
    """Pure-Python Student-t quantile matches standard reference values across df."""
    assert abs(student_t_critical_975(1) - 12.7062047) < 1e-5
    assert abs(student_t_critical_975(10) - 2.2281389) < 1e-5
    assert abs(student_t_critical_975(1000) - 1.962339) < 1e-4


def test_synthetic_constant_elasticity_recovery_and_clearing_f11() -> None:
    """F11: non-increasing demand, eps <= 0, true elasticity recovered inside 95% CI, clearing yield."""
    bond = _benchmark_bond()
    true_eps = -4.0
    prices = [Decimal(f"{102.0 - 0.25 * i:.2f}") for i in range(15)]

    # Build bids so exact cumulative demand equals 1000 * (P / 100)^(-4)
    bids: list[OrderBid] = []
    prev_cum = Decimal("0")
    for idx, p in enumerate(prices):
        cum_target = Decimal(str(round(1000.0 * ((float(p) / 100.0) ** true_eps), 6)))
        marg = cum_target - prev_cum
        if marg > Decimal("0"):
            bids.append(OrderBid(bid_id=f"B-{idx}", limit_price=p, quantity=marg))
            prev_cum = cum_target

    book = OrderBookSpec(
        orderbook_id="SYNTH-ELAST",
        bond_id="TEST-AUCTION-BOND",
        settlement_date=date(2025, 1, 15),
        is_clean_price=True,
        target_issue_size=Decimal("1000"),
        bids=tuple(bids),
    )

    res = analyze_order_book_demand(book, bond)
    assert not res.is_undersubscribed
    assert res.clearing_price == Decimal("100.00")
    assert res.clearing_yield is not None
    # Par bond at clean price 100.00 on coupon date => clearing yield == 7%
    assert abs(res.clearing_yield - Decimal("0.07")) < Decimal("1e-7")

    # Verify clearing price repriced equals clearing price
    repriced = price_bond_from_yield(bond, date(2025, 1, 15), res.clearing_yield)
    assert abs(repriced.clean_price - Decimal("100.000000")) < Decimal("1e-5")

    # Non-increasing cumulative demand in ascending price
    asc_curve = sorted(res.demand_curve, key=lambda lvl: lvl.price)
    for a, b in itertools.pairwise(asc_curve):
        assert a.cumulative_quantity >= b.cumulative_quantity

    assert res.ols_fit is not None
    assert res.ols_fit.elasticity <= 0.0
    assert res.ols_fit.ci_95_low is not None and res.ols_fit.ci_95_high is not None
    assert res.ols_fit.ci_95_low <= true_eps <= res.ols_fit.ci_95_high
    assert res.ols_fit.r_squared > 0.9999
    assert res.empirical_point_elasticity is not None and res.empirical_point_elasticity <= 0.0
    assert res.empirical_marginal_price_impact is not None and res.empirical_marginal_price_impact <= 0.0
    assert res.parametric_marginal_price_impact is not None and res.parametric_marginal_price_impact < 0.0


def test_degenerate_undersubscribed_and_invalid_orderbooks_f11() -> None:
    """Empty/duplicate order books raise ElasticityError; undersubscribed and 1-tier books behave safely."""
    with pytest.raises(ElasticityError):
        build_cumulative_demand_curve(())
    with pytest.raises(ElasticityError):
        OrderBid(bid_id="NEG-P", limit_price=Decimal("0"), quantity=Decimal("10"))
    with pytest.raises(ElasticityError):
        OrderBookSpec(
            orderbook_id="DUP",
            bond_id="X",
            settlement_date=date(2025, 1, 1),
            target_issue_size=Decimal("100"),
            bids=(
                OrderBid(bid_id="A", limit_price=Decimal("100"), quantity=Decimal("50")),
                OrderBid(bid_id="A", limit_price=Decimal("99"), quantity=Decimal("50")),
            ),
        )

    # Single price tier (all bids at 100.00): degenerate slope (ols_fit is None), still clears cleanly!
    single_tier = OrderBookSpec(
        orderbook_id="ONE-TIER",
        bond_id="TEST-AUCTION-BOND",
        settlement_date=date(2025, 1, 15),
        target_issue_size=Decimal("80"),
        bids=(
            OrderBid(bid_id="B1", limit_price=Decimal("100"), quantity=Decimal("50")),
            OrderBid(bid_id="B2", limit_price=Decimal("100"), quantity=Decimal("50")),
        ),
    )
    res_one = analyze_order_book_demand(single_tier, _benchmark_bond())
    assert res_one.ols_fit is None
    assert res_one.clearing_price == Decimal("100")
    assert res_one.clearing_cumulative_quantity == 100.0

    # Two price tiers => slope estimated, SE/CI None (df == 0)
    two_tier = OrderBookSpec(
        orderbook_id="TWO-TIER",
        bond_id="TEST-AUCTION-BOND",
        settlement_date=date(2025, 1, 15),
        target_issue_size=Decimal("150"),
        bids=(
            OrderBid(bid_id="B1", limit_price=Decimal("101"), quantity=Decimal("60")),
            OrderBid(bid_id="B2", limit_price=Decimal("99"), quantity=Decimal("60")),
        ),
    )
    res_two = analyze_order_book_demand(two_tier)
    assert res_two.is_undersubscribed is True
    assert res_two.clearing_price is None
    assert res_two.ols_fit is not None
    assert res_two.ols_fit.standard_error is None

    fit_none = fit_constant_elasticity_ols(res_one.demand_curve)
    assert fit_none is None
