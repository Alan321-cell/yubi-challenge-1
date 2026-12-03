"""Typed domain exceptions for deterministic error handling."""

from __future__ import annotations


class BondEngineError(Exception):
    """Base exception for all bond pricing engine errors."""


class ValidationError(BondEngineError):
    """Raised when term-sheet, market-data, or CLI inputs violate domain invariants."""


class UnknownConventionError(ValidationError):
    """Raised when an unsupported day-count, business-day, or calendar convention is requested."""


class ScheduleError(BondEngineError):
    """Raised when a consistent coupon schedule cannot be constructed from term-sheet dates."""


class ConvergenceError(BondEngineError):
    """Raised when yield or spread root-finding fails to bracket or converge within tolerance."""


class CurveError(BondEngineError):
    """Raised when discount curve pillars are invalid, non-monotonic, or out of bounds."""


class ElasticityError(BondEngineError):
    """Raised when order-book data cannot support demand elasticity or market-clearing analysis."""
