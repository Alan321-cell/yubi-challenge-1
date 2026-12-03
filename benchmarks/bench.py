"""Quantitative benchmark suite measuring latency percentiles, Decimal vs NumPy speedup,
and 1/2/4/8-worker multiprocessing scaling across 1k, 100k, and 1M bond batches.

Run via `make bench` or `python -m benchmarks.bench`.
"""

from __future__ import annotations

import json
import os
import platform
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from bondengine.batch import generate_synthetic_bullet_batch, price_vectorized_batch
from bondengine.config import DEFAULT_SEED
from bondengine.conventions.daycount import DayCountConvention
from bondengine.instruments import BondTermSheet
from bondengine.pricing import price_bond_from_yield
from bondengine.schedule import Frequency
from bondengine.yield_solver import solve_yield_from_price


def _percentile_ms(samples_ns: list[int]) -> dict[str, float]:
    arr = np.array(samples_ns, dtype=np.float64) / 1e6
    return {
        "p50_ms": float(np.percentile(arr, 50)),
        "p95_ms": float(np.percentile(arr, 95)),
        "p99_ms": float(np.percentile(arr, 99)),
        "mean_ms": float(np.mean(arr)),
    }


def _benchmark_decimal_baseline(n_bonds: int = 1000) -> dict[str, Any]:
    """Measure exact Decimal reference throughput and per-bond latency percentiles."""
    rng = np.random.default_rng(DEFAULT_SEED)
    bond = BondTermSheet(
        bond_id="BENCH-DEC",
        face_value=Decimal("100"),
        coupon_rate=Decimal("0.075"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2034, 1, 15),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
    )
    settle = date(2025, 4, 10)
    yields = [Decimal(f"{y:.6f}") for y in rng.uniform(0.02, 0.14, size=n_bonds)]

    latencies_ns: list[int] = []
    t0 = time.perf_counter_ns()
    for i, y in enumerate(yields):
        s_t = time.perf_counter_ns()
        p = price_bond_from_yield(bond, settle, y)
        if i % 2 == 1:
            solve_yield_from_price(bond, settle, p.clean_price_exact, is_clean=True)
        latencies_ns.append(time.perf_counter_ns() - s_t)
    total_s = (time.perf_counter_ns() - t0) / 1e9

    return {
        "n_bonds": n_bonds,
        "total_seconds": total_s,
        "bonds_per_sec": n_bonds / total_s,
        "per_bond_latency": _percentile_ms(latencies_ns),
    }


def _benchmark_numpy_scale(
    n_bonds: int, *, workers: int = 1, repeats: int = 3
) -> dict[str, Any]:
    """Measure NumPy vectorized batch throughput and latency percentiles."""
    batch = generate_synthetic_bullet_batch(n_bonds, seed=DEFAULT_SEED)
    # Warm up once
    _ = price_vectorized_batch(batch, workers=workers)

    run_ns: list[int] = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        _ = price_vectorized_batch(batch, workers=workers)
        run_ns.append(time.perf_counter_ns() - t0)
    median_s = float(np.median(run_ns)) / 1e9
    return {
        "n_bonds": n_bonds,
        "workers": workers,
        "median_seconds": median_s,
        "bonds_per_sec": n_bonds / median_s,
        "batch_latency": _percentile_ms(run_ns),
    }


def run_all_benchmarks() -> dict[str, Any]:
    """Execute full benchmark suite and return structured measurements."""
    env = {
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "os": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "seed": DEFAULT_SEED,
        "workload_assumption": "50% yield-quoted / 50% clean-price-quoted (2..20 semi/annual/quarterly periods)",
    }

    dec_1k = _benchmark_decimal_baseline(1000)
    np_1k = _benchmark_numpy_scale(1000, workers=1, repeats=5)
    np_100k = _benchmark_numpy_scale(100_000, workers=1, repeats=3)
    np_1m = _benchmark_numpy_scale(1_000_000, workers=1, repeats=2)

    worker_scaling: list[dict[str, Any]] = []
    baseline_100k_s = np_100k["median_seconds"]
    for w in (1, 2, 4, 8):
        res_w = _benchmark_numpy_scale(100_000, workers=w, repeats=2)
        res_w["speedup_vs_1w"] = baseline_100k_s / res_w["median_seconds"]
        worker_scaling.append(res_w)

    worker_scaling_1m: list[dict[str, Any]] = []
    baseline_1m_s = np_1m["median_seconds"]
    for w in (1, 2, 4, 8):
        res_w = _benchmark_numpy_scale(1_000_000, workers=w, repeats=1)
        res_w["speedup_vs_1w"] = baseline_1m_s / res_w["median_seconds"]
        worker_scaling_1m.append(res_w)

    return {
        "environment": env,
        "decimal_1k": dec_1k,
        "numpy_1k": np_1k,
        "numpy_100k": np_100k,
        "numpy_1m": np_1m,
        "speedup_numpy_vs_decimal_1k": np_1k["bonds_per_sec"] / dec_1k["bonds_per_sec"],
        "worker_scaling_100k": worker_scaling,
        "worker_scaling_1m": worker_scaling_1m,
    }


def main() -> None:
    """Run benchmarks, print concise summary, and persist JSON to outputs/benchmarks.json."""
    results = run_all_benchmarks()
    out_path = Path("outputs/benchmarks.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print("=" * 84)
    print("YUBI BOND ENGINE — PERFORMANCE & SCALING BENCHMARKS")
    print("=" * 84)
    env = results["environment"]
    print(f"Environment: Python {env['python_version']} | NumPy {env['numpy_version']} | CPUs: {env['cpu_count']} | {env['os']}")
    print(f"Decimal 1k : {results['decimal_1k']['bonds_per_sec']:,.1f} bonds/s ({results['decimal_1k']['total_seconds']:.3f}s)")
    print(f"NumPy   1k : {results['numpy_1k']['bonds_per_sec']:,.1f} bonds/s ({results['numpy_1k']['median_seconds']*1000:.2f}ms)")
    print(f"NumPy 100k : {results['numpy_100k']['bonds_per_sec']:,.1f} bonds/s ({results['numpy_100k']['median_seconds']:.3f}s)")
    print(f"NumPy   1M : {results['numpy_1m']['bonds_per_sec']:,.1f} bonds/s ({results['numpy_1m']['median_seconds']:.3f}s)")
    print(f"NumPy vs Decimal speedup (1k): {results['speedup_numpy_vs_decimal_1k']:.1f}x")
    print("-" * 84)
    print("Multiprocessing Worker Scaling (100k bonds):")
    for row in results["worker_scaling_100k"]:
        print(f"  workers={row['workers']}: {row['median_seconds']:.3f}s ({row['bonds_per_sec']:,.0f} bonds/s, {row['speedup_vs_1w']:.2f}x)")
    print("Multiprocessing Worker Scaling (1M bonds):")
    for row in results["worker_scaling_1m"]:
        print(f"  workers={row['workers']}: {row['median_seconds']:.3f}s ({row['bonds_per_sec']:,.0f} bonds/s, {row['speedup_vs_1w']:.2f}x)")
    print("=" * 84)


if __name__ == "__main__":
    main()
