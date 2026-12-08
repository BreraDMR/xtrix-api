"""Column types shared by the models."""
from sqlalchemy import Numeric

# The money columns that used to be FLOAT (I3d): exact NUMERIC in the database, floats in Python as before.
# New money columns use Numeric with a scale and Decimal (docs: "Деньги").
LegacyMoney = Numeric(asdecimal=False)
