"""Smoke tests verifying package skeleton, Decimal context invariants, and CLI."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

import pytest

from bondengine import __version__
from bondengine.cli import main
from bondengine.config import DECIMAL_CONTEXT, to_decimal
from bondengine.errors import ValidationError


def test_decimal_context_invariants() -> None:
    """Canonical Decimal context must be 34-digit ROUND_HALF_EVEN."""
    assert DECIMAL_CONTEXT.prec == 34
    assert DECIMAL_CONTEXT.rounding == ROUND_HALF_EVEN


def test_to_decimal_rejects_float_and_nan() -> None:
    """Mixing float, bool, or non-finite values into Decimal path must fail fast."""
    assert to_decimal("100.125", "price") == Decimal("100.125")
    assert to_decimal(42, "days") == Decimal("42")
    with pytest.raises(ValidationError):
        to_decimal(100.5, "price")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        to_decimal("NaN", "price")
    with pytest.raises(ValidationError):
        to_decimal(True, "flag")  # type: ignore[arg-type]


def test_cli_version_smoke(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI --version exits 0 and prints semantic version."""
    exit_code = main(["--version"])
    assert exit_code == 0
    assert __version__ in capsys.readouterr().out
