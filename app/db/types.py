"""Column types shared by the models."""
from sqlalchemy import Numeric

# The money columns that used to be FLOAT (I3d, migration 0142): exact NUMERIC in the database, floats in
# Python as before. New money columns use Numeric with a scale and Decimal (docs: "Деньги").
LegacyMoney = Numeric(asdecimal=False)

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
