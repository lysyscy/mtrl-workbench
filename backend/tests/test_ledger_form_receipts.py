"""Retired ledger pages must not receive redirects after a committed write."""
from contextlib import nullcontext

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mod05_flow import router as routes


def test_ledger_remark_json_receipt_without_redirect(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "session_scope", nullcontext)
    payload = {"category": "material", "project_id": 1, "ym": "2026-01", "remark": "保存备注", "token": "v1"}
    receipt = {"ok": True, "message": "备注已存：保存备注"}
    monkeypatch.setattr(routes.history, "save_remark", lambda s, **kw: receipt if kw == payload else {})
    with TestClient(app, follow_redirects=False) as client:
        response = client.post("/api/m05/ledger/remark", json=payload)
        assert response.status_code == 200
        assert response.json() == receipt
        assert "location" not in response.headers
        assert client.post("/m05/ledger/remark", data=payload).status_code == 404
        payload.pop("token")
        assert client.post("/api/m05/ledger/remark", json=payload).status_code == 422
