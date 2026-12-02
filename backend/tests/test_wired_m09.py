"""现行费用读写路由与表格数据的接线。"""
from contextlib import nullcontext
from urllib.parse import urlencode

from fastapi import FastAPI
from starlette.requests import Request

from app.mod09_fee import api
from app.mod09_fee.router import router
from tests.m09_helpers import WH_A, session


def test_fee_year_reads_current_rows_and_keeps_amounts_as_text(monkeypatch):
    monkeypatch.setattr(api, 'session_scope', lambda: nullcontext(session()))
    data = api.api_fee_year(Request({'type': 'http', 'query_string': urlencode({'year': '2026', 'pj': WH_A}).encode()}))
    assert data['project'] == WH_A
    assert data['months'][7] == '1300.00'
    assert all('ops' not in row for row in data['rows'])


def test_fee_item_write_routes_are_mounted():
    app = FastAPI()
    app.include_router(router)
    paths = {(path, method.upper()) for path, operations in app.openapi()["paths"].items()
             for method in operations}
    assert ('/api/m09/fee/year', 'GET') in paths
    assert ('/api/m09/fee/item/create', 'POST') in paths
    assert ('/api/m09/fee/item/{action}', 'POST') in paths
