"""W41: a visit names its master, and the visits export carries names, not only ids.

A salon leaving or moving its history reads the export in a spreadsheet: "Specialist ID 17" says nothing there.
The payment method follows the same money right as the price.
"""
import csv
import io

import pytest

from tests.test_visit_financial_privacy import ok, salon  # noqa: F401 - the shared fixture


def test_a_visit_names_its_master_in_the_list_and_the_detail(client, salon):  # noqa: F811
    created = ok(client.post('/visits/', json=salon['body'], headers=salon['oh']))
    assert created['specialist_name'] == 'Privacy Staff'
    assert ok(client.get(f"/visits/{created['id']}", headers=salon['oh']))['specialist_name'] == 'Privacy Staff'
    listed = ok(client.get('/visits/', params={'client_id': salon['customer']['id']}, headers=salon['eh']))
    assert listed['items'][0]['specialist_name'] == 'Privacy Staff'


def _csv_rows(response):
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.text.lstrip('﻿'))))


def test_the_csv_export_names_the_client_master_and_service(client, salon):  # noqa: F811
    ok(client.post('/visits/', json=salon['body'], headers=salon['oh']))
    [row] = _csv_rows(client.get('/visits/export/csv', headers=salon['oh']))
    assert row['Client Name'] == 'Privacy Client'
    assert row['Specialist Name'] == 'Privacy Staff'
    assert row['Service Name'] == 'Privacy Service 0'
    assert row['Payment Method'] == 'cash'
    assert row['Client ID'] == str(salon['customer']['id'])


@pytest.mark.parametrize('allowed', [False, True])
def test_the_payment_method_follows_the_money_right(client, salon, allowed):  # noqa: F811
    ok(client.post('/visits/', json=salon['body'], headers=salon['oh']))
    ok(client.put(f"/employees/{salon['employee']['id']}", json={
        'permissions': {'can_view_financials': allowed},
    }, headers=salon['oh']))
    [row] = _csv_rows(client.get('/visits/export/csv', headers=salon['eh']))
    assert row['Payment Method'] == ('cash' if allowed else '')
    assert row['Specialist Name'] == 'Privacy Staff'


def test_the_excel_export_has_the_same_named_columns(client, salon):  # noqa: F811
    from openpyxl import load_workbook
    ok(client.post('/visits/', json=salon['body'], headers=salon['oh']))
    response = client.get('/visits/export/excel', headers=salon['oh'])
    assert response.status_code == 200, response.text
    header, row = list(load_workbook(io.BytesIO(response.content), read_only=True).active.values)
    values = dict(zip(header, row))
    assert values['Client Name'] == 'Privacy Client'
    assert values['Specialist Name'] == 'Privacy Staff'
