"""A live-check scope never enables HTTP login, printing or unrelated fetches."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.core import config
from app.core.config import I8_PATH_PAYMENT_NOTICE
from app.core.errors import MustReportError
from app.mod02_i8.browser_relay import BrowserRelayTransport
from app.mod02_i8.browser_session import I8BrowserSessionClient, ReusedBrowserSession
from app.mod02_i8.client import I8Client
from app.mod02_i8.contract_source import LIST_PATH as CONTRACT_LIST_PATH
from app.mod02_i8.notice_source import DETAIL_PATH, FLOW_PATH, INFO_PATH, build_list_form
from tools.dev.frontend_preview_browser_check import (BrowserNoticeCheck, approved_notice_context,
    browser_transport_allowed, enforce_browser_transport, load_check)
from tools.dev.frontend_preview_copy import restrict_copy_preview


SCOPE = BrowserNoticeCheck.parse({'year_month': '2026-11', 'origin': 'http://i8.example.test:30785', 'i8_user': 'fixture-user'})
PAYLOAD = {'year_month': '2026-11', 'session_mode': 'browser', 'device_id': 'fixture-device', 'expected_account': 'preview-admin'}


def client_for(scope=None):
    app = FastAPI()

    @app.post('/api/m03/notices/fetch-jobs')
    def notice(body: dict):
        return {'body': body, 'browser_transport_allowed': browser_transport_allowed()}

    @app.api_route('/{path:path}', methods=['GET', 'POST'])
    async def echo(request: Request, path: str):
        return {'body': await request.json() if request.method == 'POST' else None,
                'browser_transport_allowed': browser_transport_allowed()}

    restrict_copy_preview(app, full_app=True, browser_notice_check=scope, preview_account='preview-admin')
    return TestClient(app)


def test_default_preview_keeps_all_external_actions_blocked():
    with client_for() as client:
        assert client.get('/api/m02/browser/state?device_id=fixture').status_code == 200
        assert client.get('/api/m03/print-batches/active').status_code == 200
        for path in ('/api/m03/notices/fetch-jobs', '/api/m03/print-batches/prepare', '/api/m11/fetch', '/api/m02/browser/connect',
                     '/api/m02/browser/complete', '/api/m02/sync/warehouses'):
            assert client.post(path, json=PAYLOAD).status_code == 403
        assert client.get('/api/m02/browser/pending?device_id=fixture').status_code == 403
        assert client.post('/api/m05/history/save', json={}).status_code == 200


def test_receipt_distinguishes_declared_user_from_browser_identity():
    receipt = SCOPE.receipt()
    assert receipt['session_identity_verified_by'] == 'origin_only'
    assert receipt['declared_i8_user_sha256'] == receipt['i8_user_sha256'] == sha256(SCOPE.i8_user.encode()).hexdigest()
    assert SCOPE.i8_user not in receipt.values()


def test_scoped_notice_keeps_the_original_body_for_the_business_route():
    with client_for(SCOPE) as client:
        response = client.post('/api/m03/notices/fetch-jobs', json=PAYLOAD)
        assert response.status_code == 200
        assert response.json()['body'] == PAYLOAD
        assert response.json()['browser_transport_allowed'] is True
        assert client.get('/api/m01/projects').json()['browser_transport_allowed'] is False
        for change in ({'year_month': '2026-10'}, {'session_mode': 'http'}, {'expected_account': 'someone-else'},
                       {'device_id': ''}, {'allow_kick': True}):
            assert client.post('/api/m03/notices/fetch-jobs', json={**PAYLOAD, **change}).status_code == 403
        assert client.post('/api/m03/notices/fetch-jobs', content='invalid-json').status_code == 403
        for path in ('/api/m03/print-batches/prepare', '/api/m11/fetch', '/api/m07/fetch', '/api/m08/fetch',
                     '/api/m06/workbench/i8-fetch', '/api/m03/notices/warehouse-check', '/api/m02/sync/warehouses',
                     '/api/m13/invoice-batches/1/run', '/api/m05/history/save'):
            assert client.post(path, json=PAYLOAD).status_code == 403
        ack = client.post('/api/m03/notices/fetch-jobs/1/ack', json={})
        assert ack.status_code == 200
        assert ack.json()['browser_transport_allowed'] is False
        assert client.post('/m15/login', json={}).status_code == 200


def test_connect_is_pinned_to_the_approved_site():
    connect = {'device_id': 'fixture-device', 'i8_origin': SCOPE.origin}
    with client_for(SCOPE) as client:
        assert client.post('/api/m02/browser/connect', json=connect).status_code == 200
        for change in ({'i8_origin': 'http://other.example.test'}, {'device_id': ''}):
            assert client.post('/api/m02/browser/connect', json={**connect, **change}).status_code == 403
        assert client.get('/api/m02/browser/pending?device_id=fixture-device').status_code == 200
        assert client.get('/api/m02/browser/pending').status_code == 403


def test_scope_cannot_be_applied_to_an_existing_or_non_disposable_database(tmp_path):
    for copy_source, disposable, existing in ((False, True, False), (True, False, False), (True, True, True)):
        args = SimpleNamespace(browser_notice_check=tmp_path / 'scope.json', copy_source=copy_source,
                               disposable=disposable, existing=existing)
        with pytest.raises(RuntimeError, match='新建的真实可丢弃副本'):
            load_check(args, tmp_path)
    with pytest.raises(ValueError, match='浏览器验证范围'):
        BrowserNoticeCheck.parse({'year_month': '2026-11', 'origin': SCOPE.origin, 'i8_user': SCOPE.i8_user, 'cookie': 'forbidden'})


@pytest.fixture
def guarded_transport(monkeypatch):
    for cls, name in ((I8Client, '_ensure_session'), (I8Client, '_login'),
                      (I8BrowserSessionClient, '_ensure_session'), (BrowserRelayTransport, 'handle_request')):
        monkeypatch.setattr(cls, name, getattr(cls, name))
    monkeypatch.setattr(config, 'effective_of', lambda key, fallback: SCOPE.origin if key == 'i8_base_url' else fallback)
    enforce_browser_transport()


def test_transport_guard_blocks_http_and_cookie_only_clients(guarded_transport):
    with pytest.raises(MustReportError):
        I8Client()._ensure_session()
    with pytest.raises(MustReportError):
        I8Client()._login()
    with pytest.raises(MustReportError):
        I8BrowserSessionClient(ReusedBrowserSession(base_url=SCOPE.origin, cookie_header='fixture-cookie'))._ensure_session()
    transport = BrowserRelayTransport(owner='preview-admin', device='fixture-device', origin=SCOPE.origin)
    client = I8BrowserSessionClient(ReusedBrowserSession(base_url=SCOPE.origin, transport=transport))
    with pytest.raises(MustReportError):
        client._ensure_session()
    with approved_notice_context(SCOPE):
        with pytest.raises(MustReportError, match='指定站点'):
            I8BrowserSessionClient(ReusedBrowserSession(base_url=SCOPE.origin, cookie_header='fixture'))._ensure_session()
        assert isinstance(client._ensure_session(), httpx.Client)
        client.close()
    assert browser_transport_allowed() is False


def test_outbound_guard_rejects_other_months_and_operations_before_relay(guarded_transport):
    transport = BrowserRelayTransport(owner='preview-admin', device='fixture-device', origin=SCOPE.origin,
                                      expected_generation=1, broker=SimpleNamespace())  # ty: ignore[invalid-argument-type]
    url = SCOPE.origin + I8_PATH_PAYMENT_NOTICE
    allowed = build_list_form(SCOPE.year_month)
    wider_dates = json.dumps({'BillDt*date*ge*1': '2026-11-01', 'BillDt*date*le*1': '2026-12-01'})
    with pytest.raises(MustReportError, match='月份授权'):
        transport.handle_request(httpx.Request('POST', url, data=allowed))
    with approved_notice_context(SCOPE):
        for request in (
            httpx.Request('POST', url, data=build_list_form('2026-10')),
            httpx.Request('POST', url, data={**allowed, 'queryfilter': json.dumps({'queryFilter': wider_dates})}),
            httpx.Request('POST', url, data={**allowed, 'queryfilter': '{}'}),
            httpx.Request('POST', url, params={'year_month': '2026-10'}, data=allowed),
            httpx.Request('GET', url),
            httpx.Request('POST', url.replace('i8.example', 'other.example'), data=allowed),
            httpx.Request('POST', SCOPE.origin + INFO_PATH, data={'id': '123'}),
            httpx.Request('POST', SCOPE.origin + DETAIL_PATH, data={'id': '123'}),
            httpx.Request('GET', SCOPE.origin + FLOW_PATH, params={'bizId': 'paymentbill', 'bizPk': '123'}),
            httpx.Request('POST', SCOPE.origin + config.I8_PATH_WAREHOUSE_LIST),
            httpx.Request('POST', SCOPE.origin + CONTRACT_LIST_PATH),
            httpx.Request('POST', SCOPE.origin + config.I8_PATH_REPORT_EXPORT),
        ):
            with pytest.raises(MustReportError, match=r'--browser-notice-check.*2026-11'):
                transport.handle_request(request)
        other = BrowserRelayTransport(owner='preview-admin', device='fixture-device', origin='https://other.example',
                                      expected_generation=1, broker=SimpleNamespace())  # ty: ignore[invalid-argument-type]
        with pytest.raises(MustReportError, match='指定站点'):
            other.handle_request(httpx.Request('POST', 'https://other.example' + I8_PATH_PAYMENT_NOTICE, data=allowed))
