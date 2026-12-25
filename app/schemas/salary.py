from decimal import Decimal
from typing import List, Literal, Optional
from app.schemas.limits import MAX_MONEY, Currency, LongText, PaymentMethod, PaymentStatus, PositiveMoney
from pydantic import ConfigDict, BaseModel, Field, model_validator
from app.schemas.datetimes import UtcDatetime
from app.schemas.base import InputModel
class PayrollWarnings(BaseModel):
    # counted at the price after discounts: no payment amount is recorded on these visits yet
    payment_missing: List[int] = Field(default_factory=list)
    # the recorded payment needs a look (provider history, pending checkout...); counted at the price too
    payment_review: List[int] = Field(default_factory=list)
    # materials of these visits are priced in another currency and were left out of the deduction
    materials_currency: List[int] = Field(default_factory=list)
    # a fixed sum of the rule is in another currency than these visits and was left out (F1.2a)
    rule_currency: List[int] = Field(default_factory=list)
    # product sales (ids, not visits) in another currency than this calculation, left out of the sales line (R1)
    sales_currency: List[int] = Field(default_factory=list)

    @model_validator(mode='before')
    @classmethod
    def _none_is_empty(cls, value):
        return {} if value is None else value


class RuleApplied(BaseModel):
    """F1.2b: the rule a count took - step is the planned scheme's criterion met (0 = the first), null - the default;
    metric is that criterion's value in the period."""
    rule_id: int
    rule_name: str
    step: Optional[int] = None
    metric: Optional[str] = None


class SalaryPeriodOut(BaseModel):
    id: int
    business_id: int
    employee_id: int
    period_start: UtcDatetime
    period_end: UtcDatetime
    base_salary_currency: Optional[str] = None
    base_salary_exact: Decimal
    commission_percentage: Decimal
    revenue_basis: Literal['paid', 'price'] = 'price'
    materials_mode: Literal['none', 'full', 'commission'] = 'none'
    # the master's part of tips, %; null - tips were off when the period was first counted
    tips_share: Optional[float] = None
    sales_share: Optional[float] = None
    # F1.2a: the scheme and the snapshot of its rule the period is counted by; null - the employee's percent
    scheme_id: Optional[int] = None
    rule_snapshot: Optional[dict] = None
    created_at: UtcDatetime
    created_by_id: Optional[int] = None
    model_config = ConfigDict(from_attributes=True)

class SalaryCalculationBase(BaseModel):
    employee_id: int = Field(..., description="Employee ID")
    period_start: UtcDatetime = Field(..., description="Period start")
    period_end: UtcDatetime = Field(..., description="Period end")
    notes: Optional[LongText] = Field(None, description="Calculation notes")
class SalaryCalculationCreate(SalaryCalculationBase):
    pass
class SalaryCalculationUpdate(InputModel):
    is_paid: Optional[bool] = Field(None, description="Mark as paid")
    notes: Optional[LongText] = Field(None, description="Calculation notes")
class SalaryCalculationOut(SalaryCalculationBase):
    salary_period_id: Optional[int] = None
    salary_period: Optional[SalaryPeriodOut] = None
    currency: Optional[str] = None
    business_id_snapshot: Optional[int] = None
    total_revenue_exact: Optional[Decimal] = None
    commission_amount_exact: Optional[Decimal] = None
    base_salary_exact: Optional[Decimal] = None
    total_salary_exact: Optional[Decimal] = None
    adjustments_total_exact: Optional[Decimal] = None
    total_with_adjustments_exact: Optional[Decimal] = None
    paid_amount_exact: Optional[Decimal] = None
    warnings: PayrollWarnings = Field(default_factory=lambda: PayrollWarnings(),
                                      description="Visits counted without a recorded payment or with one to review")
    rule_applied: Optional[RuleApplied] = Field(None, description="The rule the last count took; null - the employee's percent")
    status: Literal['draft', 'accrued'] = 'draft'
    accrued_at: Optional[UtcDatetime] = None
    accrued_total: Optional[float] = Field(None, description="The total with adjustments when it was accrued")
    id: int
    total_visits: int = Field(default=0, description="Total visits")
    completed_visits: int = Field(default=0, description="Completed visits")
    cancelled_visits: int = Field(default=0, description="Cancelled visits")
    total_revenue: float = Field(default=0.0, description="Total visit revenue")
    commission_percentage: Optional[float] = Field(None, description="Commission percentage")
    commission_amount: float = Field(default=0.0, description="Commission amount")
    base_salary: float = Field(default=0.0, description="Fixed part of the salary")
    total_salary: float = Field(default=0.0, description="Total salary")
    adjustments_total: float = Field(default=0.0, description="Sum of bonuses/penalties")
    total_with_adjustments: float = Field(default=0.0, description="Total salary incl. bonuses/penalties")
    paid_amount: float = Field(default=0.0, description="Amount already paid")
    payment_status: str = Field(default="unpaid", description="Payment status: unpaid, partial, paid")
    is_paid: bool = Field(default=False, description="Is the salary paid (deprecated)")
    paid_at: Optional[UtcDatetime] = Field(None, description="Date of the last payment")
    calculated_at: UtcDatetime
    calculated_by_id: Optional[int] = Field(None, description="ID of the user who calculated it")
    created_at: UtcDatetime
    updated_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class SalaryCalculationWithEmployee(SalaryCalculationOut):
    employee: Optional[dict] = Field(None, description="Employee info")
class CalculateSalaryRequest(InputModel):
    currency: Optional[str] = Field(None, pattern=r"^[A-Z]{3}$", min_length=3, max_length=3)
    period_start: UtcDatetime = Field(..., description="Period start")
    period_end: UtcDatetime = Field(..., description="Period end")
    notes: Optional[LongText] = Field(None, description="Calculation notes")
    # F3a: an accrued calculation is recounted only when asked; it becomes a draft again
    recount_accrued: bool = Field(False, description="Recount an accrued calculation; it becomes a draft again")
class SalaryAdjustmentBase(BaseModel):
    type: str = Field(..., description="bonus, penalty, overtime, allowance, deduction")
    amount: float = Field(..., ge=-MAX_MONEY, le=MAX_MONEY, description="Can be negative (penalty)")
    description: Optional[LongText] = Field(None, description="Description")
class SalaryAdjustmentCreate(InputModel, SalaryAdjustmentBase):
    amount: Decimal = Field(..., ge=-MAX_MONEY, le=MAX_MONEY, max_digits=18, decimal_places=2)
    currency: Optional[Currency] = None
class SalaryAdjustmentOut(SalaryAdjustmentBase):
    currency: Optional[str] = None
    amount_exact: Optional[Decimal] = None
    id: int
    salary_calculation_id: int
    created_by_id: int
    created_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class SalaryPaymentBase(BaseModel):
    amount: PositiveMoney = Field(..., description="Payment amount")
    payment_date: UtcDatetime = Field(..., description="Payment date")
    payment_method: PaymentMethod = Field(default="other")
    status: PaymentStatus = Field(default="completed")
    notes: Optional[LongText] = Field(None, description="Notes")
class SalaryPaymentCreate(InputModel, SalaryPaymentBase):
    amount: Decimal = Field(..., gt=0, le=MAX_MONEY, max_digits=18, decimal_places=2)
    currency: Optional[Currency] = None
class SalaryPaymentUpdate(InputModel):
    amount: Optional[Decimal] = Field(None, gt=0, le=MAX_MONEY, max_digits=18, decimal_places=2)
    currency: Optional[Currency] = None
    payment_date: Optional[UtcDatetime] = None
    payment_method: Optional[PaymentMethod] = None
    status: Optional[PaymentStatus] = None
    notes: Optional[LongText] = None
class SalaryPaymentReverse(InputModel):
    reason: str = Field(..., min_length=1, max_length=1000, description="Why the completed payment is reversed (XT-1159)")

    @model_validator(mode='after')
    def _reason_text(self):
        self.reason = self.reason.strip()
        if not self.reason:
            raise ValueError('reason is required')
        return self


class SalaryPaymentOut(SalaryPaymentBase):
    status: Literal['completed', 'pending', 'failed', 'reversed'] = 'completed'
    currency: Optional[str] = None
    amount_exact: Optional[Decimal] = None
    id: int
    salary_calculation_id: int
    created_by_id: int
    created_at: UtcDatetime
    updated_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class SalaryCalculationDetail(SalaryCalculationOut):
    adjustments: list[SalaryAdjustmentOut] = Field(default_factory=list, description="Bonuses/penalties")
    payments: list[SalaryPaymentOut] = Field(default_factory=list, description="Payments")


class SalaryLineOut(BaseModel):
    """F2: one own service of a completed visit in a payroll calculation."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    visit_id: Optional[int] = None
    visit_item_id: Optional[int] = None
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    visit_date: UtcDatetime
    currency: str
    price: float
    base: float = Field(..., description="The service's part of what the visit was paid, or its price when marked")
    kind: Literal['percent', 'fixed']
    value: float = Field(..., description="The percent, or the fixed sum per service")
    amount: float
    marks: List[str] = Field(default_factory=list, description="payment_missing, payment_review, rule_currency")


class DiscrepancyVisit(BaseModel):
    visit_id: int
    change: Literal['added', 'removed', 'changed']
    accrued: float
    now: float


class SalaryDiscrepancies(BaseModel):
    """F3a: what a recount would change against the accrual - per visit, and the total with adjustments."""
    changed: bool
    accrued_total: float
    total_now: float
    visits: List[DiscrepancyVisit] = Field(default_factory=list)
