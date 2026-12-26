"""现行费用读写路由与表格数据的接线。"""
from contextlib import nullcontext
from decimal import Decimal
from urllib.parse import urlencode

from fastapi import FastAPI
from starlette.requests import Request

from app.mod09_fee import api
from app.mod09_fee.models import FeeManualItem
from app.mod09_fee.router import router
from tests.m09_helpers import WH_A, YM_NOW, session


def test_fee_year_reads_current_rows_and_keeps_amounts_as_text(monkeypatch):
    monkeypatch.setattr(api, 'session_scope', lambda: nullcontext(session()))
    data = api.api_fee_year(Request({'type': 'http', 'query_string': urlencode({'year': '2026', 'pj': WH_A}).encode()}))
    assert data['project'] == WH_A
    assert data['months'][7] == '1300.00'
    assert all('ops' not in row for row in data['rows'])


def test_fee_year_keeps_zero_amount_manual_records(monkeypatch):
    s = session()
    zero_row = s.get(FeeManualItem, 201)
    assert zero_row is not None
    zero_row.amount = Decimal('0.00')
    monkeypatch.setattr(api, 'session_scope', lambda: nullcontext(s))
    data = api.api_fee_year(Request({'type': 'http', 'query_string': urlencode({'year': '2026', 'pj': WH_A}).encode()}))
    zero_records = [row for row in data['records'] if row['id'] == 201]
    assert len(zero_records) == 1
    assert zero_records[0]['ym'] == YM_NOW
    assert zero_records[0]['item'] == '油卡使用'
    assert zero_records[0]['amount'] == '0.00'


def test_fee_item_write_routes_are_mounted():
    app = FastAPI()
    app.include_router(router)
    paths = {(path, method.upper()) for path, operations in app.openapi()["paths"].items()
             for method in operations}
    assert ('/api/m09/fee/year', 'GET') in paths
    assert ('/api/m09/fee/item/create', 'POST') in paths
    assert ('/api/m09/fee/item/{action}', 'POST') in paths
