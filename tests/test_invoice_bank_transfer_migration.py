"""0108 marks earlier invoices paid; rolling back refuses once transfer invoices exist."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.test_invoice_bank_transfer import ask, bank  # noqa: F401 - shared fixtures
from tests.test_invoices import salon, seller  # noqa: F401
from tests.test_stripe_billing import billing  # noqa: F401


def test_downgrade_and_upgrade_without_transfer_invoices(db):
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0107_business_invoice_details")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM invoices WHERE paid_at IS NULL")).scalar_one() == 0


def test_downgrade_refuses_with_a_transfer_invoice(client, db, billing, salon, bank):  # noqa: F811
    assert ask(client, billing).status_code == 200
    db.rollback()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0107_business_invoice_details")
    finally:
        db.rollback()
        command.upgrade(config, "head")
