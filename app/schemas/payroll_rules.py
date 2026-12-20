"""Payroll rules and schemes (F1.2a), as in Altegio: a rule pays for services personally rendered - a percent
of the visit's base or a fixed sum per service - with own values for categories and single services
(a service value wins over its category, a category over the default), and a base salary for the period."""
from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime
from app.schemas.limits import Currency, MAX_MONEY

Kind = Literal['percent', 'fixed']

# The rule parts below go both in and out; one JSON schema for both keeps the generated type names
# free of -Input/-Output twins.


class Pay(BaseModel):
    model_config = ConfigDict(extra='forbid', json_schema_mode_override='validation')
    kind: Kind
    value: Decimal = Field(..., ge=0, le=MAX_MONEY, decimal_places=2)

    @model_validator(mode='after')
    def _percent_range(self):
        if self.kind == 'percent' and self.value > 100:
            raise ValueError('A percent is at most 100')
        return self


class Override(Pay):
    category: Optional[str] = Field(None, min_length=1, max_length=120)
    service_id: Optional[int] = Field(None, gt=0)

    @model_validator(mode='after')
    def _one_target(self):
        if (self.category is None) == (self.service_id is None):
            raise ValueError('An own value is for one category or one service')
        return self


class Attendance(BaseModel):
    """F1.2c: pay for coming to work by the work schedule - per scheduled hour or per scheduled day (shift)."""
    model_config = ConfigDict(extra='forbid', json_schema_mode_override='validation')
    kind: Literal['hour', 'shift']
    value: Decimal = Field(..., ge=0, le=MAX_MONEY, decimal_places=2)


class RuleDefinition(BaseModel):
    model_config = ConfigDict(extra='forbid', json_schema_mode_override='validation')
    services: Pay
    overrides: List[Override] = Field(default_factory=list, max_length=500)
    base_salary: Decimal = Field(Decimal(0), ge=0, le=MAX_MONEY, decimal_places=2)
    attendance: Optional[Attendance] = None
    # F1.2c: the period's pay (base, services, attendance - not tips) is topped up to this
    minimum: Decimal = Field(Decimal(0), ge=0, le=MAX_MONEY, decimal_places=2)

    @model_validator(mode='after')
    def _unique_targets(self):
        seen = set()
        for item in self.overrides:
            key = ('service', item.service_id) if item.service_id else ('category', item.category.casefold())
            if key in seen:
                raise ValueError('One own value per category or service')
            seen.add(key)
        return self

    def needs_currency(self) -> bool:
        return (self.base_salary > 0 or self.minimum > 0 or self.attendance is not None
                or any(pay.kind == 'fixed' for pay in [self.services, *self.overrides]))


class RuleIn(InputModel):
    name: str = Field(..., min_length=1, max_length=120)
    currency: Optional[Currency] = None
    definition: RuleDefinition

    @model_validator(mode='after')
    def _currency_for_sums(self):
        if self.definition.needs_currency() and self.currency is None:
            raise ValueError('Fixed sums and a base salary need a currency')
        return self


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    currency: Optional[str] = None
    definition: RuleDefinition
    created_at: UtcDatetime
    updated_at: UtcDatetime


class Criterion(BaseModel):
    """Met when the period's metric is above the threshold. Revenue is the base the pay is counted from
    (the employee's) or the quoted price after discounts of the completed visits (the salon's), in one currency."""
    model_config = ConfigDict(extra='forbid', json_schema_mode_override='validation')
    metric: Literal['revenue', 'services']
    scope: Literal['employee', 'salon']
    above: Decimal = Field(..., ge=0, le=MAX_MONEY, decimal_places=2)
    currency: Optional[Currency] = None

    @model_validator(mode='after')
    def _currency_for_revenue(self):
        if self.metric == 'revenue' and self.currency is None:
            raise ValueError('A revenue criterion needs a currency')
        if self.metric == 'services' and self.currency is not None:
            raise ValueError('A number of services has no currency')
        return self


class Step(BaseModel):
    model_config = ConfigDict(extra='forbid', json_schema_mode_override='validation')
    rule_id: int = Field(..., gt=0)
    criterion: Criterion


class SchemeIn(InputModel):
    name: str = Field(..., min_length=1, max_length=120)
    kind: Literal['normal', 'planned'] = 'normal'
    # normal: the rule; planned: the rule when no criterion is met
    rule_id: int = Field(..., gt=0)
    # planned: from the hardest to the easiest, the first met decides
    steps: List[Step] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def _steps_by_kind(self):
        if self.kind == 'normal' and self.steps:
            raise ValueError('A normal scheme has no criteria')
        if self.kind == 'planned' and not self.steps:
            raise ValueError('A planned scheme needs at least one criterion')
        return self


class SchemeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    kind: str
    rule_id: int
    steps: List[Step] = Field(default_factory=list)
    created_at: UtcDatetime


class AssignmentIn(InputModel):
    scheme_id: int = Field(..., gt=0)
    valid_from: UtcDatetime


class AssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    employee_id: int
    scheme_id: int
    valid_from: UtcDatetime
    created_at: UtcDatetime





class AdjustmentTemplateIn(InputModel):
    """F3b: a bonus or deduction template. The sum is positive; penalty and deduction take it off when used."""
    name: str = Field(..., min_length=1, max_length=120)
    type: Literal['bonus', 'penalty', 'overtime', 'allowance', 'deduction']
    amount: Decimal = Field(..., ge=0, le=MAX_MONEY, decimal_places=2)
    currency: Optional[Currency] = None


class AdjustmentTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    type: str
    amount: float
    currency: Optional[str] = None
    created_at: UtcDatetime
