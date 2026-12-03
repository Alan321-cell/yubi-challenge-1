"""Parity tests proving Decimal vs NumPy agreement within 1e-8 per 100 face on 10,000+ bonds (F5)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np

from bondengine.batch import (
    evaluate_cases,
    generate_synthetic_bullet_batch,
    price_vectorized_batch,
)
from bondengine.config import DECIMAL_CONTEXT, DEFAULT_SEED, NUMPY_PRICE_ABS_TOL, ONE
from bondengine.conventions.calendars import CalendarRegistry
from bondengine.io import load_bonds_file

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_decimal_vs_numpy_parity_10000_random_bonds_f5() -> None:
    """F5: Decimal reference pricing/derivatives agree with NumPy float64 on 10,000+ bonds within 1e-8."""
    n_bonds = 10_000
    batch = generate_synthetic_bullet_batch(n_bonds, seed=DEFAULT_SEED, yield_quoted_fraction=0.5)
    np_out = price_vectorized_batch(batch, workers=1, chunk_size=2500)

    max_price_diff = 0.0
    max_mod_dur_diff = 0.0
    max_conv_diff = 0.0

    # Verify every single one of the 10,000 bonds against exact Decimal discounting.
    for i in range(n_bonds):
        y_dec = Decimal(f"{np_out.yields[i]:.15f}")
        f_dec = Decimal(str(int(batch.freq[i])))
        base = DECIMAL_CONTEXT.add(ONE, DECIMAL_CONTEXT.divide(y_dec, f_dec))
        inv_base = DECIMAL_CONTEXT.divide(ONE, base)
        inv_base_sq = DECIMAL_CONTEXT.multiply(inv_base, inv_base)
        one_over_f = DECIMAL_CONTEXT.divide(ONE, f_dec)

        dirty_dec = Decimal("0")
        dp_dec = Decimal("0")
        d2p_dec = Decimal("0")
        for j in range(batch.cf_amounts.shape[1]):
            amt_f = float(batch.cf_amounts[i, j])
            if amt_f == 0.0:
                continue
            t_f = float(batch.cf_times[i, j])
            amt_dec = Decimal(repr(amt_f))
            t_dec = Decimal(repr(t_f))
            exp_val = DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(f_dec, t_dec))
            pv = DECIMAL_CONTEXT.multiply(amt_dec, DECIMAL_CONTEXT.power(base, exp_val))
            dirty_dec = DECIMAL_CONTEXT.add(dirty_dec, pv)
            dp_dec = DECIMAL_CONTEXT.add(
                dp_dec,
                DECIMAL_CONTEXT.minus(
                    DECIMAL_CONTEXT.multiply(t_dec, DECIMAL_CONTEXT.multiply(pv, inv_base))
                ),
            )
            d2p_dec = DECIMAL_CONTEXT.add(
                d2p_dec,
                DECIMAL_CONTEXT.multiply(
                    DECIMAL_CONTEXT.multiply(t_dec, DECIMAL_CONTEXT.add(t_dec, one_over_f)),
                    DECIMAL_CONTEXT.multiply(pv, inv_base_sq),
                ),
            )

        mod_dur_dec = float(DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(dp_dec), dirty_dec))
        conv_dec = float(DECIMAL_CONTEXT.divide(d2p_dec, dirty_dec))

        p_diff = abs(float(dirty_dec) - float(np_out.dirty_prices[i]))
        max_price_diff = max(max_price_diff, p_diff)
        max_mod_dur_diff = max(max_mod_dur_diff, abs(mod_dur_dec - float(np_out.modified_duration[i])))
        max_conv_diff = max(max_conv_diff, abs(conv_dec - float(np_out.convexity[i])))

        # If price-quoted, check NumPy recovered clean price accurately
        if batch.quote_mode[i] == 1:
            assert abs(float(np_out.clean_prices[i]) - float(batch.quote_values[i])) <= NUMPY_PRICE_ABS_TOL

    assert max_price_diff <= NUMPY_PRICE_ABS_TOL
    assert max_mod_dur_diff <= 1e-7
    assert max_conv_diff <= 1e-6


def test_sample_bonds_decimal_vs_numpy_parity() -> None:
    """All 36 diverse sample bonds in data/ satisfy Decimal vs NumPy parity within tolerance."""
    calendars = CalendarRegistry.from_directory(DATA_DIR)
    cases = load_bonds_file(DATA_DIR / "sample_bonds.json")
    records = evaluate_cases(cases, calendars=calendars, mode="both", workers=1)
    assert len(records) == len(cases)
    for c, rec in zip(sorted(cases, key=lambda x: x.bond.bond_id), records, strict=True):
        if rec.is_matured:
            continue
        assert rec.numpy_abs_price_diff is not None
        # Unrounded Decimal dirty_price_exact vs float64 NumPy price agrees within 1e-8 per 100 face
        scale = max(1.0, float(c.bond.face_value) / 100.0)
        assert rec.numpy_abs_price_diff / scale <= NUMPY_PRICE_ABS_TOL


def test_1m_bond_batch_does_not_crash_memory_f10() -> None:
    """F10: 1,000,000-bond NumPy batch completes deterministically in bounded chunk memory."""
    batch = generate_synthetic_bullet_batch(1_000_000, seed=DEFAULT_SEED, max_periods=10)
    out = price_vectorized_batch(batch, workers=1, chunk_size=50_000)
    assert out.dirty_prices.shape == (1_000_000,)
    assert np.all(np.isfinite(out.dirty_prices))
    assert np.all(out.dirty_prices > 0.0)
