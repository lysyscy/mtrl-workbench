"""TAIL-504 contract at the notice route, using a fake i8 and the real session clients."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

pytestmark = pytest.mark.db
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core import app_settings
from app.core.config import I8_PATH_PAYMENT_NOTICE
from app.core.errors import ExternalServiceError, MustReportError
from app.core.session import set_current_name
from app.main import _install_error_handlers
from app.mod02_i8 import browser_broker, cookie_store, login, session_policy
from app.mod02_i8.notice_source import NoticeDetailFetcher
from app.mod03_notice import fetch_jobs
from app.mod03_notice.router import router
from tests.test_notice_fetch_jobs import JOB_PATH

BASE = "https://i8.example.test"
DEVICE = "notice-test-device"
OWNER = "operator"
PAYLOAD = {"year_month": "2026-10", "session_mode": "http"}
SOURCE = {
    "Record": [{
        "PhId": "isolated-notice", "BillNo": "N-1", "BillDt": "2026-10-05",
        "PhidBusType_EXName": "付劳务公司款", "ApproveAmt": "8.50",
    }],
}


@pytest.fixture
def case(monkeypatch, rollback_db):
    state = SimpleNamespace(
        base=BASE, user="i8-operator", requests=[], cache_reads=[], cached="", expires=False, online=True,
        store=browser_broker.BrowserBroker(),
    )
    monkeypatch.setattr(browser_broker, "_BROKER", state.store)
    monkeypatch.setattr(app_settings, "effective", lambda key, default: state.base if key == "i8_base_url" else default)
    monkeypatch.setattr(session_policy, "current_i8_credentials", lambda: (state.user, ""))
    monkeypatch.setattr(session_policy, "_tokens", {})
    monkeypatch.setattr(login, "sm2_encrypt", lambda plain: plain)

    def load_cookie(user, origin):
        assert origin == session_policy._origin_of(state.base)
        state.cache_reads.append(user)
        return state.cached

    monkeypatch.setattr(cookie_store, "load", load_cookie)
    monkeypatch.setattr(cookie_store, "save", lambda *args, **kwargs: None)
    monkeypatch.setattr(cookie_store, "clear", lambda *args, **kwargs: None)

    def respond(request):
        assert request.url.host == httpx.URL(state.base).host
        state.requests.append(request)
        path = request.url.path
        if path == login.LOGIN_PATH:
            payload = json.loads(parse_qs(request.content.decode())["body"][0])
            if not state.online or payload.get("isOnlineCheck") == "1":
                return httpx.Response(200, json={"accesstoken": "isolated"}, headers={"set-cookie": "i8-test=new"})
            return httpx.Response(200, json={"msg": json.dumps({
                "sessionID": "existing-session", "userId": "test-i8-user", "ipAddress": "127.0.0.1",
            })})
        if path == login.KICK_PATH:
            return httpx.Response(200)
        assert path == I8_PATH_PAYMENT_NOTICE
        return httpx.Response(401) if state.expires else httpx.Response(200, json=SOURCE)

    client_type = httpx.Client

    def mock_http_client(**kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(respond))
        return client_type(**kwargs)

    monkeypatch.setattr(httpx, "Client", mock_http_client)
    app = FastAPI()
    _install_error_handlers(app)
    app.include_router(router)
    from app.mod02_i8.router import router as session_router
    app.include_router(session_router)

    @app.middleware("http")
    async def bind_identity(request: Request, call_next):
        set_current_name(request.headers.get("x-test-owner", OWNER))
        return await call_next(request)

    work = []

    class DeferredThread:
        def __init__(self, *, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            work.append(self.run)

    monkeypatch.setattr(fetch_jobs, "Thread", DeferredThread)
    with TestClient(app) as client:
        def post(payload=None, *, owner=OWNER):
            return client.post(JOB_PATH, json=PAYLOAD if payload is None else payload,
                               headers={"x-test-owner": owner})

        def finish(reply, *, owner=OWNER):
            assert reply.status_code == 202, reply.text
            work.pop(0)()
            return client.get(f"{JOB_PATH}/{reply.json()['id']}", headers={"x-test-owner": owner}).json()

        state.post, state.finish, state.work = post, finish, work
        state.active_job = lambda: client.get(f"{JOB_PATH}/active").json()
        state.cancel = lambda token, owner=OWNER: client.post(
            "/api/m02/session/kick-cancel", json={"kick_token": token}, headers={"x-test-owner": owner},
        )
        yield state


def test_failed_login_logs_only_safe_metadata(case):
    attempts = iter([
        httpx.Response(200, json={}),
        httpx.Response(500, json={"accesstoken": "synthetic-sensitive-body"}),
    ])
    messages = []
    sink = login.logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        original = httpx.Client

        def mock_client(**kwargs):
            return original(**kwargs, transport=httpx.MockTransport(lambda request: next(attempts)))

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(httpx, "Client", mock_client)
            result = login.login_at(BASE, "fixture", "", encrypt=lambda plain: plain)
    finally:
        login.logger.remove(sink)

    assert not result.ok
    assert len(messages) == 1
    assert "synthetic-sensitive-body" not in messages[0]
    for field in ("500", "has_accesstoken=True", "has_cookie=False", "kicked=False"):
        assert field in messages[0]


@pytest.mark.parametrize(("method", "key"), [("fetch_detail", "Record"), ("fetch_flow", "data")])
@pytest.mark.parametrize(("fields", "valid"), [
    ({"Code": "500"}, False), ({"code": 503, "Success": True}, False),
    ({"Code": 0, "Success": False}, False), ({"Code": 0, "code": " 503 "}, False),
    ({}, True), ({"Code": 0}, True), ({"code": " 200 ", "success": True}, True),
])
def test_notice_list_envelope_checks_status_before_confirming_empty(monkeypatch, method, key, fields, valid):
    calls = []

    def respond(path, **kwargs):
        calls.append(path)
        return {key: [], **fields}

    monkeypatch.setattr("app.mod02_i8.notice_source.time.sleep", lambda _: None)
    fetcher = NoticeDetailFetcher(SimpleNamespace(post_json=respond, get_json=respond))
    fetch = getattr(fetcher, method)
    if valid:
        assert fetch("fixture") == []
    else:
        with pytest.raises(ExternalServiceError, match="读取失败"):
            fetch("fixture")
    assert len(calls) == (2 if valid else 1)


def paths(case):
    return [request.url.path for request in case.requests]


def conflict_token(response):
    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "i8_online_conflict"
    assert "让现有会话下线" in error["message"]
    return error["detail"]["kick_token"]


def browser_request(case, *, status=200):
    def relay():
        pending = case.store.take_pending(OWNER, DEVICE, timeout=3)
        assert pending is not None
        response = json.dumps(SOURCE).encode()
        assert case.store.complete(OWNER, DEVICE, pending.ticket, generation=pending.generation, status=status,
                                   headers={"content-type": "application/json"}, body=response,
                                   declared_length=len(response))
        return pending

    with ThreadPoolExecutor(max_workers=1) as executor:
        ticket = executor.submit(relay)
        reply = case.post({**PAYLOAD, "session_mode": "browser", "device_id": DEVICE, "allow_kick": True})
        result = case.finish(reply)
        return result, ticket.result()


def test_notice_fetch_uses_the_connected_browser_and_writes_receipt(case):
    case.store.connect(OWNER, DEVICE, BASE)
    job, pending = browser_request(case)
    assert job["status"] == "completed"
    assert job["result"]["upserted"] == 1
    assert job["result"]["receipt"]["scope"] == "2026-10"
    assert pending.url == BASE + I8_PATH_PAYMENT_NOTICE
    form = parse_qs(pending.body.decode())
    assert "2026-10-01" in form["queryfilter"][0] and "2026-10-31" in form["queryfilter"][0]
    assert case.requests == case.cache_reads == []


@pytest.mark.parametrize("mode", [None, "", "unexpected"])
def test_explicit_mode_required_before_any_i8_client(case, mode):
    payload = {"year_month": "2026-10", "allow_kick": True}
    if mode is not None:
        payload["session_mode"] = mode
    assert case.post(payload).status_code == 400
    assert case.requests == case.cache_reads == []


@pytest.mark.parametrize("failure", ["disconnected", "wrong_device", "wrong_origin", "expired"])
def test_browser_session_failures_never_reach_direct_login(case, failure):
    if failure == "wrong_device":
        case.store.connect(OWNER, "other-device", BASE)
    if failure == "wrong_origin":
        case.store.connect(OWNER, DEVICE, "https://other.example.test")
    if failure == "expired":
        case.store.connect(OWNER, DEVICE, BASE)
        job, _ = browser_request(case, status=401)
        assert job["status"] == "failed"
        assert "会话" in job["error_message"] and "Excel" not in job["error_message"]
        assert not job["result"]["notices_saved"]
        assert case.requests == case.cache_reads == []
        return
    else:
        reply = case.post({**PAYLOAD, "session_mode": "browser", "device_id": DEVICE, "allow_kick": True})
    expected = {
        "disconnected": (400, "i8_browser_relay_unavailable"),
        "wrong_device": (400, "i8_browser_relay_unavailable"),
        "wrong_origin": (409, "i8_strict_target_mismatch"),
    }
    assert (reply.status_code, reply.json()["code"]) == expected[failure]
    assert case.requests == case.cache_reads == []


def test_http_reuses_the_bound_account_cookie(case):
    case.cached = "i8-test=cached"
    assert case.finish(case.post())["status"] == "completed"
    assert paths(case) == [I8_PATH_PAYMENT_NOTICE] * 2
    assert case.cache_reads == [case.user]
    assert all(request.headers["cookie"] == case.cached for request in case.requests)


def test_http_can_log_in_without_a_confirmation_when_there_is_no_conflict(case):
    case.online = False
    assert case.finish(case.post())["status"] == "completed"
    assert paths(case) == [login.LOGIN_PATH, login.LOGIN_PATH, I8_PATH_PAYMENT_NOTICE, I8_PATH_PAYMENT_NOTICE]


@pytest.mark.parametrize("cached_cookie", ["", "i8-test=cached"])
def test_job_reports_direct_conflict_before_accepting_and_reuses_validated_client(case, cached_cookie):
    case.cached = cached_cookie
    case.expires = bool(cached_cookie)
    token = conflict_token(case.post())
    assert case.active_job() is None and not case.work
    assert login.KICK_PATH not in paths(case)
    case.expires = False
    case.cached = ""
    reply = case.post({**PAYLOAD, "kick_token": token})
    assert reply.status_code == 202 and reply.json()["stage"] == "fetching_notices"
    notices = [request for request in case.requests if request.url.path == I8_PATH_PAYMENT_NOTICE]
    assert parse_qs(notices[-1].content.decode())["limit"] == ["1"]
    assert case.finish(reply)["result"]["saved"] == 1
    assert paths(case).count(login.KICK_PATH) == 1
    assert parse_qs(case.requests[-1].content.decode())["limit"] == ["5000"]
    assert case.requests[-1].headers["cookie"] == "i8-test=new"


def test_only_one_concurrent_confirmation_can_kick(case):
    token = conflict_token(case.post({**PAYLOAD, "allow_kick": True}))
    assert paths(case) == [login.LOGIN_PATH]
    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(executor.map(case.post, [{**PAYLOAD, "kick_token": token}] * 2))
    assert [reply.status_code for reply in replies] == [202, 202]
    assert replies[0].json()["id"] == replies[1].json()["id"]
    assert len(case.work) == 1 and case.finish(replies[0])["status"] == "completed"
    assert case.post({**PAYLOAD, "kick_token": token}).status_code == 400
    assert paths(case) == [login.LOGIN_PATH, login.LOGIN_PATH, login.KICK_PATH, login.LOGIN_PATH,
                           I8_PATH_PAYMENT_NOTICE, I8_PATH_PAYMENT_NOTICE]


@pytest.mark.parametrize("change", ["scope", "owner", "origin", "user", "expired", "invalid", "mode"])
def test_rejected_confirmation_causes_no_direct_request(case, monkeypatch, change):
    token = conflict_token(case.post())
    request, owner = {**PAYLOAD, "kick_token": token}, OWNER
    if change == "scope":
        request["year_month"] = "2026-11"
    elif change == "owner":
        owner = "other-owner"
    elif change == "origin":
        case.base = "https://other.example.test"
    elif change == "user":
        case.user = "other-i8-user"
    elif change == "expired":
        monkeypatch.setattr(session_policy, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    elif change == "invalid":
        request["kick_token"] = "unissued-token"
    else:
        request["session_mode"] = "browser"
    reply = case.post(request, owner=owner)
    assert reply.status_code == 400, reply.text
    assert paths(case) == [login.LOGIN_PATH]


def test_confirmation_is_bound_to_the_operation(case):
    token = conflict_token(case.post())
    with pytest.raises(MustReportError, match="确认已失效"):
        with session_policy.unified_i8_session(
            {"session_mode": "http", "kick_token": token}, owner=OWNER,
            operation="different.operation", scope={"year_month": PAYLOAD["year_month"]},
        ):
            pytest.fail("a token from notice fetch cannot authorize a different operation")
    assert paths(case) == [login.LOGIN_PATH]


def test_confirmation_cannot_kick_again_on_immediate_session_expiry(case):
    token = conflict_token(case.post())
    case.expires = True
    reply = case.post({**PAYLOAD, "kick_token": token})
    assert reply.status_code == 409
    assert "detail" not in reply.json()
    assert paths(case).count(login.KICK_PATH) == 1
    assert case.post({**PAYLOAD, "kick_token": token}).status_code == 400
    assert paths(case).count(login.KICK_PATH) == 1


def test_kick_cancel_is_authenticated_owner_scoped_and_single_use(case):
    conflict = {**PAYLOAD, "session_mode": "http"}
    token = conflict_token(case.post(conflict))
    assert case.cancel(token, owner="").status_code == 401
    assert case.cancel(token, owner="different-account").status_code == 200
    assert case.finish(case.post({**conflict, "kick_token": token}))["status"] == "completed"
    assert paths(case).count(login.KICK_PATH) == 1
    assert case.cancel(token).status_code == 200
    assert case.post({**conflict, "kick_token": token}).status_code == 400

    token = conflict_token(case.post(conflict))
    assert case.cancel(token).status_code == 200
    assert case.cancel(token).status_code == 200
    assert case.post({**conflict, "kick_token": token}).status_code == 400
    assert paths(case).count(login.KICK_PATH) == 1
