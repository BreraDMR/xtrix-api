"""I3: the old money columns (FLOAT until migration 0142) read as exact Decimal in Python, like new ones.

Junk the FLOAT days left (NaN, infinity) still reads as the float it was: the "unknown amount" guards
that test for it keep working.
"""
import math
from decimal import Decimal

from sqlalchemy import cast, literal, select

from app.db import models  # noqa: F401  (every table registered)
from app.db.base import Base
from app.db.types import LEGACY_MONEY_COLUMNS, LegacyMoney


def _read(db, text):
    return db.execute(select(cast(literal(text), LegacyMoney))).scalar_one()


def test_every_old_money_column_reads_decimal():
    found = set()
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if (table.name, column.name) in LEGACY_MONEY_COLUMNS:
                found.add((table.name, column.name))
                assert column.type.python_type is Decimal, (table.name, column.name)
    assert found == LEGACY_MONEY_COLUMNS


def test_values_come_back_exact(db):
    assert _read(db, "0.1") == Decimal("0.1") and isinstance(_read(db, "0.1"), Decimal)
    assert _read(db, "1234567.89") == Decimal("1234567.89")


def test_old_junk_reads_as_the_float_it_was(db):
    assert math.isnan(_read(db, "NaN"))
    assert _read(db, "Infinity") == math.inf
