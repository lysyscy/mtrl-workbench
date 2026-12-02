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
        assert ack.status_code == 200 and ack.json()['browser_transport_allowed'] is False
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
    with pytest.raises(ValueError):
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
                                      expected_generation=1, broker=SimpleNamespace())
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
                                      expected_generation=1, broker=SimpleNamespace())
        with pytest.raises(MustReportError, match='指定站点'):
            other.handle_request(httpx.Request('POST', 'https://other.example' + I8_PATH_PAYMENT_NOTICE, data=allowed))


@pytest.mark.parametrize('branch', ['pending_jc', 'unknown_project'])
def test_real_fetch_job_reports_blocked_followup_and_keeps_other_requests_unscoped(
    rollback_db, monkeypatch, guarded_transport, branch,
):
    from contextlib import nullcontext
    from threading import Event, get_ident

    from sqlalchemy import func, select

    from app.core import history
    from app.core.db import session_scope
    from app.mod03_notice import fetch_jobs
    from tests.test_acc_jc_pay_link import _project
    from tests.test_jc_auto_link import contract
    from tests.test_notice_fetch_jobs import app_for_jobs

    release, finished = Event(), Event()
    request_threads, worker_threads = [], []
    owner, device = PAYLOAD['expected_account'], PAYLOAD['device_id']
    project_name = '预览验证项目'
    if branch == 'pending_jc':
        with session_scope() as db:
            project = _project(db, '预览验证仓')
            project.name_full = project_name
            contract(db, project, 'CGHT1')
    sent = []

    def enqueue(owner, device, *, method, url, **kwargs):
        sent.append((method, url))
        worker_threads.append(get_ident())
        assert release.wait(5)
        row = {'PhId': 'fixture-id', 'BillNo': 'fixture-notice', 'PhidPc_EXName': project_name,
               'BillDt': '2026-11-04', 'BillName': '甲材料款', 'AppStatus': 1,
               'user_skdw_EXName': '资产处集中采购', 'ApproveAmt': '100.01'}
        body = json.dumps({'Record': [row]}).encode()
        return SimpleNamespace(status=200, reply_headers={}, reply_body=body,
                               reply_declared_length=len(body), relay_failure=None)

    transport = BrowserRelayTransport(owner=owner, device=device, origin=SCOPE.origin, expected_generation=1,
                                      broker=SimpleNamespace(enqueue=enqueue, wait=lambda pending: None))
    browser = I8BrowserSessionClient(ReusedBrowserSession(base_url=SCOPE.origin, transport=transport))

    def open_client(**kwargs):
        assert kwargs['owner'] == owner
        request_threads.append(get_ident())
        return browser

    close = browser.close

    def close_and_signal():
        close()
        finished.set()

    monkeypatch.setattr(browser, 'close', close_and_signal)
    monkeypatch.setattr(fetch_jobs, 'unified_i8_session', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(fetch_jobs, 'open_i8_client', open_client)
    app = app_for_jobs()

    @app.middleware('http')
    async def track_history(request, call_next):
        token, _ = history.begin_request(owner, request.method, request.url.path)
        try:
            return await call_next(request)
        finally:
            history.end_request(token)

    def latest_history_id():
        entry = history.OperationHistory
        with session_scope() as db:
            return db.scalar(select(func.max(entry.id)).where(entry.actor == history.actor_key(owner)))

    @app.get('/api/m01/projects')
    def unrelated_read():
        with pytest.raises(MustReportError):
            browser._ensure_session()
        return {'scoped': browser_transport_allowed()}

    restrict_copy_preview(app, full_app=True, browser_notice_check=SCOPE, preview_account=owner)
    with TestClient(app, headers={'x-test-owner': owner}) as client:
        path = '/api/m03/notices/fetch-jobs'
        assert client.post(path, json=PAYLOAD, headers={'x-test-owner': 'another-account'}).status_code == 409
        assert client.post(path, json={**PAYLOAD, 'year_month': '2026-10'}).status_code == 403
        assert client.post(path, json={**PAYLOAD, 'session_mode': 'http'}).status_code == 403
        assert not request_threads
        accepted = client.post(path, json=PAYLOAD)
        try:
            assert accepted.status_code == 202, accepted.text
            assert client.get('/api/m01/projects').json() == {'scoped': False}
            admission_history_id = latest_history_id()
            assert admission_history_id is not None
        finally:
            release.set()
            assert finished.wait(5)
        job_path = f"{path}/{accepted.json()['id']}"
        result = client.get(job_path).json()
        assert sent == [('POST', SCOPE.origin + I8_PATH_PAYMENT_NOTICE)]
        if branch == 'pending_jc':
            assert result['status'] == 'completed', result
            assert result['result']['saved'] == 1
            assert result['result']['payable_source_failed']
            assert result['result']['manual_review_items'][0]['rule_code'] == 'payable_source_failed'
            message = result['result']['payable_source_error']
            assert '采购合同应付列表' in message
        else:
            assert result['status'] == 'failed', result
            assert result['result']['notices_saved'] is False
            message = result['result']['fetch_error']
            assert '常用项目名单' in message
        assert '--browser-notice-check' in message and SCOPE.year_month in message
        assert latest_history_id() == admission_history_id
        assert len(request_threads) == len(worker_threads) == 1
        assert request_threads[0] != worker_threads[0]
        assert client.post(f'{job_path}/ack').json()['acknowledged_at']
        assert client.get('/api/m01/projects').json() == {'scoped': False}
