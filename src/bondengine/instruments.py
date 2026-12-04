"""Pydantic v2 term-sheet and market-quote models with strict financial validation.

All monetary and rate fields are validated into exact `decimal.Decimal` values without
ever converting through Python `float`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from bondengine.config import DECIMAL_CONTEXT, HUNDRED, ZERO, to_decimal
from bondengine.conventions.business_day import BusinessDayConvention
from bondengine.conventions.calendars import validate_supported_date
from bondengine.conventions.daycount import DayCountConvention
from bondengine.errors import ValidationError
from bondengine.schedule import Frequency, StubDirection


def _parse_decimal(value: Any) -> Decimal:
    """Validate and convert non-float scalar inputs to exact finite Decimal."""
    if isinstance(value, (Decimal, int, str)):
        return to_decimal(value, "decimal_field")
    raise ValidationError(f"Expected str, int, or Decimal (not float), got {type(value).__name__}")


def _parse_frequency(value: Any) -> Frequency:
    if isinstance(value, Frequency):
        return value
    if isinstance(value, (int, str)):
        return Frequency.parse(value)
    raise ValidationError(f"Invalid frequency value: {value!r}")


def _parse_day_count(value: Any) -> DayCountConvention:
    if isinstance(value, DayCountConvention):
        return value
    if isinstance(value, str):
        return DayCountConvention.parse(value)
    raise ValidationError(f"Invalid day-count value: {value!r}")


def _parse_bdc(value: Any) -> BusinessDayConvention:
    if isinstance(value, BusinessDayConvention):
        return value
    if isinstance(value, str):
        return BusinessDayConvention.parse(value)
    raise ValidationError(f"Invalid business-day convention: {value!r}")


def _parse_stub_direction(value: Any) -> StubDirection:
    if isinstance(value, StubDirection):
        return value
    if isinstance(value, str):
        norm = value.strip().upper()
        try:
            return StubDirection(norm)
        except ValueError as exc:
            raise ValidationError(f"Invalid stub direction: {value!r}") from exc
    raise ValidationError(f"Invalid stub direction: {value!r}")


def _parse_supported_date(value: Any) -> date:
    if isinstance(value, date):
        return validate_supported_date(value)
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError(f"Invalid ISO date string: {value!r}") from exc
        return validate_supported_date(parsed)
    raise ValidationError(f"Invalid date value: {value!r}")


ExactDecimal = Annotated[Decimal, BeforeValidator(_parse_decimal)]
StrictDate = Annotated[date, BeforeValidator(_parse_supported_date)]
FrequencyField = Annotated[Frequency, BeforeValidator(_parse_frequency)]
DayCountField = Annotated[DayCountConvention, BeforeValidator(_parse_day_count)]
BdcField = Annotated[BusinessDayConvention, BeforeValidator(_parse_bdc)]
StubDirField = Annotated[StubDirection, BeforeValidator(_parse_stub_direction)]


class InstrumentType(StrEnum):
    """Supported fixed-income instrument structures."""

    FIXED_BULLET = "FIXED_BULLET"
    ZERO_COUPON = "ZERO_COUPON"
    AMORTIZING = "AMORTIZING"


class AmortizationStep(BaseModel):
    """Scheduled principal repayment event for an amortizing bond."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    payment_date: StrictDate
    principal_amount: ExactDecimal

    @model_validator(mode="after")
    def _validate_positive_principal(self) -> AmortizationStep:
        if self.principal_amount <= ZERO:
            raise ValidationError(
                f"Amortization principal_amount must be > 0, got {self.principal_amount}"
            )
        return self


class BondTermSheet(BaseModel):
    """Immutable, validated fixed-income bond term sheet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bond_id: str = Field(min_length=1)
    instrument_type: InstrumentType = InstrumentType.FIXED_BULLET
    face_value: ExactDecimal = HUNDRED
    coupon_rate: ExactDecimal = ZERO
    issue_date: StrictDate
    maturity_date: StrictDate
    frequency: FrequencyField
    day_count: DayCountField
    business_day_convention: BdcField = BusinessDayConvention.MODIFIED_FOLLOWING
    calendar_name: str = "WEEKEND_ONLY"
    first_coupon_date: StrictDate | None = None
    penultimate_coupon_date: StrictDate | None = None
    stub_direction: StubDirField = StubDirection.BACKWARD
    end_of_month: bool = False
    ex_coupon_days: int = Field(default=0, ge=0)
    redemption_pct: ExactDecimal = HUNDRED
    zero_compounding_frequency: int = Field(default=2, ge=1)
    amortization_schedule: tuple[AmortizationStep, ...] = ()

    @model_validator(mode="after")
    def _validate_term_sheet_invariants(self) -> BondTermSheet:
        if not self.bond_id.strip():
            raise ValidationError("bond_id must contain non-whitespace characters")
        if self.face_value <= ZERO:
            raise ValidationError(f"face_value must be > 0, got {self.face_value}")
        if self.coupon_rate < ZERO:
            raise ValidationError(f"coupon_rate cannot be negative, got {self.coupon_rate}")
        if self.redemption_pct <= ZERO:
            raise ValidationError(f"redemption_pct must be > 0, got {self.redemption_pct}")
        if self.maturity_date <= self.issue_date:
            raise ValidationError(
                f"maturity_date ({self.maturity_date}) must follow issue_date ({self.issue_date})"
            )
        if self.zero_compounding_frequency not in (1, 2, 4, 12):
            raise ValidationError(
                f"zero_compounding_frequency must be in (1, 2, 4, 12), got {self.zero_compounding_frequency}"
            )

        if self.instrument_type == InstrumentType.ZERO_COUPON:
            if self.frequency != Frequency.ZERO:
                raise ValidationError("ZERO_COUPON bond must specify frequency=ZERO (0)")
            if self.coupon_rate != ZERO:
                raise ValidationError("ZERO_COUPON bond must have coupon_rate == 0")
            if self.amortization_schedule:
                raise ValidationError("ZERO_COUPON bond cannot have an amortization_schedule")
        elif self.frequency == Frequency.ZERO:
            raise ValidationError(
                f"{self.instrument_type.value} bond cannot have frequency=ZERO"
            )

        if self.instrument_type == InstrumentType.AMORTIZING:
            if not self.amortization_schedule:
                raise ValidationError("AMORTIZING bond requires non-empty amortization_schedule")
            prev_dt: date | None = None
            total_principal = ZERO
            for step in self.amortization_schedule:
                if step.payment_date <= self.issue_date or step.payment_date > self.maturity_date:
                    raise ValidationError(
                        f"Amortization payment_date {step.payment_date} must lie in ({self.issue_date}, {self.maturity_date}]"
                    )
                if prev_dt is not None and step.payment_date <= prev_dt:
                    raise ValidationError("Amortization dates must be strictly increasing")
                prev_dt = step.payment_date
                total_principal = DECIMAL_CONTEXT.add(total_principal, step.principal_amount)
            if total_principal != self.face_value:
                raise ValidationError(
                    f"Amortization principal sum ({total_principal}) must equal face_value ({self.face_value})"
                )
        elif self.amortization_schedule:
            raise ValidationError(
                f"{self.instrument_type.value} bond must not specify amortization_schedule"
            )

        return self


class BondEvaluationCase(BaseModel):
    """Term sheet paired with a settlement date and market quote for CLI/batch runs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bond: BondTermSheet
    settlement_date: StrictDate
    quoted_yield: ExactDecimal | None = None
    quoted_clean_price: ExactDecimal | None = None
    quoted_dirty_price: ExactDecimal | None = None

    @model_validator(mode="after")
    def _validate_case(self) -> BondEvaluationCase:
        if self.settlement_date < self.bond.issue_date:
            raise ValidationError(
                f"settlement_date ({self.settlement_date}) cannot precede issue_date ({self.bond.issue_date})"
            )
        provided = sum(
            q is not None
            for q in (self.quoted_yield, self.quoted_clean_price, self.quoted_dirty_price)
        )
        if provided > 1:
            raise ValidationError(
                "Provide at most one of quoted_yield, quoted_clean_price, or quoted_dirty_price"
            )
        return self
