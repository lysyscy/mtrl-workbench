"""mod16 租赁明细批量裁决（resolve-batch）行为回归测试。"""

import pytest

pytestmark = pytest.mark.db
from fastapi.testclient import TestClient

from app.core import session
from app.core.config import Settings
from app.main import create_app
from app.mod16_equipment import api as equipment_api


@pytest.fixture
def client(rollback_db, monkeypatch):
    monkeypatch.setattr(session, "secret", lambda: b"equipment-batch-isolated-test")
    settings = Settings(_env_file=None, m16_i8_sync_enabled=False)
    monkeypatch.setattr(equipment_api, "get_settings", lambda: settings)
    app = create_app()
    with TestClient(app) as http:
        http.cookies.set(session.COOKIE_NAME, session.make("equipment-batch-test"))
        yield http


def _create_equipment(client: TestClient, *, name: str, spec: str, quantity: int, project: str, purchase_date: str):
    preview = client.post(
        "/api/m16/equipment/preview",
        json={"name": name, "purchase_date": purchase_date, "quantity": quantity, "item_category": "equipment"},
    )
    assert preview.status_code == 200
    created = client.post(
        "/api/m16/equipment",
        json={
            "name": name,
            "spec": spec,
            "unit": "台",
            "quantity": quantity,
            "purchase_date": purchase_date,
            "purchase_project_custom": project,
            "purchase_price": "2831.80",
            "in_rental": "yes",
            "expected_codes": preview.json()["codes"],
            "target_month": purchase_date[:7],
        },
    )
    assert created.status_code == 200
    return created.json()


def test_resolve_batch_validation_rejects_empty_and_duplicates(client: TestClient):
    empty = client.post("/api/m16/rental/lines/resolve-batch", json={"items": []})
    assert empty.status_code == 422

    dup = client.post(
        "/api/m16/rental/lines/resolve-batch",
        json={
            "items": [
                {"line_id": 1, "choice": "from_project"},
                {"line_id": 1, "choice": "to_project"},
            ]
        },
    )
    assert dup.status_code == 422


def _open_month(client: TestClient, month: str):
    resp = client.post(f"/api/m16/rental/{month}/open")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_resolve_batch_merges_transfers_and_rolls_back_atomically(client: TestClient):
    month = "2026-12"
    _open_month(client, "2026-11")
    created = _create_equipment(
        client,
        name="批量裁决测试输送机",
        spec="3T",
        quantity=3,
        project="批测调出项目",
        purchase_date="2026-11-10",
    )
    eq_ids = [item["id"] for item in created["equipment"]]

    nov = client.get("/api/m16/rental", params={"month": "2026-11"})
    assert nov.status_code == 200
    nov_lines = [
        line for group in nov.json()["projects"] for line in group["lines"] if line["name"] == "批量裁决测试输送机"
    ]
    assert len(nov_lines) == 1
    res_nov = client.post(
        "/api/m16/rental/lines/resolve-batch",
        json={"items": [{"line_id": nov_lines[0]["id"], "choice": "this_month"}]},
    )
    assert res_nov.status_code == 200
    assert res_nov.json()["resolved_count"] == 1
    assert client.post("/api/m16/rental/2026-11/confirm").status_code == 200
    _open_month(client, month)

    transfer = client.post(
        "/api/m16/transfers",
        json={
            "equipment_ids": eq_ids,
            "to_project_custom": "批测调入项目",
            "transfer_date": "2026-12-26",
        },
    )
    assert transfer.status_code == 200
    line_ids = transfer.json()["rental_line_ids"]
    assert len(line_ids) == 3

    bad = client.post(
        "/api/m16/rental/lines/resolve-batch",
        json={
            "items": [
                {"line_id": line_ids[0], "choice": "from_project"},
                {"line_id": line_ids[1], "choice": "this_month"},
            ]
        },
    )
    assert bad.status_code == 409

    dec_before = client.get("/api/m16/rental", params={"month": month})
    assert dec_before.status_code == 200
    pending_before = [
        line
        for group in dec_before.json()["projects"]
        for line in group["lines"]
        if line["id"] in line_ids and line["pending_action_type"] == "transfer_attribution"
    ]
    assert len(pending_before) == 3

    ok = client.post(
        "/api/m16/rental/lines/resolve-batch",
        json={"items": [{"line_id": lid, "choice": "from_project"} for lid in line_ids]},
    )
    assert ok.status_code == 200
    assert ok.json()["resolved_count"] == 3

    dec_after = client.get("/api/m16/rental", params={"month": month})
    assert dec_after.status_code == 200
    merged = [
        line
        for group in dec_after.json()["projects"]
        if group["project_name"] == "批测调出项目"
        for line in group["lines"]
        if line["name"] == "批量裁决测试输送机"
    ]
    assert len(merged) == 1
    assert merged[0]["pending_action_type"] == "none"
    assert merged[0]["quantity"] == "3.0000"


def test_stop_rental_line_syncs_equipment_in_rental_to_no(client: TestClient):
    _open_month(client, "2026-12")
    created = _create_equipment(
        client,
        name="停租同步测试焊机",
        spec="BX1-500",
        quantity=2,
        project="停租同步项目",
        purchase_date="2026-12-05",
    )
    eq_ids = [item["id"] for item in created["equipment"]]
    line_id = created["rental_line_ids"][0]

    stopped = client.patch(f"/api/m16/rental/lines/{line_id}", json={"billing_status": "stopped"})
    assert stopped.status_code == 200
    assert stopped.json()["billing_status"] == "stopped"

    for eq_id in eq_ids:
        detail = client.get(f"/api/m16/equipment/{eq_id}")
        assert detail.status_code == 200
        assert detail.json()["equipment"]["in_rental"] == "no"

    transfer = client.post(
        "/api/m16/transfers",
        json={
            "equipment_ids": eq_ids,
            "to_project_custom": "目标项目",
            "transfer_date": "2026-12-20",
        },
    )
    assert transfer.status_code == 200
    assert transfer.json()["rental_line_ids"] == []
