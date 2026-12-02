"""Retired ledger pages must not receive redirects after a committed write."""
from contextlib import nullcontext

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mod05_flow import router as routes
from app.mod01_projects import service as projects


def test_form_write_returns_receipt_without_visiting_retired_page(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    writes = []
    monkeypatch.setattr(routes, 'session_scope', lambda: nullcontext(None))
    monkeypatch.setattr(routes.repo, 'set_remark', lambda *a, **kw: writes.append(kw) or 1)
    monkeypatch.setattr(projects, 'get_project', lambda *a, **kw: None)
    with TestClient(app) as client:
        response = client.post('/m05/ledger/remark', data={
            'category': 'material', 'project_id': 1, 'ym': '2026-01', 'remark': '保存备注',
        })
    assert writes == [{'category': 'material', 'project_id': 1, 'ym': '2026-01', 'remark': '保存备注'}]
    assert response.status_code == 200, response.text
    assert response.json()['ok'] is True
    assert not response.history
