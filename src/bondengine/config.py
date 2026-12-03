"""Central configuration, Decimal context, rounding policies, and numerical tolerances.

All numerical constants, tolerances, and the single canonical IEEE 754-2008 decimal128
Decimal context (prec=34, rounding=ROUND_HALF_EVEN) live in this module. No other module
may construct or mutate a Decimal context or hardcode ad-hoc tolerances.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation

from bondengine.errors import ValidationError

# Single explicit Decimal context used across the entire exact reference engine.
# prec=34 matches IEEE 754 decimal128; ROUND_HALF_EVEN avoids cumulative bias.
DECIMAL_PRECISION: int = 34
DECIMAL_CONTEXT: Context = Context(prec=DECIMAL_PRECISION, rounding=ROUND_HALF_EVEN)

# Canonical Decimal constants constructed exclusively from integers/strings.
ZERO: Decimal = Decimal("0")
ONE: Decimal = Decimal("1")
TWO: Decimal = Decimal("2")
HUNDRED: Decimal = Decimal("100")
BASIS_POINT: Decimal = Decimal("0.0001")

# Output rounding quantizers (applied strictly at output boundaries, never mid-chain).
PRICE_QUANTIZER: Decimal = Decimal("0.000001")      # 6 decimal places for prices & accrued
CASH_QUANTIZER: Decimal = Decimal("0.01")           # 2 decimal places for cash disbursements
RATE_QUANTIZER: Decimal = Decimal("0.00000001")     # 8 decimal places for yields/spreads

# Solver & numerical parity tolerances.
ROUND_TRIP_PRICE_TOL: Decimal = Decimal("1e-10")    # F1: price(yield(price)) parity
DIRTY_CLEAN_IDENTITY_TOL: Decimal = Decimal("1e-9") # F4: |dirty - (clean + accrued)|
SOLVER_TOL: Decimal = Decimal("1e-13")              # Root-finder stopping tolerance
SOLVER_MAX_ITER: int = 100
YIELD_BRACKET_LOW: Decimal = Decimal("-0.20")       # -20% floor for Newton/bisection
YIELD_BRACKET_HIGH: Decimal = Decimal("5.00")       # +500% ceiling for distressed yields
Z_SPREAD_BRACKET_LOW: Decimal = Decimal("-0.50")
Z_SPREAD_BRACKET_HIGH: Decimal = Decimal("5.00")

# Vectorized NumPy vs Decimal parity tolerance (per 100 face value).
NUMPY_PRICE_ABS_TOL: float = 1e-8
NUMPY_YIELD_ABS_TOL: float = 1e-9
RISK_FD_BUMP: Decimal = Decimal("0.00001")          # 0.1 bp central difference bump
RISK_FD_REL_TOL: float = 1e-5

# Calendar & date bounds (explicitly guard extreme nonsense dates).
MIN_SUPPORTED_DATE: date = date(1900, 1, 1)
MAX_SUPPORTED_DATE: date = date(2200, 12, 31)

# Explicit deterministic seed for synthetic datasets and benchmarks.
DEFAULT_SEED: int = 20261204


@dataclass(frozen=True)
class RoundingPolicy:
    """Immutable output rounding policy applied at reporting/serialization boundaries."""

    price_dp: int = 6
    cash_dp: int = 2
    rate_dp: int = 8

    @property
    def price_quantizer(self) -> Decimal:
        return Decimal(1).scaleb(-self.price_dp)

    @property
    def cash_quantizer(self) -> Decimal:
        return Decimal(1).scaleb(-self.cash_dp)

    @property
    def rate_quantizer(self) -> Decimal:
        return Decimal(1).scaleb(-self.rate_dp)


DEFAULT_ROUNDING_POLICY: RoundingPolicy = RoundingPolicy()


def to_decimal(value: Decimal | int | str, field_name: str = "value") -> Decimal:
    """Convert an int, str, or Decimal into a validated Decimal without touching float.

    Raises ValidationError if a float, NaN, Infinity, or unparseable value is supplied.
    """
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} cannot be a bool")
    if isinstance(value, float):
        raise ValidationError(
            f"{field_name} received a Python float ({value!r}); pass str, int, or Decimal to preserve exact precision"
        )
    try:
        dec = value if isinstance(value, Decimal) else DECIMAL_CONTEXT.create_decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{field_name} is not a valid finite decimal: {value!r}") from exc
    if not dec.is_finite():
        raise ValidationError(f"{field_name} must be finite, got {value!r}")
    return dec


def round_decimal(value: Decimal, quantizer: Decimal) -> Decimal:
    """Round a Decimal using the canonical context (ROUND_HALF_EVEN)."""
    return DECIMAL_CONTEXT.quantize(value, quantizer)
