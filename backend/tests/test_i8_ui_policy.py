"""i8 login failure stops business work, and explicit generic client opt-in can kick."""
from types import SimpleNamespace
import json

import httpx
import pytest

pytestmark = pytest.mark.db

from app.core.db import session_scope
from app.core.errors import AppError
from app.mod02_i8 import client as clients, session_policy
from app.mod02_i8.login import LoginResult
from app.mod11_jc import api, repository
from tests.test_acc_jc_pay_link import _project
from tests.test_jc_auto_link import contract, notice


@pytest.fixture
def login(monkeypatch):
    calls = []
    monkeypatch.setattr(clients.I8Client, '_creds', lambda self: ('isolated', ''))
    monkeypatch.setattr(clients.cookie_store, 'save', lambda *a, **kw: None)

    def authenticate(**kw):
        calls.append(kw['allow_kick'])
        return LoginResult(ok=kw['allow_kick'], conflict=True, cookie='isolated-cookie')

    monkeypatch.setattr(clients, 'http_login', authenticate)
    return calls


def test_failed_ui_login_stops_preview_without_retry_or_business_write(monkeypatch, login, rollback_db):
    from app.core import app_settings
    from app.mod02_i8 import payable_source

    monkeypatch.setattr(api, "current_name", lambda: "isolated")
    monkeypatch.setattr(session_policy, "current_i8_credentials", lambda: ("isolated", ""))
    monkeypatch.setattr(app_settings, "effective", lambda key, default: "https://i8.example.test")
    calls = []
    def rejected(**kw):
        calls.append(kw['allow_kick'])
        return LoginResult(ok=False, detail='isolated authentication failure')
    monkeypatch.setattr(clients, 'http_login', rejected)
    monkeypatch.setattr(payable_source, 'fetch_payables', lambda client: client._login())
    with session_scope() as session:
        project = _project(session, "__认证预览__")
        contract(session, project, "CGHT1")
        nid = notice(session, project, "待预览", supplier="甲").id
    payload = api.AutoLinkPreviewIn(notice_ids=[nid], session_mode="http", allow_kick=True)
    with pytest.raises(AppError, match="i8 登录未成功") as failure:
        api.api_auto_link_preview(payload)
    assert failure.value.code == "i8_auth_failed" and "isolated authentication failure" not in str(failure.value)
    assert calls == [False]
    with session_scope() as session:
        assert repository.payment_of_notice(session, nid) is None


@pytest.mark.parametrize('allow_kick,authenticated', [(False, False), (True, True), (True, False)])
def test_http_online_conflict_kicks_only_when_opted_in_without_failure_loop(monkeypatch, allow_kick, authenticated):
    from app.mod02_i8 import login as http_login
    calls = []
    client_type = httpx.Client
    def respond(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(200, json={'success': False, 'msg': json.dumps(
                {'sessionID': 'isolated-session', 'userId': 'isolated'})})
        if request.url.path == http_login.KICK_PATH:
            return httpx.Response(200, json={'success': True})
        if authenticated:
            return httpx.Response(200, json={'accesstoken': 'isolated'}, headers={'set-cookie': 'session=isolated'})
        return httpx.Response(200, json={'msg': 'upstream-only-fixture-detail'})
    monkeypatch.setattr(http_login, 'get_settings', lambda: SimpleNamespace())
    monkeypatch.setattr(http_login, 'i8_base_of', lambda settings: 'https://i8.invalid')
    monkeypatch.setattr(http_login, 'sm2_encrypt', lambda plain: plain)
    monkeypatch.setattr(http_login.httpx, 'Client', lambda **kw:
                        client_type(**kw, transport=httpx.MockTransport(respond)))
    result = http_login.http_login(user='isolated', password='', **({'allow_kick': True} if allow_kick else {}))
    assert result.ok is authenticated
    assert "upstream-only-fixture-detail" not in result.detail
    assert result.conflict and result.kicked_online is allow_kick
    assert calls == ([http_login.LOGIN_PATH, http_login.KICK_PATH, http_login.LOGIN_PATH]
                     if allow_kick else [http_login.LOGIN_PATH])
