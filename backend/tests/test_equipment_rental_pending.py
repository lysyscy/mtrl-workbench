"""分公司租赁表待定事项操作序列特征测试。"""

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core import session
from app.core.config import Settings
from app.core.db import session_scope
from app.main import create_app
from app.mod16_equipment import api as equipment_api
from app.mod16_equipment.models import EquipmentScrap, EquipmentTransfer, RentalLine

pytestmark = pytest.mark.db

MONTH = "2026-11"


@pytest.fixture
def client(rollback_db, monkeypatch):
    monkeypatch.setattr(session, "secret", lambda: b"equipment-pending-characterization")
    settings = Settings(_env_file=None, m16_i8_sync_enabled=False)
    monkeypatch.setattr(equipment_api, "get_settings", lambda: settings)
    app = create_app()
    with TestClient(app) as http:
        http.cookies.set(session.COOKIE_NAME, session.make("equipment-pending-test"))
        yield http


def _req(client: TestClient, method: str, path: str, body=None, status: int = 200):
    resp = client.request(method, "/api/m16" + path, json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def _open(client: TestClient, month: str):
    return _req(client, "POST", f"/rental/{month}/open")


def _open_next(client: TestClient, prev_month: str, next_month: str, *, keep_prev_draft: bool = False):
    _req(client, "POST", f"/rental/{prev_month}/confirm")
    opened = _open(client, next_month)
    if keep_prev_draft:
        _req(client, "POST", f"/rental/{prev_month}/unconfirm")
    return opened


def _add(client: TestClient, **overrides):
    month = overrides.get("target_month", MONTH)
    if not _req(client, "GET", f"/rental?month={month}")["month_exists"]:
        _open(client, month)
    payload = {
        "item_category": "equipment",
        "name": "待定测试焊机",
        "spec": "BX-500",
        "unit": "台",
        "quantity": 1,
        "purchase_date": f"{month}-03",
        "purchase_project_custom": "项目甲",
        "purchase_price": "100.20",
        "in_rental": "yes",
        "target_month": month,
    } | overrides
    return _req(client, "POST", "/equipment", payload)


def _transfer(client: TestClient, equipment_ids: list[int], to_project: str, day: int, month: str = MONTH):
    return _req(
        client,
        "POST",
        "/transfers",
        {"equipment_ids": equipment_ids, "to_project_custom": to_project, "transfer_date": f"{month}-{day:02d}"},
    )


def _resolve(client: TestClient, line_id: int, choice: str, status: int = 200):
    return _req(client, "POST", f"/rental/lines/{line_id}/resolve", {"choice": choice}, status=status)


def _reload_line(line_id: int) -> tuple[str, dict | None, str, str, Decimal | None, list[int]]:
    with session_scope() as db:
        line = db.get(RentalLine, line_id)
        assert line is not None
        parsed = json.loads(line.pending_meta_json) if line.pending_meta_json is not None else None
        return (
            line.pending_action_type,
            parsed,
            line.project_name,
            line.billing_status,
            line.amount,
            sorted(m.equipment_id for m in line.members),
        )


def test_pending_transfer_then_scrap_queue_order_and_next_month_carry(client: TestClient):
    created = _add(client)
    eq_id = created["equipment"][0]["id"]
    line_id = created["rental_line_ids"][0]
    _resolve(client, line_id, "this_month")

    tr = _transfer(client, [eq_id], "项目乙", day=10)
    transfer_id = tr["transfers"][0]["id"]
    sc = _req(client, "POST", "/scraps", {"equipment_id": eq_id, "scrap_date": f"{MONTH}-20", "reason": "报废"})
    scrap_id = sc["scraps"][0]["id"]

    # Reload from DB: transfer is head, scrap is queued.
    kind, parsed, project_name, billing_status, amount, eq_ids = _reload_line(line_id)
    assert kind == "transfer_attribution"
    assert parsed is not None
    assert parsed["transfer_id"] == transfer_id
    assert len(parsed["queue"]) == 1
    assert parsed["queue"][0]["kind"] == "scrap_stop"
    assert parsed["queue"][0]["details"]["scrap_id"] == scrap_id
    assert (project_name, billing_status, amount, eq_ids) == ("项目甲", "normal", Decimal("5.01"), [eq_id])

    # Wrong choice for current head fails cleanly without mutating persisted state.
    _resolve(client, line_id, "stop_this_month", status=409)
    assert _reload_line(line_id)[:2] == (kind, parsed)

    # Resolve head transfer -> promotes scrap_stop and keeps next_project/next_transfer_id.
    _resolve(client, line_id, "to_project")
    kind2, parsed2, project2, billing2, amount2, _ = _reload_line(line_id)
    assert kind2 == "scrap_stop"
    assert parsed2 is not None
    assert parsed2["scrap_id"] == scrap_id
    assert parsed2["next_project"] == "项目乙"
    assert parsed2["next_transfer_id"] == transfer_id
    assert (project2, billing2, amount2) == ("项目乙", "normal", Decimal("5.01"))

    # Resolve scrap_stop (charge_this_month) -> sets stop_next, preserves next_project/next_transfer_id.
    _resolve(client, line_id, "charge_this_month")
    kind3, parsed3, project3, billing3, amount3, _ = _reload_line(line_id)
    assert kind3 == "none"
    assert parsed3 is not None
    assert parsed3["stop_next"] is True
    assert parsed3["next_project"] == "项目乙"
    assert parsed3["next_transfer_id"] == transfer_id
    assert "scrap_id" not in parsed3
    assert "transfer_id" not in parsed3
    assert (project3, billing3, amount3) == ("项目乙", "normal", Decimal("5.01"))

    with session_scope() as db:
        tr_row = db.get(EquipmentTransfer, transfer_id)
        sc_row = db.get(EquipmentScrap, scrap_id)
        assert tr_row is not None and tr_row.rental_attribution == "to_project"
        assert sc_row is not None and sc_row.rental_stop_status == "charge_this_month"

    # Next month carry skips line because stop_next is True.
    next_view = _open_next(client, MONTH, "2026-12")
    assert next_view["projects"] == []


def test_overrides_and_line_metadata_survive_pending_enqueue_resolve_and_undo(client: TestClient):
    created = _add(client, item_category="turnover", custom_unit_price="10.00")
    eq_id = created["equipment"][0]["id"]
    line_id = created["rental_line_ids"][0]
    _resolve(client, line_id, "this_month")

    # Open 2026-12 as draft and set an explicit override on 2026-12 so it blocks propagation from 2026-11.
    _open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    dec_line = _req(client, "GET", "/rental?month=2026-12")["projects"][0]["lines"][0]
    dec_line_id = dec_line["id"]
    _req(client, "PATCH", f"/rental/lines/{dec_line_id}", {"custom_unit_price": "12.00"})

    # Queue two transfers in 2026-12, undo the latest, resolve the remaining one.
    tr1 = _transfer(client, [eq_id], "项目乙", day=10, month="2026-12")["transfers"][0]["id"]
    tr2 = _transfer(client, [eq_id], "项目丙", day=15, month="2026-12")["transfers"][0]["id"]
    _req(client, "DELETE", f"/transfers/{tr2}")
    _resolve(client, dec_line_id, "to_project")

    kind, parsed, project_name, billing_status, amount, _ = _reload_line(dec_line_id)
    assert kind == "none"
    assert parsed is not None
    assert parsed["overrides"] == ["custom_unit_price"]
    assert parsed["next_project"] == "项目乙"
    assert parsed["next_transfer_id"] == tr1
    assert (project_name, billing_status, amount) == ("项目乙", "normal", Decimal("12.00"))

    # Editing 2026-11 custom_unit_price must still respect 2026-12's preserved override.
    _req(client, "PATCH", f"/rental/lines/{line_id}", {"custom_unit_price": "20.00"})
    dec_after = _req(client, "GET", "/rental?month=2026-12")["projects"][0]["lines"][0]
    assert dec_after["custom_unit_price"] == "12.00"
    assert dec_after["amount"] == "12.00"


def test_undo_head_transfer_promotes_queued_purchase_start_after_revival(client: TestClient):
    created = _add(client)
    eq_id = created["equipment"][0]["id"]
    line_id = created["rental_line_ids"][0]
    _resolve(client, line_id, "this_month")

    tr_id = _transfer(client, [eq_id], "项目乙", day=12)["transfers"][0]["id"]
    # Disable in_rental -> line stops with suspended_billing while transfer_attribution remains at head.
    _req(client, "PATCH", f"/equipment/{eq_id}", {"in_rental": "no"})
    kind, parsed, _, billing, _, _ = _reload_line(line_id)
    assert kind == "transfer_attribution"
    assert billing == "stopped"
    assert parsed is not None and parsed["suspended_billing"] == "normal"

    # Re-enable in_rental -> revives line (skip_month), clears suspended_billing, queues new_purchase_start.
    _req(client, "PATCH", f"/equipment/{eq_id}", {"in_rental": "yes"})
    kind2, parsed2, _, billing2, _, _ = _reload_line(line_id)
    assert kind2 == "transfer_attribution"
    assert billing2 == "skip_month"
    assert parsed2 is not None
    assert "suspended_billing" not in parsed2
    assert len(parsed2["queue"]) == 1
    assert parsed2["queue"][0]["kind"] == "new_purchase_start"

    # Undo head transfer -> promotes queued new_purchase_start to head.
    _req(client, "DELETE", f"/transfers/{tr_id}")
    kind3, parsed3, project3, billing3, _, _ = _reload_line(line_id)
    assert kind3 == "new_purchase_start"
    assert parsed3 is not None
    assert parsed3["this_month"] == MONTH
    assert "transfer_id" not in parsed3
    assert (project3, billing3) == ("项目甲", "skip_month")

    # Resolve promoted new_purchase_start.
    _resolve(client, line_id, "this_month")
    kind4, parsed4, project4, billing4, amount4, _ = _reload_line(line_id)
    assert (kind4, parsed4, project4, billing4, amount4) == ("none", None, "项目甲", "normal", Decimal("5.01"))


def test_undo_pending_transfer_on_grouped_line_merges_unit_back(client: TestClient):
    created = _add(client, quantity=3, custom_unit_price="8.00")
    eq_ids = [row["id"] for row in created["equipment"]]
    group_line_id = created["rental_line_ids"][0]
    _resolve(client, group_line_id, "this_month")

    tr = _transfer(client, [eq_ids[0]], "项目乙", day=14)
    transfer_id = tr["transfers"][0]["id"]
    split_line_id = tr["rental_line_ids"][0]
    assert split_line_id != group_line_id

    # Other two units stay untouched on group_line_id.
    kind_g, parsed_g, _, billing_g, amount_g, members_g = _reload_line(group_line_id)
    assert (kind_g, parsed_g, billing_g, amount_g, members_g) == (
        "none",
        None,
        "normal",
        Decimal("16.00"),
        sorted(eq_ids[1:]),
    )

    # Undo pending transfer -> removes pending action and merges unit back into group_line_id.
    _req(client, "DELETE", f"/transfers/{transfer_id}")
    kind_after, parsed_after, project_after, billing_after, amount_after, members_after = _reload_line(group_line_id)
    assert (kind_after, parsed_after, project_after, billing_after, amount_after, members_after) == (
        "none",
        None,
        "项目甲",
        "normal",
        Decimal("24.00"),
        sorted(eq_ids),
    )


def test_location_rename_updates_head_queue_and_next_project_metadata(client: TestClient):
    loc = _req(client, "POST", "/locations", {"name": "旧仓"})
    created = _add(client, purchase_project_custom="旧仓")
    eq_id = created["equipment"][0]["id"]
    line_id = created["rental_line_ids"][0]
    _resolve(client, line_id, "this_month")

    # Resolve transfer 1 (-> 旧仓? No, from 旧仓 -> 项目乙, then 项目乙 -> 旧仓 resolved, then 旧仓 -> 项目丙 pending, then 项目丙 -> 旧仓 queued)
    _transfer(client, [eq_id], "项目乙", day=5)
    _resolve(client, line_id, "from_project")
    _transfer(client, [eq_id], "旧仓", day=8)
    _resolve(client, line_id, "to_project")
    _transfer(client, [eq_id], "项目丙", day=12)
    _transfer(client, [eq_id], "旧仓", day=16)

    _req(client, "PATCH", f"/locations/{loc['id']}", {"name": "新仓"})
    kind, parsed, project_name, _, _, _ = _reload_line(line_id)
    assert kind == "transfer_attribution"
    assert project_name == "新仓"
    assert parsed is not None
    assert parsed["next_project"] == "新仓"
    assert parsed["from_project"] == "新仓"
    assert parsed["queue"][0]["details"]["to_project"] == "新仓"
