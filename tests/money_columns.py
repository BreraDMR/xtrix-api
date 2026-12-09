"""Row snapshots that cross migration 0142 read the old money columns as FLOAT - what they were before it.

Reflected NUMERIC comes back as Decimal('14') and FLOAT as 14.0: the same stored value, two spellings.
"""
from sqlalchemy import Float, cast

from app.db.types import LEGACY_MONEY_COLUMNS


def as_float_money(column):
    if (column.table.name, column.name) in LEGACY_MONEY_COLUMNS:
        return cast(column, Float).label(column.name)
    return column


def float_money_row(table, row):
    """The same for rows read with raw SQL: the old money columns as floats."""
    return {name: float(value) if (table, name) in LEGACY_MONEY_COLUMNS and value is not None else value
            for name, value in dict(row).items()}
