"""R27: an import confirms only in the currency its preview was built in."""
from app.db.models.client import Client
from tests import test_imports as imports
from tests.tenant_world import build_tenant


def test_currency_changed_after_the_preview_needs_a_new_preview(client, db, make_user, headers_for):
    tenant = build_tenant(client, make_user, headers_for, 'Currency', '+42070071')
    headers = tenant['headers']
    content = imports._csv([['Currency Guest', 'currency-guest@example.com']], headers=['Name', 'Email'])
    batch = imports._prepare(client, headers, content)
    assert batch['preview_currency'] == tenant['business']['currency']

    changed = client.put(f"/businesses/{tenant['business']['id']}", json={'currency': 'CZK'}, headers=headers)
    assert changed.status_code == 200, changed.text
    result = imports._confirm(client, headers, batch)
    assert result.status_code == 409, result.text
    assert result.json()['error']['detail']['code'] == 'import_currency_changed'
    db.expire_all()
    assert db.query(Client).filter(Client.full_name == 'Currency Guest').count() == 0

    again = client.post(f"/businesses/me/imports/{batch['id']}/preview", headers=headers,
                        json={'duplicate_policy': 'skip'})
    assert again.status_code == 200, again.text
    assert again.json()['preview_currency'] == 'CZK'
    done = imports._confirm(client, headers, again.json())
    assert done.status_code == 200, done.text
    db.expire_all()
    assert db.query(Client).filter(Client.full_name == 'Currency Guest').count() == 1
