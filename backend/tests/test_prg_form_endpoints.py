"""守两条非 /api/ 表单 POST 端点的 Form 参数绑定与 PRG 303 跳转行为。"""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core import session
from app.main import app
from app.mod01_projects import service as projects
from app.mod05_flow import router as flow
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


def test_ledger_remark_saves_form_fields(client, monkeypatch):
    monkeypatch.setattr(flow, "session_scope", nullcontext)
    monkeypatch.setattr(projects, "get_project", Mock())
    save = Mock(return_value="ok")
    monkeypatch.setattr(flow.repo, "set_remark", save)
    client.cookies.set(session.COOKIE_NAME, session.make("tester"))
    response = client.post("/m05/ledger/remark", data={
        "category": "material", "project_id": "1", "ym": "2026-09", "remark": "ok",
    })
    assert response.status_code == 200
    assert response.json()["ok"] is True
    save.assert_called_once_with(None, category="material", project_id=1, ym="2026-09", remark="ok")
