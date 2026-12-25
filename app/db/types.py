"""Column types shared by the models."""
from decimal import Decimal

from sqlalchemy import Numeric
from sqlalchemy.types import TypeDecorator


class LegacyMoneyType(TypeDecorator):
    """An old money column that used to be FLOAT (I3d, migration 0142): exact NUMERIC in the database and
    Decimal in Python. Junk the FLOAT days left (NaN, infinity) still reads as the float it was, so the
    "unknown amount" guards that test for it (`isfinite`, `x > 0`) keep working and never raise."""
    impl = Numeric
    cache_ok = True

    def __init__(self):
        super().__init__(asdecimal=True)

    @property
    def python_type(self):
        return Decimal

    def process_bind_param(self, value, dialect):
        if isinstance(value, float) and value == value and abs(value) != float("inf"):
            return Decimal(repr(value))   # the float's shortest digits, as 0142 converted the old rows
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, Decimal) and not value.is_finite():
            return float(value)
        return value


LegacyMoney = LegacyMoneyType()

LEGACY_MONEY_COLUMNS = frozenset({
    ("visits", "price"), ("services", "price"), ("expenses", "amount"), ("products", "price_per_unit"),
    ("transactions", "amount"), ("subscription_plans", "price"), ("employees", "base_salary"),
    ("salary_adjustments", "amount"), ("salary_payments", "amount"),
    ("salary_calculations", "total_revenue"), ("salary_calculations", "commission_amount"),
    ("salary_calculations", "base_salary"), ("salary_calculations", "total_salary"),
    ("salary_calculations", "adjustments_total"), ("salary_calculations", "total_with_adjustments"),
    ("salary_calculations", "paid_amount"),
    ("loyalty_transactions", "cashback_amount"), ("loyalty_transactions", "cashback_balance_after"),
    ("client_business_relations", "loyalty_cashback"),
    ("loyalty_levels", "min_spending"), ("loyalty_promotions", "min_amount"),
})
