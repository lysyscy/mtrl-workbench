"""登录表单建立会话后跳转。"""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core import session
from app.main import app
from app.mod15_user import api as users


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(session, "secret", lambda: b"test-only")
    return TestClient(app)


def test_login_redirects_with_session(client, monkeypatch):
    monkeypatch.setattr(users, "session_scope", nullcontext)
    sign_in = Mock(return_value=SimpleNamespace(account="tester"))
    monkeypatch.setattr(users.LG, "sign_in", sign_in)
    response = client.post("/m15/login", follow_redirects=False, data={
        "account": "tester", "password": "example", "next": "/app/projects",
    })
    assert response.status_code == 303
    assert response.headers["location"] == "/app/projects"
    assert session.read(response.cookies[session.COOKIE_NAME]) == "tester"
    sign_in.assert_called_once_with(None, account="tester", password="example")
