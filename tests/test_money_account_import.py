"""I3c: a bank statement import onto a money account, with reconciliation.

The owner uploads the bank's statement - CSV or the Czech ABO/GPC file. Each line is matched with what the
account already knows (a visit paid by transfer, an expense, a manual entry: same amount within three days);
lines nothing explains are offered as new movements and, when the owner applies the import, stored as the
account's own entries. A line imported once is never imported again, so the same file can be uploaded twice.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from tests.test_money_accounts import _account, _balance, _expense, _ok, _visit


def _upload(client, salon, account_id, name, content, apply=False):
    return client.post(f"/businesses/me/accounts/{account_id}/import", params={"apply": str(apply).lower()},
                       files={"file": (name, content, "application/octet-stream")}, headers=salon["h"])


def _day(days_ago):
    return (datetime.utcnow() - timedelta(days=days_ago)).date()


def _gpc_date(day: date) -> str:
    return day.strftime("%d%m%y")


def _gpc_line(tx_id, amount_halers, code, day, note, vs="", currency="0203"):
    """One ABO/GPC '075' record: fixed width, amount in hundredths, code 1 out / 2 in."""
    line = ("075" + "0000001234567890" + "0000009876543210" + str(tx_id).rjust(13, "0")
            + str(amount_halers).rjust(12, "0") + str(code) + vs.rjust(10, "0") + "0" * 10 + "0" * 10
            + _gpc_date(day) + note.ljust(20)[:20] + "0" + currency + _gpc_date(day))
    assert len(line) == 128
    return line


def _gpc_header(day):
    return ("074" + "0000001234567890" + "SALON ACCOUNT".ljust(20) + _gpc_date(day) + "0" * 14 + "+"
            + "0" * 14 + "+" + "0" * 14 + "0" + "0" * 14 + "0" + "001" + _gpc_date(day)).ljust(128)


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Bank Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    customer = _ok(client.post("/clients/", json={"full_name": "Paying Client", "contact_phone": "+420777321655"},
                               headers=h))
    return {"owner": owner, "h": h, "business": business, "client": customer}


@pytest.fixture
def bank(client, salon):
    return _ok(_account(client, salon, "Bank", "bank", ["transfer"], opening="1000"))


def test_a_csv_statement_matches_what_the_account_knows_and_offers_the_rest(client, salon, bank):
    _visit(client, salon, 3, price=800, status="completed", payment_method="transfer")
    _expense(client, salon, 250, "transfer", days_ago=5)
    csv = ("Datum;Částka;Zpráva;ID transakce\n"
           f"{_day(2).strftime('%d.%m.%Y')};800,00;Haircut paid;A-1\n"            # the visit, a day later
           f"{_day(5).strftime('%d.%m.%Y')};-250,00;Towels;A-2\n"                  # the expense
           f"{_day(4).strftime('%d.%m.%Y')};-35,90;Bank fee;A-3\n"                 # nothing explains it
           f"{_day(1).strftime('%d.%m.%Y')};1 200,50;Rent refund;A-4\n").encode("utf-8")
    preview = _upload(client, salon, bank["id"], "vypis.csv", csv)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["format"] == "csv"
    assert [row["status"] for row in body["lines"]] == ["matched", "matched", "new", "new"]
    assert body["lines"][0]["match_kind"] == "visit" and body["lines"][1]["match_kind"] == "expense"
    assert [Decimal(row["amount"]) for row in body["lines"]] == [Decimal("800"), Decimal("-250"),
                                                                Decimal("-35.90"), Decimal("1200.50")]
    assert body["created"] == 0
    # a preview changes nothing
    assert _balance(client, salon, bank["id"]) == Decimal("1550")

    applied = _ok(_upload(client, salon, bank["id"], "vypis.csv", csv, apply=True))
    assert applied["created"] == 2
    assert _balance(client, salon, bank["id"]) == Decimal("1550") - Decimal("35.90") + Decimal("1200.50")
    statement = _ok(client.get(f"/businesses/me/accounts/{bank['id']}/statement", headers=salon["h"]))
    imported = [row for row in statement["lines"] if row["kind"] == "import"]
    assert [row["note"] for row in imported] == ["Bank fee", "Rent refund"]

    # the same file again: nothing new, nothing doubled
    again = _ok(_upload(client, salon, bank["id"], "vypis.csv", csv, apply=True))
    assert [row["status"] for row in again["lines"]] == ["matched", "matched", "duplicate", "duplicate"]
    assert again["created"] == 0
    assert _balance(client, salon, bank["id"]) == Decimal("2714.60")


def test_one_movement_explains_one_line_only(client, salon, bank):
    _visit(client, salon, 2, price=500, status="completed", payment_method="transfer")
    csv = ("date,amount,note\n"
           f"{_day(2).isoformat()},500,First\n"
           f"{_day(2).isoformat()},500,Second\n").encode("utf-8")
    body = _ok(_upload(client, salon, bank["id"], "statement.csv", csv))
    assert [row["status"] for row in body["lines"]] == ["matched", "new"]


def test_a_gpc_statement(client, salon, bank):
    _visit(client, salon, 3, price=650, status="completed", payment_method="transfer")
    gpc = "\r\n".join([
        _gpc_header(_day(1)),
        _gpc_line(111, 65000, 2, _day(3), "PLATBA ZA STRIHANI", vs="2026001"),
        _gpc_line(112, 4990, 1, _day(2), "POPLATEK ZA VEDENI"),
        _gpc_line(113, 1000, 2, _day(2), "EURO PLATBA", currency="0978"),
        _gpc_line(114, 10000, 4, _day(1), "STORNO VYDAJE"),
    ]).encode("cp1250")
    body = _ok(_upload(client, salon, bank["id"], "vypis.gpc", gpc, apply=True))
    assert body["format"] == "gpc"
    assert [row["status"] for row in body["lines"]] == ["matched", "new", "other_currency", "new"]
    assert [Decimal(row["amount"]) for row in body["lines"]] == [Decimal("650"), Decimal("-49.90"),
                                                                Decimal("10"), Decimal("100")]
    assert body["lines"][0]["external_ref"] == "111" and body["lines"][0]["note"].startswith("PLATBA ZA")
    assert body["created"] == 2
    assert _balance(client, salon, bank["id"]) == Decimal("1000") + Decimal("650") - Decimal("49.90") + Decimal("100")


def test_unreadable_files_and_foreign_accounts(client, make_user, headers_for, salon, bank):
    assert _upload(client, salon, bank["id"], "x.csv", b"hello;world\n1;2\n").status_code == 422
    assert _upload(client, salon, bank["id"], "x.bin", b"\x00\x01\x02").status_code == 422
    assert _upload(client, salon, bank["id"], "big.csv", b"date,amount\n" + b"x" * (1024 * 1024 + 1)).status_code == 413
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "currency": "CZK"}, headers=oh))
    foreign = client.post(f"/businesses/me/accounts/{bank['id']}/import", params={"apply": "true"},
                          files={"file": ("s.csv", b"date,amount\n2026-12-01,5\n", "text/csv")}, headers=oh)
    assert foreign.status_code == 404
