"""Determinism tests across repeated runs, shuffled inputs, chunk sizes, and 1/2/4/8 workers (F6)."""

from __future__ import annotations

import hashlib
import random
from pathlib import Path

from bondengine.batch import (
    evaluate_cases,
    generate_synthetic_bullet_batch,
    price_vectorized_batch,
)
from bondengine.config import DEFAULT_SEED
from bondengine.conventions.calendars import CalendarRegistry
from bondengine.io import load_bonds_file, load_curve_file
from bondengine.report import build_deterministic_payload, payload_sha256

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _vector_digest(arr_tuple: tuple[bytes, ...]) -> str:
    h = hashlib.sha256()
    for b in arr_tuple:
        h.update(b)
    return h.hexdigest()


def test_vectorized_determinism_across_chunks_and_workers_f6() -> None:
    """F6: Chunk sizes and 1/2/4/8 workers produce bit-identical IEEE-754 output arrays."""
    batch = generate_synthetic_bullet_batch(5000, seed=DEFAULT_SEED, yield_quoted_fraction=0.5)

    digests: list[str] = []
    for workers, chunk in [(1, 5000), (1, 137), (2, 1000), (4, 777), (8, 500)]:
        out = price_vectorized_batch(batch, workers=workers, chunk_size=chunk)
        digests.append(
            _vector_digest(
                (
                    out.yields.tobytes(),
                    out.dirty_prices.tobytes(),
                    out.clean_prices.tobytes(),
                    out.modified_duration.tobytes(),
                    out.convexity.tobytes(),
                    out.dv01.tobytes(),
                )
            )
        )

    assert len(set(digests)) == 1


def test_end_to_end_determinism_shuffled_and_sharded_f6() -> None:
    """F6: Same input twice, shuffled input order, and workers=1/2/4/8 give identical SHA-256."""
    calendars = CalendarRegistry.from_directory(DATA_DIR)
    curve = load_curve_file(DATA_DIR / "sample_curve.json")
    cases = load_bonds_file(DATA_DIR / "sample_bonds.json")

    rng = random.Random(DEFAULT_SEED)
    shuffled = list(cases)
    rng.shuffle(shuffled)

    hashes: list[str] = []
    for run_cases, workers in [
        (cases, 1),
        (cases, 1),
        (shuffled, 1),
        (cases, 2),
        (shuffled, 4),
        (shuffled, 8),
    ]:
        records = evaluate_cases(run_cases, calendars=calendars, curve=curve, workers=workers, mode="both")
        payload = build_deterministic_payload(records, curve_id=curve.curve_id)
        hashes.append(payload_sha256(payload))

    assert len(set(hashes)) == 1
