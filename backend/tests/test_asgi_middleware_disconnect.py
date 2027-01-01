import asyncio
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import audit, session
from tools.dev.frontend_preview import install_preview_auto_login
from tools.dev.frontend_preview_copy import restrict_copy_preview

JS = b"const example = 1;\n" * 5000
ASSET = "/preview/assets/main.js"


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/main.js").write_bytes(JS)
    (tmp_path / "index.html").write_text(f'<script src="{ASSET}"></script>', encoding="utf-8")
    settings = main.get_settings().model_copy(update={
        "frontend_app_dir": "", "frontend_preview_dir": str(tmp_path),
        "allowed_ip_cidrs": "10.0.0.0/8, 127.0.0.0/8", "cors_allow_origins": "http://example.test",
    })
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    key = secrets.token_bytes(32)
    monkeypatch.setattr(session, "secret", lambda: key)
    return main.create_app()


def install_preview(app):
    install_preview_auto_login(app, port=8065, account="tester")
    restrict_copy_preview(app, full_app=True)


@pytest.mark.parametrize("preview", [False, True])
def test_disconnect_before_gzip_body(app, preview):
    if preview:
        install_preview(app)
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "method": "GET", "path": ASSET, "query_string": b"", "client": ("127.0.0.1", 1234),
        "headers": [(b"host", b"127.0.0.1:8065"), (b"accept-encoding", b"gzip")],
    }
    disconnected = False
    sent = []

    async def receive():
        nonlocal disconnected
        disconnected = True
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    assert disconnected and not sent


def test_compression_and_request_id(app):
    @app.get("/large")
    async def large():
        return {"text": "a" * 2048}

    client = TestClient(app, client=("127.0.0.1", 1234), headers={"Accept-Encoding": "gzip"})
    js = client.get(ASSET)
    assert js.content == JS
    large_response = client.get("/large")
    assert large_response.json() == {"text": "a" * 2048}
    for response in (js, large_response):
        assert response.headers["content-encoding"] == "gzip"
        assert len(response.headers["x-request-id"]) == 12
    small = client.get("/healthz")
    assert small.status_code == 200 and "content-encoding" not in small.headers


@pytest.mark.parametrize("host", ["invalid", "192.168.1.1"])
def test_ip_rejection_precedes_request_id(app, host):
    response = TestClient(app, client=(host, 1)).get("/healthz", headers={"X-Forwarded-For": "127.0.0.1"})
    assert response.status_code == 403 and response.json()["code"] == "forbidden"
    assert "x-request-id" not in response.headers


def test_write_context_and_exception_cleanup(app):
    def context():
        return [session.current_name(), audit.actor_context.get(), audit.request_id_context.get(), audit.route_context.get()]

    @app.post("/write")
    async def write():
        return context()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("real-boom")

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("10.1.2.3", 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            denied = await client.post("/write")
            assert denied.status_code == 401 and denied.headers["x-request-id"]
            client.cookies.set(session.COOKIE_NAME, session.make("tester"))
            response = await client.post("/write", headers={"x-request-id": "r" * 80})
            assert response.headers["x-request-id"] == "r" * 64
            assert response.json() == ["tester", "tester", "r" * 64, "/write"]
            assert context() == [""] * 4
            with pytest.raises(RuntimeError, match="real-boom"):
                await client.get("/boom")
            assert context() == [""] * 4

    asyncio.run(exercise())
    assert TestClient(app, client=("127.0.0.1", 1), raise_server_exceptions=False).get("/boom").status_code == 500


def test_preview_document_login_and_explicit_logout(app):
    install_preview(app)
    client = TestClient(app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8065")
    navigation = {"sec-fetch-mode": "navigate", "sec-fetch-dest": "document", "sec-fetch-site": "none"}
    assert "set-cookie" not in client.get(ASSET, headers=navigation).headers
    document = client.get("/preview", headers=navigation)
    assert session.read(document.cookies[session.COOKIE_NAME]) == "tester"
    assert "HttpOnly; Path=/; SameSite=lax" in document.headers["set-cookie"]
    logout = client.post("/api/m15/logout")
    assert session.COOKIE_NAME not in client.cookies
    marker = f"{session.COOKIE_NAME}_logged_out=1; HttpOnly; Max-Age=1800; Path=/; SameSite=lax"
    assert marker in logout.headers.get_list("set-cookie")
    assert "set-cookie" not in client.get("/preview", headers=navigation).headers
