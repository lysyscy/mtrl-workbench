"""三账从 HTTP 写入到 Excel 交付的隔离回归。"""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
import json
import runpy
from unittest.mock import Mock

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
import httpx
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
import pytest

pytestmark = pytest.mark.db
from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.core.db import session_scope
from app.mod01_projects.models import Project
from app.mod02_i8 import client as i8_http
from app.mod02_i8 import browser_broker, browser_relay, browser_session, equipment_relay
from app.mod02_i8.browser_session import StrictTargetMismatch
from app.mod15_user.models import UserAccount
from app.mod16_equipment import rental, service as equipment_service
from app.mod16_equipment.models import (
    EquipmentItem, EquipmentScrap, EquipmentTransfer, InventoryItem, Location, RentalLine, RentalLineEquipment, RentalMonth,
)

from app.core import session
from app.core.config import Settings
from app.main import create_app
from app.mod16_equipment import api as equipment_api
from app.mod16_equipment.sync import I8CustomFormEquipmentAdapter

ROOT = "/api/m16"
MONTH = "2026-11"
BASE = dict(name="试验焊机", purchase_date="2026-11-03", purchase_project="项目甲", purchase_price="100.125")


@pytest.fixture
def client(rollback_db, monkeypatch):
    monkeypatch.setattr(session, "secret", lambda: b"equipment-ledger-isolated-test")
    settings = Settings(_env_file=None, m16_i8_sync_enabled=False)
    monkeypatch.setattr(equipment_api, "get_settings", lambda: settings)
    app = create_app()
    with TestClient(app) as http:
        http.cookies.set(session.COOKIE_NAME, session.make("equipment-test"))
        yield http


def request(c, method, path, data=None, status=200):
    response = c.request(method, ROOT + path, json=data)
    assert response.status_code == status, response.text
    return response.json()


def open_next(c, prev, nxt, *, keep_prev_draft=False):
    request(c, "POST", f"/rental/{prev}/confirm")
    opened = request(c, "POST", f"/rental/{nxt}/open")
    if keep_prev_draft:
        request(c, "POST", f"/rental/{prev}/unconfirm")
    return opened


def add(c, **kw):
    payload = BASE | kw
    if payload.get("in_rental", "yes") == "yes":
        target = payload.get("target_month") or str(payload["purchase_date"])[:7]
        payload.setdefault("target_month", target)
        with session_scope() as db:
            if db.scalar(select(RentalMonth).where(RentalMonth.month == target)) is None:
                db.add(RentalMonth(month=target, status="draft"))
    return request(c, "POST", "/equipment", payload)


@pytest.fixture
def use_adapter(monkeypatch):
    def install(adapter):
        @contextmanager
        def opened(_mode, _device):
            yield adapter

        monkeypatch.setattr(equipment_api, "i8_adapter", opened)
    return install


def sync(c, *, equipment=None, transfer=None, query=""):
    return request(c, "POST", "/i8-sync/retry" + query,
                   {"equipment_ids": [equipment] if equipment else [], "transfer_ids": [transfer] if transfer else []})


def archive_project(db, disp, **fields):
    project = Project(**({"disp": disp, "warehouse_name": f"测试仓-{disp}", "phid": f"i8-{disp}"} | fields))
    db.add(project)
    db.flush()
    return project.id


def resolve(c, key, choice):
    return request(c, "POST", f"/rental/lines/{key}/resolve", {"choice": choice})


def workbook(c, path, **kw):
    response = c.get(ROOT + "/export/" + path)
    assert response.status_code == 200
    assert ".xlsx" in response.headers["Content-Disposition"]
    return load_workbook(BytesIO(response.content), **kw)


def test_numbering_receipt_precision_filters_and_inventory_sync(client):
    c = client
    preview = {k: BASE[k] for k in ("name", "purchase_date")}
    assert request(c, "POST", "/equipment/preview", preview)["codes"] == ["试验焊机-20261103"]
    one = add(c)
    request(c, "POST", "/equipment", BASE | {"expected_codes": one["codes"]}, 409)
    assert one["i8_sync"][0]["message"] == "i8接口暂未接通，已保存本地待同步"
    codes = request(c, "POST", "/equipment/preview", preview | {"quantity": 2})["codes"]
    two = add(c, quantity=2, in_rental="no")
    assert codes == two["codes"] == ["试验焊机-20261103-02", "试验焊机-20261103-03"]
    inv = two["inventory_item"]
    assert inv["unit_price"] == "100.13"
    assert inv["book_amount"] == "200.26"
    assert all(i["inventory_item_id"] == inv["id"] and Decimal(i["quantity"]) == 1 for i in two["equipment"])
    request(c, "POST", "/equipment", BASE | {"quantity": "1.5"}, 422)
    assert not two["rental_line_ids"]
    other = add(c, item_category="turnover", quantity="1.5", asset_scope="fixed_asset")
    assert len(other["equipment"]) == 1
    assert other["inventory_item"] is None
    filtered = request(c, "GET", "/equipment?item_category=equipment&asset_scope=current_asset&in_rental=no&sync_issue_only=true&keyword=焊机&project=项目甲")
    assert filtered["summary"] == dict(active_count=2, pending_sync_count=2, conflict_count=0, pending_rental_count=0)
    key = two["equipment"][0]["id"]
    changed = request(c, "PATCH", f"/equipment/{key}", {"name": "试验乙", "purchase_price": None})
    assert changed["inventory_item_id"] != inv["id"]
    detail = request(c, "GET", f"/equipment/{key}?month={MONTH}")
    assert detail["inventory_item"]["book_amount"] is None
    assert detail["equipment"]["code"] == two["codes"][0]
    with session_scope() as db:
        manual = equipment_service.save_inventory(db, dict(
            category="turnover", name="电缆", unit_price=None, book_qty=2, count_qty=1))
        assert manual.book_amount is None
        patched = equipment_service.save_inventory(db, dict(
            unit_price=Decimal("1.44"), diff_qty=-1, diff_reason="待核"), manual.id)
        assert patched.diff_amount == Decimal("-1.44")
    inventory = request(c, "GET", "/inventory?category=turnover")
    assert Decimal(inventory["count_amount"]) == Decimal("1.44")
    assert inventory["items"][0]["linked_equipment_ids"] == inventory["items"][0]["linked_equipment_codes"] == []
    linked = {row["id"]: row for row in request(c, "GET", "/inventory?category=tool")["items"]}
    assert linked[inv["id"]]["linked_equipment_ids"] == [two["equipment"][1]["id"]]
    assert linked[inv["id"]]["linked_equipment_codes"] == [two["codes"][1]]
    new_inv = linked[changed["inventory_item_id"]]
    assert (new_inv["linked_equipment_ids"], new_inv["linked_equipment_codes"]) == ([key], [two["codes"][0]])


def test_creation_uses_purchase_project_for_initial_location(client):
    with session_scope() as db:
        purchase_id = archive_project(db, "购置项目")
        override_id = archive_project(db, "其他项目")
    added = add(client, purchase_project_id=purchase_id, purchase_project_custom="购置片区", quantity=2,
                current_project_id=override_id, current_project_custom="其他片区", current_project="其他项目")
    for item in added["equipment"]:
        assert (item["current_project"], item["current_project_id"], item["current_project_custom"]) == (
            item["purchase_project"], item["purchase_project_id"], item["purchase_project_custom"]) == (
            "购置片区", purchase_id, "购置片区")
    inv, = request(client, "GET", "/inventory")["items"]
    assert inv["linked_equipment_ids"] == [item["id"] for item in added["equipment"]]
    assert inv["linked_equipment_codes"] == added["codes"]
    group, = request(client, "GET", f"/rental?month={MONTH}")["projects"]
    assert group["project_id"] == purchase_id
    assert not request(client, "GET", "/transfers")["items"]


@pytest.mark.parametrize(("category", "scope"), [
    ("equipment", "off_book"), ("equipment", "fixed_asset"),
    ("turnover", "current_asset"), ("turnover", "off_book"), ("turnover", "fixed_asset"),
])
def test_non_i8_scope_never_calls_adapter_or_queues_retry(client, category, scope, use_adapter):
    adapter = RecordingAdapter()
    use_adapter(adapter)
    created = add(client, item_category=category, asset_scope=scope, in_rental="no")
    item, = created["equipment"]
    assert item["i8_sync_status"] == created["i8_sync"][0]["status"] == "not_applicable"
    edited = request(client, "PATCH", f"/equipment/{item['id']}", {"remark": "已核对"})
    assert edited["i8_sync_status"] == "not_applicable"
    moved = request(client, "POST", "/transfers", dict(
        equipment_ids=[item["id"]], to_project="项目乙", transfer_date="2026-11-20"))
    transfer, = moved["transfers"]
    assert transfer["i8_sync_status"] == moved["i8_sync"][0]["status"] == "not_applicable"
    assert not adapter.events
    assert request(client, "GET", "/i8-sync/issues") == {"equipment": [], "transfers": []}
    request(client, "POST", "/i8-sync/retry", {"equipment_ids": [item["id"]]}, 409)
    request(client, "POST", "/i8-sync/retry", {"transfer_ids": [transfer["id"]]}, 409)


def test_leaving_i8_scope_retires_unresolved_transfers(client):
    item, = add(client, in_rental="no")["equipment"]
    key = item["id"]
    moved = request(client, "POST", "/transfers", dict(
        equipment_ids=[key], to_project="项目乙", transfer_date="2026-11-20"))
    assert moved["i8_sync"][0]["status"] == "pending"
    off_book = request(client, "PATCH", f"/equipment/{key}", {"asset_scope": "off_book"})
    assert off_book["i8_sync_status"] == "not_applicable"
    assert request(client, "GET", "/i8-sync/issues") == {"equipment": [], "transfers": []}
    current = request(client, "PATCH", f"/equipment/{key}", {"asset_scope": "current_asset"})
    assert current["i8_sync_status"] == "pending"
    assert request(client, "GET", "/i8-sync/issues")["transfers"] == []


def test_project_options_excludes_shells_and_orders_by_status_ord_and_id(client):
    with session_scope() as db:
        archived = archive_project(db, "归档", status="archived", ord=-1)
        later = archive_project(db, "在建乙", ord=10)
        first = archive_project(db, "在建甲", ord=2)
        tie = archive_project(db, "在建丙", ord=2)
        shell = archive_project(db, "小微壳", project_type="shell", warehouse_name=None)
    options = request(client, "GET", "/project-options")["items"]
    new = [row for row in options if row["id"] in {archived, later, first, tie, shell}]
    assert [row["id"] for row in new] == [first, tie, later, archived]
    assert new[0] == dict(id=first, disp="在建甲", status="active", phid="i8-在建甲", warehouse_name="测试仓-在建甲",
                          name_full="", project_type="normal", ord=2)
    add_data = BASE | {"purchase_project_id": shell}
    request(client, "POST", "/equipment", add_data, 409)


def test_project_display_and_rental_identity_across_transfer_and_scrap(client):
    with session_scope() as db:
        project_id = archive_project(db, "乌兰察布项目")
        purchase_id = archive_project(db, "南平项目")
    result = add(client, purchase_project=None, purchase_project_id=project_id,
                 purchase_project_custom="  鄂旗项目  ", quantity=2)
    first, second = result["equipment"]
    batch, = result["rental_line_ids"]
    unlinked = add(client, purchase_project=None, purchase_project_custom="宜阳仓库")["equipment"][0]
    assert (first["purchase_project"], first["purchase_project_disp"], first["purchase_project_custom"]) == (
        "鄂旗项目", "乌兰察布项目", "鄂旗项目")
    assert (first["current_project"], first["current_project_disp"], first["current_project_custom"]) == (
        "鄂旗项目", "乌兰察布项目", "鄂旗项目")
    assert (unlinked["current_project"], unlinked["current_project_id"], unlinked["current_project_disp"],
            unlinked["current_project_custom"]) == ("宜阳仓库", None, None, "宜阳仓库")
    with session_scope() as db:
        proj_a = db.get(Project, project_id)
        proj_b = db.get(Project, purchase_id)
        assert proj_a is not None
        assert proj_b is not None
        proj_a.disp = "乌兰察布储能新名"
        proj_b.disp = "南平新名"
    item = request(client, "GET", "/equipment?project=鄂旗项目")["items"][0]
    assert item["purchase_project"] == "鄂旗项目"
    assert item["current_project_disp"] == "乌兰察布储能新名"
    assert (item["inventory_name"], item["inventory_book_qty"], item["inventory_count_qty"]) == ("试验焊机", "2.0000", "2.0000")
    edited = request(client, "PATCH", f"/equipment/{first['id']}", {"purchase_project": "鄂旗项目", "remark": "核对"})
    assert edited["purchase_project_id"] == project_id
    assert edited["purchase_project_custom"] == "鄂旗项目"
    groups = {g["project_name"]: g for g in request(client, "GET", f"/rental?month={MONTH}")["projects"]}
    linked = groups["乌兰察布储能新名"]
    assert linked["project_id"] == project_id
    grouped, = linked["lines"]
    assert (grouped["id"], grouped["project_custom"], grouped["equipment_ids"]) == (
        batch, "鄂旗项目", [first["id"], second["id"]])
    assert groups["宜阳仓库"]["project_id"] is None
    request(client, "PUT", "/rental/reorder", dict(month=MONTH, project_name="乌兰察布储能新名",
            project_id=project_id, ordered_line_ids=[batch]))
    resolve(client, batch, "this_month")
    result = request(client, "POST", "/transfers", dict(equipment_ids=[first["id"]],
        expected_from_projects={first["id"]: "鄂旗项目"}, to_project_id=purchase_id,
        transfer_date="2026-11-25"))
    transfer, = result["transfers"]
    first_line, = result["rental_line_ids"]
    assert (transfer["from_project"], transfer["from_project_id"], transfer["from_project_disp"]) == (
        "鄂旗项目", project_id, "乌兰察布储能新名")
    assert (transfer["to_project"], transfer["to_project_id"]) == ("南平新名", purchase_id)
    assert resolve(client, first_line, "from_project")["project_id"] == project_id
    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    later, = request(client, "GET", "/rental?month=2026-12&project=南平新名")["projects"]
    assert later["lines"][0]["equipment_id"] == first["id"]
    assert later["project_id"] == purchase_id
    scrap, = request(client, "POST", "/scraps", dict(equipment_id=second["id"], scrap_date="2026-11-28"))["scraps"]
    assert (scrap["original_project"], scrap["original_project_id"], scrap["original_project_disp"],
            scrap["original_project_custom"]) == ("鄂旗项目", project_id, "乌兰察布储能新名", "鄂旗项目")
    with session_scope() as db:
        db.delete(db.get(Project, project_id))
    detail = request(client, "GET", f"/equipment/{second['id']}")
    assert detail["equipment"]["current_project_id"] is None
    assert detail["equipment"]["current_project"] == "鄂旗项目"
    assert detail["scrap"]["original_project_id"] is None
    assert detail["scrap"]["original_project_disp"] is None


def test_location_dictionary_rename_and_default_archive_project(client):
    with session_scope() as db:
        project_id = archive_project(db, "乌兰察布项目")
    location = request(client, "POST", "/locations", dict(name=" 鄂旗项目 ", default_project_id=project_id))
    key = location["id"]
    assert location == dict(id=key, name="鄂旗项目", default_project_id=project_id,
                           default_project_disp="乌兰察布项目", is_active=True, sort_order=0)
    other = request(client, "POST", "/locations", dict(name="临时仓", sort_order=-1))
    assert request(client, "GET", "/locations")["items"] == [other, location]
    request(client, "POST", "/locations", {"name": "鄂旗项目"}, 409)
    request(client, "POST", "/locations", {"name": "   "}, 422)
    request(client, "PATCH", f"/locations/{key}", {"default_project_id": project_id + 1}, 409)
    request(client, "PATCH", f"/locations/{key}", {"name": "临时仓"}, 409)

    created = add(client, purchase_project_id=project_id, purchase_project_custom="鄂旗项目")
    item_id = created["equipment"][0]["id"]
    line, = created["rental_line_ids"]
    transfer_to(client, item_id, "外地仓", day=12)
    transfer_to(client, item_id, None, day=15, to_project_id=project_id, to_project_custom="鄂旗项目")
    request(client, "POST", "/scraps", dict(equipment_id=item_id, scrap_date="2026-11-20"))
    renamed = request(client, "PATCH", f"/locations/{key}", dict(name="鄂旗工区", is_active=False))
    assert renamed == location | dict(name="鄂旗工区", is_active=False)
    assert request(client, "GET", "/locations")["items"] == [other]
    assert request(client, "GET", "/locations?include_inactive=true")["items"] == [other, renamed]
    detail = request(client, "GET", f"/equipment/{item_id}?month={MONTH}")
    equipment, transfers = detail["equipment"], detail["transfers"]
    for row, prefix in [(equipment, "purchase_project"), (equipment, "current_project"),
                        (next(t for t in transfers if t["from_project_id"]), "from_project"),
                        (next(t for t in transfers if t["to_project_id"]), "to_project"),
                        (detail["scrap"], "original_project")]:
        assert (row[prefix], row[f"{prefix}_custom"], row[f"{prefix}_id"]) == ("鄂旗工区", "鄂旗工区", project_id)
    rent_line, = detail["rental_lines"]
    assert (rent_line["id"], rent_line["project_name"], rent_line["project_custom"]) == (line, "乌兰察布项目", "鄂旗工区")
    pending = json.loads(rent_line["pending_meta_json"])["queue"]
    assert pending[0]["details"]["from_project"] == pending[1]["details"]["to_project"] == "鄂旗工区"
    with session_scope() as db:
        saved_line = db.get(RentalLine, line)
        assert saved_line is not None
        assert saved_line.project_name == "鄂旗工区"
        proj = db.get(Project, project_id)
        assert proj is not None
        db.delete(proj)
    cleared = request(client, "PATCH", f"/locations/{key}", {"is_active": True})
    assert cleared["default_project_id"] is None
    assert cleared["default_project_disp"] is None


def test_transfer_scrap_pending_queue_and_exports(client):
    c = client
    added = add(c, quantity=2)
    keys = [i["id"] for i in added["equipment"]]
    batch, = added["rental_line_ids"]
    assert added["codes"] == ["试验焊机-20261103-01", "试验焊机-20261103-02"]
    tr = request(c, "POST", "/transfers", dict(equipment_ids=keys, to_project="项目乙", transfer_date="2026-11-25"))
    lines = tr["rental_line_ids"]
    assert len(tr["transfers"]) == len(lines) == 2
    assert batch in lines
    assert request(c, "GET", "/inventory")["items"][0]["book_qty"] == "2.0000"
    for key, line in zip(keys, lines, strict=True):
        detail = request(c, "GET", f"/equipment/{key}?month={MONTH}")
        assert detail["equipment"]["current_project"] == "项目乙"
        assert len(detail["transfers"]) == 1
        next_action = resolve(c, line, "this_month")
        assert next_action["pending_action_type"] == "transfer_attribution"
        assert json.loads(next_action["pending_meta_json"])["suggested_side"] == "from_project"
        resolve(c, line, "from_project")
    request(c, "POST", "/scraps", dict(equipment_id=keys[0], scrap_date="2026-11-28", reason="损坏"))
    assert request(c, "GET", "/inventory")["items"][0]["book_qty"] == "1.0000"
    inventory = workbook(c, "inventory")
    cached = workbook(c, "inventory", data_only=True)["封皮"]
    assert [Decimal(str(cached[cell].value)) for cell in ("E6", "I6", "H7", "H8")] == [
        Decimal("100.13"), Decimal("100.13"), Decimal("100.13"), Decimal("0"),
    ]
    assert inventory.sheetnames == ["封皮", "流动资产盘点表", "周转材料"]
    ws = inventory.worksheets[1]
    assert ws["F5"].value == 1
    assert "ROUND(F5*E5,2)" in ws["G5"].value
    assert {ws[cell].number_format for cell in ("E5", "G5", "I5", "K5")} == {"#,##0.00"}
    assert inventory.calculation.calcMode == "auto"
    assert inventory.calculation.fullCalcOnLoad
    cover = inventory["封皮"]
    assert {str(area) for area in cover.merged_cells.ranges} == {
        "A3:K3", "A4:K4", "A5:K5", "A6:D6", "E6:H6", "I6:K6",
        "A7:G7", "H7:K7", "A8:G8", "H8:K8", "A13:C14", "D13:G14", "H13:H14", "I13:K14",
    }
    assert cover.print_area == "'封皮'!$A$3:$K$14"
    assert not cover.print_title_rows
    assert not cover.HeaderFooter
    assert (cover.page_setup.paperSize, cover.page_setup.orientation) == (9, "landscape")
    assert cover.print_options.horizontalCentered
    assert cover.print_options.verticalCentered
    assert cover.sheet_properties.pageSetUpPr.fitToPage
    assert (cover.page_setup.fitToWidth, cover.page_setup.fitToHeight, cover.page_setup.scale) == (1, 1, None)
    margins = cover.page_margins
    assert (margins.left, margins.right, margins.top, margins.bottom, margins.header, margins.footer) == (
        .6, .6, .6, .6, .3, .3)
    view = cover.sheet_view
    assert view.tabSelected
    assert view.showGridLines is False
    assert [cover.column_dimensions[col].width for col in "ABCDEFGHIJK"] == [11, 11, 12, 10, 8, 8, 8, 34, 13, 13, 8]
    for address, value, size, bold, align in (
        ("A3", "河南省安装集团有限责任公司", 24, True, "center"),
        ("A4", "第四工程公司", 20, False, "center"),
        ("A5", "2026年年中流动资产盘点表", 20, False, "center"),
        ("A6", "流动资产金额总计（原值）：", 14, False, "center"),
        ("E6", "=I6", 14, False, "center"),
        ("I6", "=H7+H8", 14, False, "center"),
        ("A7", "其     中：大型工机具：", 14, False, "right"),
        ("H7", "='流动资产盘点表'!I6", 14, False, "left"),
        ("A8", "周转材料：", 14, False, "right"),
        ("H8", "='周转材料'!I5", 14, False, "left"),
        ("A13", "单位主管：", 16, False, "center"),
        ("D13", "财务主管：", 16, False, "center"),
        ("H13", "资产主管：", 16, False, "center"),
        ("I13", "制表人：", 16, False, "center"),
    ):
        cell = cover[address]
        assert (cell.value, cell.font.name, cell.font.charset, cell.font.sz, cell.font.bold) == (
            value, "宋体", 134, size, bold)
        assert (cell.alignment.horizontal, cell.alignment.vertical) == (align, "center")
        assert not cell.alignment.wrap_text
        assert not cell.alignment.shrink_to_fit
        assert not cell.fill.patternType
        assert all(side is None or side.style is None for side in (
            cell.border.left, cell.border.right, cell.border.top, cell.border.bottom))
    assert cover["E6"].number_format == "[DBNum2][$RMB]General;[Red][DBNum2][$RMB]General"
    assert cover["I6"].number_format == r'"￥"#,##0.00" 元";[Red]"￥"\-#,##0.00" 元"'
    assert cover["H7"].number_format == cover["H8"].number_format == r'"￥"#,##0.00" 元";[Red]\("￥"#,##0.00\)" 元"'
    for sheet, last, category in ((ws, 6, "在用工具"), (inventory["周转材料"], 5, "周转材料")):
        assert (sheet.page_setup.paperSize, sheet.page_setup.orientation, sheet.page_setup.scale) == (9, "landscape", None)
        assert not sheet.sheet_properties.pageSetUpPr.fitToPage
        margins = sheet.page_margins
        assert (margins.left, margins.right, margins.top, margins.bottom, margins.header, margins.footer) == (
            .551, .591, .315, .748, .315, .315)
        assert sheet.max_column == 12
        assert sheet.print_area == f"'{sheet.title}'!$A$1:$L${last}"
        assert sheet.print_title_rows == "$1:$4"
        assert [sheet.row_dimensions[n].height for n in range(1, 5)] == [33, 20, 28.5, 42.75]
        cell = sheet["A2"]
        assert (cell.value, cell.font.name, cell.font.sz) == (f"类别：{category}", "宋体", 12)
        assert (cell.alignment.horizontal, cell.alignment.vertical) == ("left", "center")
        assert {"A1:L1", "A3:A4", "F3:G3", "H3:I3"} <= {str(cell) for cell in sheet.merged_cells.ranges}
        assert (sheet["A1"].font.name, sheet["A1"].font.sz, sheet["A3"].border.bottom.style) == ("宋体", 18, "thin")
        assert sheet[f"B{last}"].font.bold
        assert sheet[f"L{last}"].border.right.style == "thin"
        assert [sheet.column_dimensions[col].width for col in "ABCDEFGHIJKL"] == pytest.approx([
            4.64166666666667, 19.6416666666667, 14.6416666666667, 6.70833333333333, 11.6416666666667,
            7.85833333333333, 14.1416666666667, 7.64166666666667, 14.5, 6.64166666666667,
            5.64166666666667, 22.7083333333333])
    assert "SUM(G5:G5)" in ws["G6"].value
    line, = request(c, "GET", f"/equipment/{keys[0]}?month={MONTH}")["rental_lines"]
    resolve(c, line["id"], "charge_this_month")
    line_id, = request(c, "POST", "/scraps", dict(equipment_ids=[keys[1]], scrap_date="2026-11-29"))["rental_line_ids"]
    resolve(c, line_id, "stop_this_month")
    assert not request(c, "GET", "/inventory")["items"]
    assert not request(c, "GET", "/equipment")["items"]
    assert workbook(c, "inventory").worksheets[1]["B5"].value == "合计："
    assert len(request(c, "GET", "/scraps?project=项目乙&keyword=焊机")["items"]) == 2
    transfers = request(c, "GET", "/transfers?project=项目甲&sync_status=pending")["items"]
    assert all(t["rental_attribution"] == "from_project" for t in transfers)
    distribution = workbook(c, "distribution")
    assert distribution.sheetnames == ["工机具基础信息", "调拨记录", "报废记录", "周转材料", "周转材料调拨记录", "周转材料报废记录"]
    for sheet in distribution.worksheets:
        main = sheet.title in ("工机具基础信息", "周转材料")
        header = sheet["A2" if main else "A1"]
        assert (sheet.page_setup.paperSize, sheet.page_setup.orientation) == (9, "portrait")
        assert sheet.freeze_panes == ("A3" if main else "A2")
        assert (header.font.name, header.font.bold, header.fill.patternType, header.border.left.style) == (
            "宋体", True, "solid", "thin")
        assert sheet.column_dimensions["A"].width == pytest.approx(23.675)
        if main:
            assert "A1:K1" in sheet.merged_cells
            assert sheet["A1"].font.sz == 22
    assert distribution.worksheets[0]["H3"].number_format == "#,##0.00"
    assert distribution["调拨记录"]["G2"].number_format == distribution["报废记录"]["G2"].number_format == "#,##0.00"
    assert distribution.worksheets[0]["A3"].value == added["codes"][0]
    assert "COUNTIF" in distribution.worksheets[0]["I3"].value
    assert distribution["调拨记录"]["I2"].value == "项目乙"
    assert distribution["报废记录"]["J2"].value == "损坏"
    cached = workbook(c, "distribution", data_only=True)
    assert cached["工机具基础信息"]["I3"].value == "报废"
    assert cached["调拨记录"]["B2"].value == "试验焊机"
    assert not request(c, "GET", "/rental?month=2026-12")["projects"]


def test_rental_carry_reorder_custom_price_blank_and_print(client):
    c = client
    a = add(c)["rental_line_ids"][0]
    b = add(c, quantity=2)["rental_line_ids"][0]
    zero = add(c, purchase_project="零项目", purchase_price=None)["rental_line_ids"][0]
    resolve(c, a, "next_month")
    resolve(c, b, "this_month")
    resolve(c, zero, "this_month")
    request(c, "PATCH", f"/rental/lines/{zero}", dict(billing_status="blank", distribution_note="保留"))
    request(c, "PATCH", f"/rental/lines/{b}", dict(custom_unit_price=0))
    cleared = request(c, "PATCH", f"/rental/lines/{b}", dict(custom_unit_price=None))
    assert Decimal(cleared["amount"]) == Decimal("10.02")
    request(c, "PATCH", f"/rental/lines/{b}", dict(custom_unit_price="8.125"))
    request(c, "PUT", "/rental/reorder", dict(month=MONTH, project_name="项目甲", ordered_line_ids=[b]), 409)
    request(c, "PUT", "/rental/reorder", dict(month=MONTH, project_name="项目甲", ordered_line_ids=[b, a]))
    current = request(c, "GET", "/rental?month=2026-11")
    assert current["printable_project_count"] == 1
    assert Decimal(current["grand_total"]) == Decimal("16.26")
    ws = workbook(c, "rental?month=2026-11").active
    assert ws.max_column == 9
    assert ws["F3"].value == "租赁单价（元）"
    assert "ROUND(E4*F4,2)" in ws["G4"].value
    assert ws["F4"].number_format == ws["G4"].number_format == "#,##0.00"
    assert "G4:G7" in ws["G8"].value
    assert "A1:I1" in ws.merged_cells
    assert Decimal(str(workbook(c, "rental?month=2026-11", data_only=True).active["G8"].value)) == Decimal("16.26")
    assert "$A$1:$I$9" in ws.print_area
    assert "单位：零项目" in [cell.value for cell in ws["A"]]
    following = open_next(c, "2026-11", "2026-12")
    assert Decimal(following["grand_total"]) == Decimal("21.27")
    groups = {g["project_name"]: g["lines"] for g in following["projects"]}
    assert [r["billing_status"] for r in groups["项目甲"]] == ["normal", "normal"]
    assert groups["项目甲"][0]["custom_unit_price"] == "8.13"
    assert groups["零项目"][0]["distribution_note"] == "保留"
    assert groups["零项目"][0]["amount"] is None
    assert request(c, "GET", "/rental?month=2026-12&project=项目甲")["projects"][0]["lines"] == groups["项目甲"]


def test_project_monthly_skip_and_restore(client):
    c = client
    normal, blank, stopped = add(c)["rental_line_ids"] + add(c)["rental_line_ids"] + add(c)["rental_line_ids"]
    other = add(c, purchase_project="项目乙")["rental_line_ids"][0]
    resolve(c, normal, "this_month")
    resolve(c, other, "this_month")
    request(c, "PATCH", f"/rental/lines/{blank}", {"billing_status": "blank"})
    request(c, "PATCH", f"/rental/lines/{stopped}", {"billing_status": "stopped"})
    project = dict(month=MONTH, project_id=None, project_name="项目甲")

    def adjust(action):
        return request(c, "POST", "/rental/project-adjustment", project | {"action": action})["updated_count"]

    def lines(month):
        groups = request(c, "GET", f"/rental?month={month}")["projects"]
        return {g["project_name"]: [(line["billing_status"], line["amount"]) for line in g["lines"]] for g in groups}

    assert adjust("skip_month") == 1
    assert adjust("skip_month") == 0
    assert lines(MONTH) == {"项目甲": [("skip_month", None), ("blank", None), ("stopped", None)],
                            "项目乙": [("normal", "5.01")]}
    open_next(c, MONTH, "2026-12", keep_prev_draft=True)
    assert lines("2026-12")["项目甲"] == [("normal", "5.01"), ("blank", None)]
    assert adjust("restore_billing") == 1
    assert adjust("restore_billing") == 0
    assert lines(MONTH)["项目甲"] == [("normal", "5.01"), ("blank", None), ("stopped", None)]


@pytest.mark.parametrize("choice", ["from_project", "to_project"])
def test_grouped_rental_transfer_undo_and_scrap_are_per_unit(client, choice):
    source = add(client, quantity=3, custom_unit_price="8")
    destination = add(client, quantity=2, custom_unit_price="8", purchase_project="项目乙")
    source_id, = source["rental_line_ids"]
    destination_id, = destination["rental_line_ids"]
    keys = [row["id"] for row in source["equipment"]]
    destination_keys = [row["id"] for row in destination["equipment"]]
    moving, scrapping, staying = keys
    assert resolve(client, source_id, "this_month")["equipment_ids"] == keys
    resolve(client, destination_id, "this_month")
    request(client, "PATCH", f"/rental/lines/{source_id}", {"quantity": 4}, 409)

    def by_item(key, month=MONTH):
        detail = request(client, "GET", f"/equipment/{key}?month={month}")
        line, = detail["rental_lines"]
        return line

    result = request(client, "POST", "/transfers", {
        "equipment_ids": [moving], "to_project": "项目乙", "transfer_date": "2026-11-24"})
    pending, = result["rental_line_ids"]
    assert by_item(moving)["equipment_id"] == moving
    assert by_item(staying)["equipment_ids"] == keys[1:]
    resolved = resolve(client, pending, choice)
    expected = keys if choice == "from_project" else [moving, *destination_keys]
    assert resolved["id"] == (source_id if choice == "from_project" else destination_id)
    assert resolved["equipment_ids"] == expected
    assert resolved["equipment_id"] is None
    assert Decimal(resolved["amount"]) == len(expected) * 8

    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    assert by_item(moving, "2026-12")["equipment_ids"] == [moving, *destination_keys]
    request(client, "DELETE", f"/transfers/{result['transfers'][0]['id']}")
    assert by_item(moving)["equipment_ids"] == keys
    assert by_item(moving, "2026-12")["equipment_ids"] == keys
    assert by_item(destination_keys[0], "2026-12")["equipment_ids"] == destination_keys

    result = request(client, "POST", "/scraps", {"equipment_ids": keys[:2], "scrap_date": "2026-11-28"})
    charge, stop = result["rental_line_ids"]
    assert resolve(client, charge, "charge_this_month")["amount"] == "8.00"
    stopped = resolve(client, stop, "stop_this_month")
    assert stopped["equipment_ids"] == [scrapping]
    assert stopped["amount"] is None
    assert by_item(staying)["equipment_ids"] == [staying]
    assert by_item(staying)["amount"] == "8.00"
    assert by_item(moving, "2026-12")["billing_status"] == "stopped"
    open_next(client, "2026-12", "2027-01")
    assert by_item(staying, "2027-01")["equipment_ids"] == [staying]
    assert not request(client, "GET", f"/equipment/{moving}?month=2027-01")["rental_lines"]


@pytest.mark.parametrize("model", [EquipmentItem, EquipmentTransfer, EquipmentScrap])
def test_distribution_single_unit_check_allows_turnover_quantities(rollback_db, model):
    with session_scope() as db:
        equipment = EquipmentItem(code="test-tool", item_category="equipment", name="设备",
                                  purchase_project="甲", current_project="甲")
        db.add(equipment)
        db.flush()
        if model is EquipmentItem:
            row = equipment
        elif model is EquipmentTransfer:
            row = EquipmentTransfer(equipment_id=equipment.id, item_category="equipment",
                                    from_project="甲", to_project="乙")
        else:
            row = EquipmentScrap(equipment_id=equipment.id, item_category="equipment",
                                 original_project="甲", scrap_date=date(2026, 11, 20))
        db.add(row)
        db.flush()
        def flush_invalid():
            with db.begin_nested():
                row.quantity = Decimal(2)
                db.flush()

        with pytest.raises(IntegrityError) as failed:
            flush_invalid()
        assert getattr(failed.value.orig, "sqlstate", None) == "23514"
        row.item_category, row.quantity = "turnover", Decimal(10)
        db.flush()
        assert db.scalar(select(model.quantity).where(model.id == row.id)) == 10


def test_project_restore_preserves_pending_purchase_and_non_rental_lines(client):
    month = date.today().strftime("%Y-%m")
    pending, excluded, eligible = [
        add(client, purchase_date=f"{month}-03", target_month=month)["rental_line_ids"][0] for _ in range(3)
    ]
    for line_id in (excluded, eligible):
        resolve(client, line_id, "next_month")
    with session_scope() as db:
        line = db.get(RentalLine, excluded)
        assert line is not None
        assert line.equipment_id is not None
        eq = db.get(EquipmentItem, line.equipment_id)
        assert eq is not None
        eq.in_rental = "no"

    project = dict(month=month, project_id=None, project_name="项目甲", action="restore_billing")
    assert request(client, "POST", "/rental/project-adjustment", project)["updated_count"] == 1
    group, = request(client, "GET", f"/rental?month={month}")["projects"]
    assert {line["id"]: (line["billing_status"], line["pending_action_type"], line["amount"])
            for line in group["lines"]} == {
        pending: ("skip_month", "new_purchase_start", None),
        excluded: ("skip_month", "none", None),
        eligible: ("normal", "none", "5.01"),
    }


def test_project_discount_clear_preserves_legacy_amounts_without_discount(client):
    legacy, other = [add(client)["rental_line_ids"][0] for _ in range(2)]
    for line_id in (legacy, other):
        resolve(client, line_id, "this_month")
    with session_scope() as db:
        line = db.get(RentalLine, legacy)
        assert line is not None
        line.unit_price = Decimal("6.25")
        line.amount = Decimal("6.25")

    path = "/rental/project-adjustment"
    project = dict(month=MONTH, project_id=None, project_name="项目甲", action="set_discount")
    request(client, "POST", path, project, 422)
    clear = project | {"discount_rate": None}
    assert request(client, "POST", path, clear)["updated_count"] == 0
    request(client, "PATCH", f"/rental/lines/{other}", {"monthly_discount_rate": "0.8"})
    assert request(client, "POST", path, clear)["updated_count"] == 1
    group, = request(client, "GET", f"/rental?month={MONTH}")["projects"]
    assert {line["id"]: (line["unit_price"], line["amount"], line["monthly_discount_rate"])
            for line in group["lines"]} == {
        legacy: ("6.25", "6.25", None),
        other: ("5.01", "5.01", None),
    }


def test_project_discount_recalculates_export_and_stays_in_month(client):
    c = client
    a = add(c, item_category="turnover")["rental_line_ids"][0]
    b = add(c, quantity=2)["rental_line_ids"][0]
    for line_id in (a, b):
        resolve(c, line_id, "this_month")
    request(c, "PATCH", f"/rental/lines/{a}", {"quantity": "2.5"})
    request(c, "PATCH", f"/rental/lines/{b}", {"custom_unit_price": "8.13", "distribution_note": "二号区"})
    path = "/rental/project-adjustment"
    project = dict(month=MONTH, project_id=None, project_name="项目甲", action="set_discount")

    def prices(month):
        group = request(c, "GET", f"/rental?month={month}")["projects"][0]
        return [(line["custom_unit_price"], line["unit_price"], line["amount"], line["monthly_discount_rate"])
                for line in group["lines"]], group["subtotal"]

    for invalid in ("0", "1.1", "0.80001", "NaN"):
        request(c, "POST", path, project | {"discount_rate": invalid}, 422)
    request(c, "POST", path, project | {"action": "skip_month", "discount_rate": "0.8"}, 422)
    request(c, "POST", path, project | {"project_name": "其他项目", "discount_rate": None}, 409)
    original = prices(MONTH)
    assert request(c, "POST", path, project | {"discount_rate": "0.8"})["updated_count"] == 2
    assert prices(MONTH) == ([(None, "4.01", "10.03", "0.8000"), ("8.13", "6.50", "13.00", "0.8000")], "23.03")
    ws = workbook(c, f"rental?month={MONTH}", data_only=True).active
    assert [(ws[f"F{row}"].value, ws[f"G{row}"].value, ws[f"I{row}"].value) for row in (4, 5)] == [
        (4.01, 10.03, None), (6.5, 13, "二号区"),
    ]
    assert ws.max_column == 9
    assert all(cell.comment is None for row in ws.iter_rows() for cell in row)
    open_next(c, MONTH, "2026-12", keep_prev_draft=True)
    assert prices("2026-12") == original
    for rate in (None, "1"):
        request(c, "POST", path, project | {"discount_rate": "0.5"})
        assert prices("2026-12") == original
        request(c, "POST", path, project | {"discount_rate": rate})
        assert prices(MONTH) == original
    request(c, "PATCH", f"/rental/lines/{b}", {"monthly_discount_rate": "0.8"})
    assert prices("2026-12") == original
    request(c, "PATCH", f"/rental/lines/{b}", {"monthly_discount_rate": "1"})
    assert prices(MONTH) == original


def test_project_reorder_swaps_groups_and_carries_to_export(client):
    with session_scope() as db:
        project_id = archive_project(db, "项目甲")
    official = add(client, name="档案项目设备", purchase_project_id=project_id, quantity=2)["rental_line_ids"]
    added = add(client, name="自定义位置设备", purchase_project="项目甲", quantity=2)
    custom = added["rental_line_ids"]
    for line in official + custom:
        resolve(client, line, "this_month")
    order = dict(month=MONTH, projects=[dict(project_id=None, project_name="项目甲"),
                                        dict(project_id=project_id, project_name="项目甲")])
    request(client, "PUT", "/rental/reorder-projects", order | {"projects": order["projects"][:1]}, 409)
    request(client, "PUT", "/rental/reorder-projects", order | {"projects": order["projects"][:1] * 2}, 409)
    assert request(client, "PUT", "/rental/reorder-projects", order) == order
    transfer_to(client, added["equipment"][0]["id"], None, to_project_id=project_id)
    key = added["equipment"][0]["id"]
    pending, = request(client, "GET", f"/equipment/{key}?month={MONTH}")["rental_lines"]
    resolve(client, pending["id"], "from_project")
    open_next(client, MONTH, "2026-12")
    for month, ranks in ((MONTH, [[0], [1]]), ("2026-12", [[0], [1, 1]])):
        groups = request(client, "GET", f"/rental?month={month}")["projects"]
        assert [group["project_id"] for group in groups] == [None, project_id]
        assert [[line["project_sort_order"] for line in group["lines"]] for group in groups] == ranks
        sheet = workbook(client, f"rental?month={month}").active
        assert [cell.value for cell in sheet["A"]].count("单位：项目甲") == 2
        assert sheet["B4"].value == "自定义位置设备"
        assert sheet["B14"].value == "档案项目设备"


def test_rental_print_blocks_and_dynamic_row_heights(client):
    counts = (2, 4, 15, 20, 25, 29, 0, 40, 3)
    with session_scope() as db:
        db.add(RentalMonth(month=MONTH))
        db.flush()
        for group, count in enumerate(counts):
            for index in range(max(count, 1)):
                db.add(RentalLine(month=MONTH, project_name=f"项目{count}", name="样机", quantity=1,
                                  unit_price=3 if count else 0, amount=3 if count else 0,
                                  project_sort_order=group, row_sort_order=index))
    book = workbook(client, f"rental?month={MONTH}")
    ws = book.active
    cached = workbook(client, f"rental?month={MONTH}", data_only=True)
    assert ws.max_column == 9
    assert [ws.column_dimensions[get_column_letter(n)].width for n in range(1, 10)] == [
        4.375, 13.875, 10.25, 5.5, 5.375, 10.125, 11.25, 11, 13]
    assert (ws.page_setup.paperSize, ws.page_setup.orientation) == (9, "portrait")
    assert (ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, ws.sheet_properties.pageSetUpPr.fitToPage) == (1, 0, True)
    assert ws.print_options.horizontalCentered is True
    assert ws.print_options.verticalCentered is False
    assert (ws.page_margins.left, ws.page_margins.right, ws.page_margins.top, ws.page_margins.bottom) == (.5, .5, .6, .6)
    assert (ws["A1"].font.name, ws["A1"].font.sz, ws["A1"].font.bold) == ("宋体", 16, True)
    assert (ws["A2"].font.sz, ws["E2"].font.sz, ws["G2"].font.sz) == (12, 12, 12)
    assert ws["A2"].alignment.shrink_to_fit
    assert ws["E2"].alignment.shrink_to_fit
    assert {"A1:I1", "A2:D2", "E2:F2", "G2:I2"} <= {str(cell) for cell in ws.merged_cells.ranges}
    assert ws["F3"].font.bold
    assert ws["F3"].alignment.wrap_text
    assert ws["F3"].border.right.style == "thin"
    assert ws["F4"].alignment.horizontal == "right"
    assert ws["F4"].number_format == "#,##0.00"
    assert ws["B6"].value is None
    assert ws["B6"].border.bottom.style == "thin"
    first, footers = 1, []
    for count, row_height in ((2, 36), (4, 30), (15, 29), (20, 25), (25, 20), (29, 510 / 29)):
        data = first + 3
        total_row = data + max(count, 4)
        footer = total_row + 1
        assert ws[f"A{first + 1}"].value == f"单位：项目{count}"
        assert ws[f"B{data}"].font.sz == (12 if count <= 28 else 10.5)
        assert [ws.row_dimensions[n].height for n in (first, first + 1, first + 2, data, total_row, footer)] == (
            pytest.approx([21, 21, 34.5, row_height, 30, 43]))
        assert ws[f"G{footer}"].value == "制表人："
        assert ws[f"G{total_row}"].font.bold
        assert f"SUM(G{data}:G{total_row - 1})" in ws[f"G{total_row}"].value
        assert cached.active[f"G{total_row}"].value == 3 * count
        assert f"$A${first}:$I${footer}" in ws.print_area
        footers.append(footer)
        first = footer + 2
    assert [brk.id for brk in ws.row_breaks.brk] == footers
    assert ws[f"A{first + 1}"].value == "单位：项目0"
    assert f"$A${first}:" not in ws.print_area
    overflow = book["租赁长表 1"]
    assert overflow.page_setup.fitToHeight == 1
    assert "$A$1:$I$45" in overflow.print_area
    assert overflow.print_options.horizontalCentered is True
    assert overflow.print_options.verticalCentered is False
    assert (overflow["B4"].font.sz, overflow.row_dimensions[4].height) == (10.5, 15.5)
    assert cached[overflow.title]["G44"].value == 120
    assert book["租赁续表 2"]["A2"].value == "单位：项目3"
    assert cached.active[f"G{ws.max_row}"].value == 3 * sum(counts)


def transfer_to(client, key, to, day=24, **kwargs):
    transfer, = request(client, "POST", "/transfers", dict(
        equipment_ids=[key], to_project=to, transfer_date=f"{MONTH}-{day:02d}", **kwargs))["transfers"]
    return transfer["id"]


def test_delete_latest_transfer_restores_draft_attribution_and_project(client):
    with session_scope() as db:
        purchase_id = archive_project(db, "采购项目")
        next_id = archive_project(db, "调入项目")
    added = add(client, purchase_project_id=purchase_id, purchase_project_custom="购置片区")
    key = added["equipment"][0]["id"]
    line, = added["rental_line_ids"]
    resolve(client, line, "this_month")
    older = transfer_to(client, key, None, to_project_id=next_id, to_project_custom="调入片区")
    resolve(client, line, "from_project")
    latest = transfer_to(client, key, "项目丙")
    resolve(client, line, "to_project")
    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    assert request(client, "GET", "/rental?month=2026-12")["projects"][0]["project_name"] == "项目丙"
    rows = request(client, "GET", "/transfers")["items"]
    assert [(r["id"], r["is_latest_for_equipment"]) for r in rows] == [(older, False), (latest, True)]
    filtered, = request(client, "GET", "/transfers?project=购置片区")["items"]
    assert filtered["id"] == older
    assert filtered["is_latest_for_equipment"] is False
    assert request(client, "DELETE", f"/transfers/{older}", status=409)["message"] == "仅可删除该设备的最新一条调拨记录"

    assert request(client, "DELETE", f"/transfers/{latest}") == dict(
        deleted_transfer_id=latest, equipment_id=key, reverted_project="调入片区",
        reverted_project_id=next_id, reverted_project_custom="调入片区")
    detail = request(client, "GET", f"/equipment/{key}?month={MONTH}")
    assert detail["equipment"]["current_project"] == "调入片区"
    assert detail["transfers"][0]["is_latest_for_equipment"] is True
    rental_line, = detail["rental_lines"]
    assert rental_line["project_id"] == purchase_id
    assert json.loads(rental_line["pending_meta_json"])["next_transfer_id"] == older
    assert request(client, "GET", "/rental?month=2026-12")["projects"][0]["project_id"] == next_id
    distribution = workbook(client, "distribution", data_only=True)
    assert distribution["工机具基础信息"]["J3"].value == "调入片区"
    assert [row[8].value for row in distribution["调拨记录"].iter_rows(min_row=2)] == ["调入片区"]

    assert request(client, "DELETE", f"/transfers/{older}") == dict(
        deleted_transfer_id=older, equipment_id=key, reverted_project="购置片区",
        reverted_project_id=purchase_id, reverted_project_custom="购置片区")
    detail = request(client, "GET", f"/equipment/{key}?month={MONTH}")
    assert detail["equipment"]["current_project_id"] == purchase_id
    assert not detail["transfers"]
    assert detail["rental_lines"][0]["pending_meta_json"] is None
    assert request(client, "GET", "/rental?month=2026-12")["projects"][0]["project_id"] == purchase_id
    request(client, "DELETE", f"/transfers/{latest}", status=404)


def test_delete_transfer_removes_only_its_pending_rental_action(client):
    added = add(client)
    key = added["equipment"][0]["id"]
    line, = added["rental_line_ids"]
    older = transfer_to(client, key, "项目乙", day=23)
    latest = transfer_to(client, key, "项目丙")
    request(client, "DELETE", f"/transfers/{latest}")
    pending = resolve(client, line, "this_month")
    assert pending["pending_action_type"] == "transfer_attribution"
    assert json.loads(pending["pending_meta_json"])["transfer_id"] == older
    request(client, "DELETE", f"/transfers/{older}")
    draft = request(client, "GET", f"/equipment/{key}?month={MONTH}")["rental_lines"][0]
    assert draft["pending_action_type"] == "none"
    assert draft["pending_meta_json"] is None
    assert (draft["project_name"], draft["billing_status"], draft["amount"]) == ("项目甲", "normal", "5.01")


def test_latest_transfer_orders_undated_history_last(client):
    key = add(client, in_rental="no")["equipment"][0]["id"]
    dated = transfer_to(client, key, "项目乙")
    with session_scope() as db:
        imported = EquipmentTransfer(equipment_id=key, item_category="equipment", from_project="旧项目",
                                     to_project="项目甲", i8_sync_status="not_applicable")
        second = EquipmentTransfer(equipment_id=key, item_category="equipment", from_project="旧项目",
                                   to_project="项目丙", transfer_date=date(2026, 11, 16), i8_sync_status="not_applicable")
        db.add_all([imported, second])
        db.flush()
        undated, earlier = imported.id, second.id
    rows = request(client, "GET", "/transfers")["items"]
    assert [(r["id"], r["is_latest_for_equipment"]) for r in rows] == [
        (dated, True), (undated, False), (earlier, False)]
    assert request(client, "DELETE", f"/transfers/{dated}")["reverted_project"] == "项目甲"


@pytest.mark.parametrize(("guard", "message"), [
    ("synced", "该调拨已同步 i8，暂不支持直接删除，请先核对 i8 单据"),
    ("awaiting_readback", "该调拨的 i8 保存结果待核对，暂不支持直接删除"),
    ("scrapped", "设备已报废，不能删除历史调拨记录"),
])
def test_delete_transfer_conflicts_leave_ledger_intact(client, guard, message):
    added = add(client)
    key = added["equipment"][0]["id"]
    line, = added["rental_line_ids"]
    resolve(client, line, "this_month")
    transfer = transfer_to(client, key, "项目乙")
    resolve(client, line, "to_project")
    if guard == "scrapped":
        request(client, "POST", "/scraps", dict(equipment_id=key, scrap_date=f"{MONTH}-28"))
    else:
        with session_scope() as db:
            row = db.get(EquipmentTransfer, transfer)
            assert row is not None
            if guard == "synced":
                row.i8_sync_status = "synced"
            else:
                row.i8_sync_status = "failed"
                row.i8_conflict_json = '{"awaiting_readback": true}'
    before = request(client, "GET", f"/equipment/{key}?month={MONTH}")
    assert request(client, "DELETE", f"/transfers/{transfer}", status=409)["message"] == message
    assert request(client, "GET", f"/equipment/{key}?month={MONTH}") == before


def test_adapter_conflict_retry_and_batch_rollback(client, use_adapter):
    c = client

    class Fake:
        project = None

        def __init__(self):
            self.writes = []
        def snapshot(self, code):
            return {"current_project": self.project} if self.project else None
        def save_equipment(self, data):
            self.writes.append(data["purchase_date"])
            self.project = data["current_project"]
        def transfer(self, code, expected_project, to_project):
            assert self.project == expected_project
            self.writes.append(to_project)
            self.project = to_project

    adapter = Fake()
    use_adapter(adapter)
    key = add(c, in_rental="no")["equipment"][0]["id"]
    sync(c, equipment=key)
    assert adapter.writes == ["2026-11-03"]
    adapter.project = "其他"
    req = dict(equipment_ids=[key, 999999], to_project="项目乙", transfer_date="2026-11-24")
    request(c, "POST", "/transfers", req, 404)
    assert request(c, "GET", f"/equipment/{key}")["equipment"]["current_project"] == "项目甲"
    result = request(c, "POST", "/transfers", req | {"equipment_ids": [key]})
    sync(c, transfer=result["transfers"][0]["id"])
    tr, = request(c, "GET", "/transfers")["items"]
    assert tr["i8_sync_status"] == "conflict"
    assert adapter.writes == ["2026-11-03"]
    assert request(c, "GET", "/equipment?sync_issue_only=true")["summary"]["conflict_count"] == 1
    assert json.loads(tr["i8_conflict_json"])["snapshot"]["current_project"] == "其他"
    assert request(c, "GET", "/i8-sync/issues")["transfers"][0]["id"] == tr["id"]
    adapter.project = "项目甲"
    assert request(c, "POST", "/i8-sync/retry", {"transfer_ids": [tr["id"]]})["transfers"][0]["status"] == "synced"
    assert request(c, "GET", "/i8-sync/issues") == {"equipment": [], "transfers": []}


def test_early_month_view_and_transfer_across_months(client):
    c = client
    assert request(c, "GET", "/rental?month=2026-12")["projects"] == []
    item = add(c)
    key = item["equipment"][0]["id"]
    line = item["rental_line_ids"][0]
    resolve(c, line, "next_month")
    tr = request(c, "POST", "/transfers", dict(equipment_ids=[key], to_project="项目乙", transfer_date="2026-11-24"))
    assert tr["rental_line_ids"] == [line]
    detail = request(c, "GET", f"/equipment/{key}?month=2026-11")
    assert json.loads(detail["rental_lines"][0]["pending_meta_json"])["suggested_side"] == "to_project"
    resolve(c, line, "from_project")
    carried = open_next(c, "2026-11", "2026-12")["projects"]
    assert len(carried) == 1
    assert carried[0]["project_name"] == "项目乙"
    assert Decimal(carried[0]["subtotal"]) == Decimal("5.01")


def test_migration_round_trip_in_isolated_schema(rollback_db):
    filename = Path(__file__).resolve().parents[1] / "alembic/versions/equip261123_equipment_ledger.py"
    revision = runpy.run_path(str(filename))
    baseline = runpy.run_path(str(filename.with_name("equipbase261123_historical_transfers.py")))
    project_links = runpy.run_path(str(filename.with_name("equipproj261124_project_links.py")))
    locations = runpy.run_path(str(filename.with_name("equiploc261125_locations.py")))
    counts = runpy.run_path(str(filename.with_name("equipcount261126_nullable_count.py")))
    money = runpy.run_path(str(filename.with_name("equipmoney261126_cents.py")))
    schema = rollback_db.exec_driver_sql("select current_schema()").scalar_one()
    assert schema.startswith("backend_verify_")

    def tables():
        return set(inspect(rollback_db).get_table_names(schema=schema))

    initial = tables()
    members_revision = runpy.run_path(str(filename.with_name("rentalmembers261206.py")))
    with Operations.context(MigrationContext.configure(rollback_db)):
        assert "m16_locations" in initial
        members_revision["downgrade"]()
        money["downgrade"]()
        counts["downgrade"]()
        locations["downgrade"]()
        assert "m16_locations" not in tables()
        project_links["downgrade"]()
        columns = inspect(rollback_db).get_columns("m16_equipment_items", schema=schema)
        assert "current_project_id" not in {column["name"] for column in columns}
        baseline["downgrade"]()
        revision["downgrade"]()
        assert tables() == {name for name in initial if not name.startswith("m16_")}
        revision["upgrade"]()
        baseline["upgrade"]()
        project_links["upgrade"]()
        locations["upgrade"]()
        counts["upgrade"]()
        money["upgrade"]()
        members_revision["upgrade"]()
    assert tables() == initial


def test_equipment_money_migration_recalculates_formulas_and_preserves_source_values(rollback_db):
    revision = Path(__file__).resolve().parents[1] / "alembic/versions/equipmoney261126_cents.py"
    money = runpy.run_path(str(revision))
    db = rollback_db
    with Operations.context(MigrationContext.configure(db)):
        money["downgrade"]()
        db.exec_driver_sql("""
            INSERT INTO m16_inventory_items
                (category, name, unit_price, book_qty, book_amount, count_qty, count_amount, diff_qty,
                 diff_amount, created_by, updated_by)
            VALUES ('tool', 'formula', 1.235, 3.5000, 4.3225, 2.5, 3.0875, -1, -1.235, 'test', 'test'),
                   ('tool', 'source', 1.235, 2, 1.775, NULL, NULL, NULL, NULL, 'test', 'test')
        """)
        db.exec_driver_sql("INSERT INTO m16_rental_months (month) VALUES ('2026-11')")
        db.exec_driver_sql("""
            INSERT INTO m16_rental_lines
                (month, name, project_name, original_value, custom_unit_price, unit_price, quantity, amount, billing_status)
            VALUES ('2026-11', 'default', 'test', 100.095, NULL, 5.0048, 2, 10.0096, 'normal'),
                   ('2026-11', 'custom', 'test', NULL, 1.235, 1.235, 3, 3.705, 'normal'),
                   ('2026-11', 'blank', 'test', NULL, 0, 0, 1, NULL, 'blank')
        """)
        money["upgrade"]()
    inventory = db.exec_driver_sql("""
        SELECT name, unit_price, book_qty, book_amount, count_amount, diff_amount
        FROM m16_inventory_items ORDER BY name
    """).all()
    assert inventory == [
        ("formula", Decimal("1.24"), Decimal("3.5000"), Decimal("4.34"), Decimal("3.10"), Decimal("-1.24")),
        ("source", Decimal("1.24"), Decimal("2.0000"), Decimal("1.78"), None, None),
    ]
    rental_values = db.exec_driver_sql("""
        SELECT name, original_value, custom_unit_price, unit_price, amount FROM m16_rental_lines ORDER BY name
    """).all()
    assert rental_values == [
        ("blank", None, Decimal("0.00"), Decimal("0.00"), None),
        ("custom", None, Decimal("1.24"), Decimal("1.24"), Decimal("3.72")),
        ("default", Decimal("100.10"), None, Decimal("5.01"), Decimal("10.02")),
    ]

def test_rental_members_migration_preserves_legacy_rows_and_backfills_links(rollback_db):
    revision = Path(__file__).resolve().parents[1] / "alembic/versions/rentalmembers261206.py"
    migration = runpy.run_path(str(revision))
    db = rollback_db
    with Operations.context(MigrationContext.configure(db)):
        migration["downgrade"]()
        db.exec_driver_sql("INSERT INTO m16_rental_months (month) VALUES ('2026-11'), ('2026-12')")
        equipment_id = db.exec_driver_sql("""
            INSERT INTO m16_equipment_items (code, item_category, name, purchase_project, current_project,
                                             created_by, updated_by, quantity)
            VALUES ('旧补录', 'equipment', '焊机', '甲', '甲', 'test', 'test', 2) RETURNING id
        """).scalar_one()
        line_id = db.exec_driver_sql("""
            INSERT INTO m16_rental_lines (month, project_name, name, equipment_id, quantity, unit_price, amount)
            VALUES ('2026-11', '甲', '焊机', %s, 2, 10, 20) RETURNING id
        """, (equipment_id,)).scalar_one()
        before = db.exec_driver_sql("TABLE m16_rental_lines").all()
        migration["upgrade"]()
        assert db.exec_driver_sql("TABLE m16_rental_lines").all() == before
        assert db.exec_driver_sql("""
            SELECT rental_line_id, month, equipment_id FROM m16_rental_line_equipments
        """).all() == [(line_id, "2026-11", equipment_id)]
        assert db.exec_driver_sql("""
            SELECT convalidated FROM pg_constraint
            WHERE conrelid = 'm16_equipment_items'::regclass AND conname = 'ck_m16_equipment_items_equipment_qty'
        """).scalar_one() is False
        migration["downgrade"]()
        assert db.exec_driver_sql("TABLE m16_rental_lines").all() == before
        migration["upgrade"]()


class RecordingAdapter:
    def __init__(self):
        self.projects = {}
        self.events = []

    def snapshot(self, code):
        return {"current_project": self.projects[code]} if code in self.projects else None

    def save_equipment(self, data):
        with session_scope() as db:
            item = db.get(EquipmentItem, data["id"])
            assert item is not None
            assert item.i8_sync_status == "pending"
        self.projects[data["code"]] = data["current_project"]
        self.events.append(("create", data["current_project"]))

    def transfer(self, code, expected_project, to_project):
        with session_scope() as db:
            pending = db.scalar(select(EquipmentTransfer).join(EquipmentItem).where(
                EquipmentItem.code == code, EquipmentTransfer.to_project == to_project))
            assert pending is not None
            assert pending.i8_sync_status == "pending"
        assert self.projects[code] == expected_project
        self.projects[code] = to_project
        self.events.append(("transfer", expected_project, to_project))


@pytest.mark.parametrize("operation", ["create", "transfer"])
def test_local_commit_failure_never_writes_i8(client, operation, use_adapter):
    adapter = RecordingAdapter()
    use_adapter(adapter)
    ids = [row["id"] for row in add(client, quantity=2, in_rental="no")["equipment"]]
    adapter.events.clear()

    def reject_commit(db):
        raise RuntimeError("simulated local commit failure")

    event.listen(Session, "before_commit", reject_commit)
    try:
        def run_op():
            if operation == "create":
                add(client, quantity=2, in_rental="no")
            else:
                request(client, "POST", "/transfers", dict(equipment_ids=ids, transfer_date="2026-11-05", to_project="乙"))

        with pytest.raises(RuntimeError, match="simulated local commit failure"):
            run_op()
    finally:
        event.remove(Session, "before_commit", reject_commit)
    assert adapter.events == []
    assert [r["id"] for r in request(client, "GET", "/equipment")["items"]] == ids
    assert request(client, "GET", "/transfers")["items"] == []


@pytest.mark.parametrize("retry_by", ["equipment_ids", "transfer_ids"])
def test_offline_creation_replayed_before_transfers(client, retry_by, use_adapter):
    key = add(client, in_rental="no")["equipment"][0]["id"]
    transfer_ids = []
    for target in ["项目乙", "项目丙"]:
        row = request(client, "POST", "/transfers", dict(equipment_ids=[key], transfer_date="2026-11-10",
                                                        to_project=target))["transfers"][0]
        transfer_ids.append(row["id"])
    adapter = RecordingAdapter()
    use_adapter(adapter)
    result = request(client, "POST", "/i8-sync/retry", {retry_by: [key if retry_by == "equipment_ids" else transfer_ids[-1]]})
    assert adapter.events == [("create", "项目甲"), ("transfer", "项目甲", "项目乙"), ("transfer", "项目乙", "项目丙")]
    assert [r["id"] for r in result["transfers"]] == transfer_ids
    assert request(client, "GET", "/i8-sync/issues") == {"equipment": [], "transfers": []}


def test_transfer_rejects_stale_origin_and_backdated_changes(client):
    key = add(client, in_rental="no")["equipment"][0]["id"]
    data = dict(equipment_ids=[key], expected_from_projects={key: "项目甲"}, to_project="乙", transfer_date="2026-11-11")
    request(client, "POST", "/transfers", data)
    request(client, "POST", "/transfers", data | {"to_project": "丙"}, 409)
    request(client, "POST", "/transfers", data | dict(to_project="丙", expected_from_projects={key: "乙"},
                                                      transfer_date="2026-11-10"), 409)
    detail = request(client, "GET", f"/equipment/{key}")
    assert detail["equipment"]["current_project"] == "乙"
    assert len(detail["transfers"]) == 1


@pytest.mark.parametrize(("count", "remaining"), [(0, 0), (3, 2)])
def test_scrap_handles_inventory_discrepancy(client, count, remaining):
    created = add(client, in_rental="no", purchase_price="10")
    key = created["equipment"][0]["id"]
    with session_scope() as db:
        equipment_service.save_inventory(db, {"count_qty": count}, created['inventory_item']['id'])
    request(client, "POST", "/scraps", dict(equipment_id=key, scrap_date="2026-11-23"))
    row = request(client, "GET", f"/equipment/{key}")["inventory_item"]
    assert [Decimal(row[k]) for k in ("book_qty", "count_qty", "diff_qty")] == [0, remaining, remaining]
    assert [Decimal(row[k]) for k in ("book_amount", "count_amount", "diff_amount")] == [0, 10*remaining, 10*remaining]
    assert row["is_active"] == bool(remaining)


def mark_legacy_confirmed(*months):
    with session_scope() as db:
        for row in db.scalars(select(RentalMonth).where(RentalMonth.month.in_(months))):
            row.status = "confirmed"


def test_confirmed_months_are_locked_until_explicitly_unlocked(client):
    added = add(client)
    equipment_id = added["equipment"][0]["id"]
    line, = added["rental_line_ids"]
    later = "2026-12"
    resolve(client, line, "this_month")
    open_next(client, MONTH, later)
    request(client, "POST", f"/rental/{later}/confirm")

    # Confirmed months reject direct mutations until explicitly unlocked.
    request(client, "PATCH", f"/rental/lines/{line}", {"custom_unit_price": 7}, 409)
    request(client, "PUT", "/rental/reorder", dict(month=MONTH, project_name="项目甲", ordered_line_ids=[line]), 409)
    request(client, "PUT", "/rental/reorder-projects", dict(month=MONTH, projects=[
        dict(project_id=None, project_name="项目甲")]), 409)

    # Explicitly unlock both months to apply edits, then lock them back.
    request(client, "POST", f"/rental/{MONTH}/unconfirm")
    request(client, "POST", f"/rental/{later}/unconfirm")
    request(client, "PATCH", f"/rental/lines/{line}", {"quantity": 2}, 409)
    assert Decimal(request(client, "PATCH", f"/rental/lines/{line}", {"custom_unit_price": 7})["unit_price"]) == 7
    request(client, "PUT", "/rental/reorder", dict(month=MONTH, project_name="项目甲", ordered_line_ids=[line]))
    request(client, "PUT", "/rental/reorder-projects", dict(month=MONTH, projects=[
        dict(project_id=None, project_name="项目甲")]))
    transfer = transfer_to(client, equipment_id, "项目乙")
    resolve(client, line, "to_project")
    assert request(client, "GET", f"/rental?month={later}")["projects"][0]["project_name"] == "项目乙"
    request(client, "DELETE", f"/transfers/{transfer}")
    reopened = request(client, "GET", f"/rental?month={later}")
    assert reopened["status"] == "draft"
    assert reopened["projects"][0]["project_name"] == "项目甲"
    request(client, "PATCH", f"/rental/lines/{line}", {"billing_status": "stopped"})
    assert request(client, "GET", f"/rental?month={later}")["projects"][0]["lines"][0]["billing_status"] == "stopped"


def test_turnover_category_export_and_stop_existing_draft(client):
    line = add(client, item_category="turnover")["rental_line_ids"][0]
    equipment_line = add(client, purchase_project="项目乙")["rental_line_ids"][0]
    with session_scope() as db:
        turn_line = db.get(RentalLine, line)
        eq_line = db.get(RentalLine, equipment_line)
        assert turn_line is not None
        assert eq_line is not None
        turn_line.category_label = "设备"
        eq_line.category_label = "周转材料"
    request(client, "PATCH", f"/rental/lines/{line}", {"category_label": "大型工机具"}, 422)
    assert resolve(client, line, "this_month")["category_label"] == "周转材料"
    assert resolve(client, equipment_line, "this_month")["category_label"] == "大型工机具"
    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    later = "/rental?month=2026-12"
    assert request(client, "GET", later)["projects"][0]["lines"][0]["category_label"] == "周转材料"
    assert workbook(client, later[1:]).active["H4"].value == "周转材料"
    request(client, "PATCH", f"/rental/lines/{line}", {"billing_status": "stopped"})
    stopped = request(client, "GET", later)["projects"][0]["lines"][0]
    assert stopped["billing_status"] == "stopped"
    assert stopped["amount"] is None


def test_remove_rental_flag_stops_from_current_month(client):
    today = date.today().replace(day=1)
    prior = (today - timedelta(days=1)).strftime("%Y-%m")
    current = today.strftime("%Y-%m")
    following = (today + timedelta(days=32)).strftime("%Y-%m")
    created = add(client, purchase_date=f"{prior}-03", target_month=prior)
    resolve(client, created["rental_line_ids"][0], "this_month")
    open_next(client, prior, current)
    open_next(client, current, following, keep_prev_draft=True)
    mark_legacy_confirmed(prior, current, following)
    # Confirmed months block disabling in_rental until unlocked.
    request(client, "PATCH", f"/equipment/{created['equipment'][0]['id']}", {"in_rental": "no"}, 409)
    request(client, "POST", f"/rental/{current}/unconfirm")
    request(client, "POST", f"/rental/{following}/unconfirm")
    request(client, "PATCH", f"/equipment/{created['equipment'][0]['id']}", {"in_rental": "no"})
    for month in (current, following):
        row = request(client, "GET", f"/rental?month={month}")["projects"][0]["lines"][0]
        assert row["billing_status"] == "stopped"
        assert row["amount"] is None
    assert request(client, "GET", f"/rental?month={prior}")["projects"][0]["lines"][0]["billing_status"] == "normal"

def test_adapter_runs_after_session_closes(client, use_adapter):
    active_sessions = set()
    observed = []

    def opened(db, transaction):
        if transaction.parent is None:
            active_sessions.add(db)

    def closed(db, transaction):
        if transaction.parent is None:
            active_sessions.discard(db)

    class Probe(RecordingAdapter):
        def snapshot(self, code):
            observed.append(len(active_sessions))
            return super().snapshot(code)

    adapter = Probe()
    use_adapter(adapter)
    event.listen(Session, "after_transaction_create", opened)
    event.listen(Session, "after_transaction_end", closed)
    try:
        key = add(client, in_rental="no")["equipment"][0]["id"]
        request(client, "POST", "/transfers", dict(equipment_ids=[key], transfer_date="2026-11-05", to_project="乙"))
        sync(client, equipment=key)
    finally:
        event.remove(Session, "after_transaction_create", opened)
        event.remove(Session, "after_transaction_end", closed)
    assert adapter.events == [("create", "项目甲"), ("transfer", "项目甲", "乙")]
    assert observed == [0, 0, 0, 0]


LIST_PATH = "/sup/customServer/getList"
SAVE_PATH = "/sup/customServer/save"
TEST_CODE = "样机-20261103"


def equipment_row(project="项目甲", project_id="P1"):
    return {"phid": "E1", "u_device_code": TEST_CODE, "bill_name": "样机", "phid_pc": project_id,
            "phid_pc_EXName": project, "u_indata": "2026-11-03 00:00:00", "u_yz": "0.0000",
            "ng_record_ver": 2, "u_msunit": "U1", "u_msunit_EXName": "台",
            "phid_org": "3700000000000014", "u_use_org": "3700000000000014"}


def page(*rows):
    return {"data": list(rows), "total": len(rows)}


def custom_adapter(*responses, project_names=None):
    transport = Mock(spec=["post_json", "get_json"])
    forms = Mock(side_effect=responses)
    transport.post_json.side_effect = lambda path, **kw: (
        workflow_reply(path, "B1") if path in (equipment_relay.START_FLOW, equipment_relay.SUBMIT) else forms(path, **kw)
    )
    transport.get_json.side_effect = lambda path, **kw: workflow_reply(path, "B1")
    adapter = I8CustomFormEquipmentAdapter(
        transport, project_ids={"项目甲": "P1", "项目乙": "P2"},
        project_names=project_names, transfer_operator=("I8-P1", "测试录入人"),
    )
    return adapter, forms


def save_receipt(phid):
    return {"status": "success", "msg": None, "data": phid, "total": None}


def transfer_bill(approved=False):
    return {"phid": "B1", "bill_no": "20261124-0001", "phid_pc": "P1",
            "phid_org": "3700000000000014", "app_status": 1 if approved else 0, "wf_flag": 2 if approved else 0}


def workflow_reply(path, phid):
    if path == equipment_relay.START_FLOW:
        return {"status": "success", "data": [
            {"id": phid, "passFlag": "1", "isContinue": "0", "impSchemeId": equipment_relay.SCHEME},
        ]}
    if path == equipment_relay.FLOW_INFO:
        return {"success": True, "data": {"hasRuningFlow": False, "pdlist": [
            {"id": equipment_relay.PROCESS, "mincommentlen": "0", "mustsignature": "false"},
        ]}}
    if path == equipment_relay.DYNAMIC_INFO:
        return {"success": True, "data": {"dynamicInfo": {"simplyData": {"nextTrans": [
            {"id": "ext-gen3164", "sourceId": "ext-gen1795", "destinationId": "ext-gen2225"},
        ]}}}}
    assert path == equipment_relay.SUBMIT
    return {"success": True, "data": {"procInstFinished": True}}


@pytest.fixture
def cached_i8(client, monkeypatch):
    settings = Settings(
        _env_file=None, i8_base_url="https://equipment-i8.invalid", i8_user="shared-fallback",
        m16_i8_sync_enabled=True, m16_i8_sync_project_ids={"项目乙": "P2"},
        m16_i8_sync_unit_ids={"台": "U1"},
        m16_i8_sync_operators={"bound-i8": ("3700000000001823", "测试录入人")},
    )
    monkeypatch.setattr(equipment_api, "get_settings", lambda: settings)
    monkeypatch.setattr(equipment_api, "i8_base_of", lambda settings: settings.i8_base_url)
    monkeypatch.setattr(browser_relay, "get_settings", lambda: settings)
    monkeypatch.setattr(browser_relay, "i8_base_of", lambda settings: settings.i8_base_url)
    monkeypatch.setattr(browser_session, "get_settings", lambda: settings)
    monkeypatch.setattr(browser_session, "i8_base_of", lambda settings: settings.i8_base_url)
    cache = Mock(return_value="session=mock-equipment")
    login = Mock(side_effect=AssertionError("device sync must never log in"))
    transport = Mock(side_effect=AssertionError("unexpected i8 request"))
    monkeypatch.setattr(i8_http.cookie_store, "load", cache)
    monkeypatch.setattr(i8_http, "http_login", login)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _self, request: transport(request))
    yield settings, cache, transport
    login.assert_not_called()


@pytest.mark.parametrize(("enabled", "bound", "has_cookie", "cache_reads"), [
    (False, True, True, 0),
    (True, False, True, 0),
    (True, True, False, 1),
])
def test_equipment_factory_keeps_local_save_pending_without_usable_session(
    client, cached_i8, enabled, bound, has_cookie, cache_reads,
):
    settings, cache, transport = cached_i8
    settings.m16_i8_sync_enabled = enabled
    if not has_cookie:
        cache.return_value = None
    with session_scope() as db:
        db.add(UserAccount(account="equipment-test", i8_user="bound-i8" if bound else ""))
    item, = add(client, in_rental="no")["equipment"]
    assert item["i8_sync_status"] == "pending"
    cache.assert_not_called()
    assert sync(client, equipment=item["id"], query="?session_mode=http")["equipment"][0]["status"] == "pending"
    assert cache.call_count == cache_reads
    transport.assert_not_called()


def test_equipment_factory_uses_own_cached_http_session_and_i8_mappings(client, cached_i8):
    _, cache, transport = cached_i8
    with session_scope() as db:
        db.add(UserAccount(account="equipment-test", i8_user="bound-i8"))
        origin = archive_project(db, "项目甲", phid="P1")

    remote_row = equipment_row()
    sent = {}

    def send(request):
        assert request.url.host == "equipment-i8.invalid"
        assert request.headers["Cookie"] == "session=mock-equipment"
        if request.url.path in equipment_relay.EQUIPMENT_PATHS - {SAVE_PATH}:
            return httpx.Response(200, json=workflow_reply(request.url.path, "B1"))
        form = parse_qs(request.content.decode("utf-8"))
        business = form["customBusCode"][0]
        if request.url.path == SAVE_PATH:
            assert business not in sent
            sent[business] = json.loads(form["data"][0])
            if business == "sbzx":
                remote_row["u_device_code"] = sent[business]["p_form_sbzx_m"]["form"]["newRow"]["u_device_code"]
                return httpx.Response(200, json=save_receipt("E1"))
            return httpx.Response(200, json=save_receipt("B1"))
        assert request.url.path == LIST_PATH
        if business == "ldzcdb":
            return httpx.Response(200, json=page(transfer_bill()))
        return httpx.Response(200, json=page(remote_row) if "sbzx" in sent else page())

    transport.side_effect = send
    item, = add(client, name="样机", purchase_price=0, purchase_project=None,
                purchase_project_id=origin, unit="台", in_rental="no")["equipment"]
    assert item["i8_sync_status"] == "pending"
    assert sync(client, equipment=item["id"], query="?session_mode=http")["equipment"][0]["status"] == "synced"
    transfer, = request(client, "POST", "/transfers", dict(
        equipment_ids=[item["id"]], to_project="项目乙", transfer_date="2026-11-24",
    ))["transfers"]
    assert sync(client, transfer=transfer["id"], query="?session_mode=http")["transfers"][0]["status"] == "pending"
    transfer, = request(client, "GET", "/transfers")["items"]
    assert json.loads(transfer["i8_conflict_json"])["bill_no"] == "20261124-0001"
    create = sent["sbzx"]["p_form_sbzx_m"]["form"]["newRow"]
    assert (create["phid_pc"], create["u_msunit"]) == ("P1", "U1")
    move = sent["ldzcdb"]
    header = move["p_form_ldzcdb_m"]["form"]["newRow"]
    assert (header["phid_fill_psn"], header["phid_fill_psn_EXName"]) == ("3700000000001823", "测试录入人")
    assert move["p_form_ldzcdb_d"]["table"]["newRow"][0]["row"]["u_inproj"] == "P2"
    assert [entry.args for entry in cache.call_args_list] == [
        ("bound-i8", "https://equipment-i8.invalid"),
        ("bound-i8", "https://equipment-i8.invalid"),
    ]


@pytest.mark.parametrize("response", [
    httpx.Response(200, json={"Success": False, "Msg": "No SessionInfo found"}),
    httpx.Response(307, headers={"Location": "https://other-i8.invalid"}),
])
def test_equipment_factory_leaves_expired_session_pending(client, cached_i8, response):
    _, _, transport = cached_i8
    with session_scope() as db:
        db.add(UserAccount(account="equipment-test", i8_user="bound-i8"))
    transport.side_effect = None
    transport.return_value = response
    item, = add(client, in_rental="no")["equipment"]
    receipt, = sync(client, equipment=item["id"], query="?session_mode=http")["equipment"]
    assert receipt["status"] == "pending"
    assert "会话已失效" in receipt["message"]
    assert [entry.args[0].url.path for entry in transport.call_args_list] == [LIST_PATH]


def test_equipment_browser_disconnected_keeps_local_save(client, cached_i8):
    _, cache, direct = cached_i8
    with session_scope() as db:
        db.add(UserAccount(account="equipment-test", i8_user="bound-i8"))
    item, = add(client, in_rental="no")["equipment"]
    error = request(client, "POST", "/i8-sync/retry?device_id=disconnected", {"equipment_ids": [item["id"]]}, 400)
    assert error["code"] == "i8_browser_relay_unavailable"
    assert request(client, "GET", f"/equipment/{item['id']}")["i8_sync"]["status"] == "pending"
    cache.assert_not_called()
    direct.assert_not_called()


@pytest.mark.parametrize("lost_receipt", [False, True])
def test_equipment_browser_sync_saves_submits_and_verifies(client, cached_i8, monkeypatch, lost_receipt):
    settings, cache, direct = cached_i8
    cache.return_value = None
    store = browser_broker.BrowserBroker()
    monkeypatch.setattr(browser_broker, "broker", lambda: store)
    owner, device = "equipment-test", "equipment-browser"
    connection = store.connect(owner, device, settings.i8_base_url)
    source, target, asset, bill = ("370000000000000" + str(i) for i in range(1, 5))
    settings.m16_i8_sync_project_ids = {"项目甲": source, "项目乙": target}
    with session_scope() as db:
        db.add(UserAccount(account=owner, i8_user="bound-i8"))
    item, = add(client, name="样机", purchase_price=0, unit="台", in_rental="no")["equipment"]
    transfer_id = transfer_to(client, item["id"], "项目乙")
    remote_asset = None
    approved = False
    paths = []

    def browser_reply(pending):
        nonlocal remote_asset, approved
        assert store.take_pending(owner, device, timeout=0) is pending
        assert pending.generation == connection.generation
        assert "cookie" not in pending.headers
        assert "authorization" not in pending.headers
        path = urlsplit(pending.url).path
        paths.append(path)
        form = parse_qs(pending.body.decode()) if path in (LIST_PATH, SAVE_PATH, equipment_relay.SUBMIT) else {}
        failure = None
        if path == LIST_PATH and form["customBusCode"] == ["sbzx"]:
            reply = page(remote_asset) if remote_asset else page()
        elif path == LIST_PATH:
            assert form["customBusCode"] == ["ldzcdb"]
            assert approved
            reply = page(transfer_bill(approved=True) | {"phid": bill, "phid_pc": source})
        elif path == SAVE_PATH and form["customBusCode"] == ["sbzx"]:
            saved = json.loads(form["data"][0])["p_form_sbzx_m"]["form"]["newRow"]
            remote_asset = saved | {"phid": asset, "phid_pc_EXName": "项目甲"}
            reply = save_receipt(asset)
        elif path == SAVE_PATH:
            assert form["customBusCode"] == ["ldzcdb"]
            reply = save_receipt(bill)
        elif path == equipment_relay.SUBMIT:
            with session_scope() as db:
                tr_row = db.get(EquipmentTransfer, transfer_id)
                assert tr_row is not None
                assert tr_row.i8_conflict_json is not None
                intent = json.loads(tr_row.i8_conflict_json)
            assert intent["bill_phid"] == bill
            assert intent["workflow_phase"] == "submitting"
            payload = json.loads(form["data"][0])
            assert payload["bizphid"] == bill
            assert payload["dynamicNode"] == [{"sourceId": "ext-gen1795", "transitionId": "ext-gen3164",
                                               "destActId": "ext-gen2225"}]
            assert payload["candidateUsersMap"] == {"ext-gen2225": ["3700000000000715"]}
            approved = True
            assert remote_asset is not None
            remote_asset.update(phid_pc=target, phid_pc_EXName="项目乙")
            failure = "network" if lost_receipt else None
            reply = workflow_reply(path, bill)
        else:
            reply = workflow_reply(path, bill)
        body = json.dumps(reply).encode() if not failure else b""
        assert store.complete(owner, device, pending.ticket, status=599 if failure else 200,
                              headers={"content-type": "application/json"}, body=body,
                              declared_length=len(body), relay_failure=failure, generation=pending.generation)
        return pending

    monkeypatch.setattr(store, "wait", browser_reply)
    assert paths == []
    query = "?device_id=" + device
    receipt = sync(client, transfer=transfer_id, query=query)
    if lost_receipt:
        assert receipt["transfers"][0]["status"] == "failed", (receipt, paths)
        assert paths[-1] == equipment_relay.SUBMIT
        receipt = sync(client, transfer=transfer_id, query=query)
    assert receipt["transfers"][0]["status"] == "synced", (receipt, paths)
    assert paths == [LIST_PATH, SAVE_PATH, LIST_PATH, LIST_PATH, SAVE_PATH,
                     equipment_relay.START_FLOW, equipment_relay.FLOW_INFO, equipment_relay.DYNAMIC_INFO,
                     equipment_relay.SUBMIT, LIST_PATH, LIST_PATH]
    cache.assert_not_called()
    direct.assert_not_called()


@pytest.mark.parametrize(("path", "form"), [
    (SAVE_PATH, {"customBusCode": "payment"}),
    (SAVE_PATH, {"customBusCode": "sbzx", "data": '{"p_form_fkb_m":{}}', "billNoStatus": "1"}),
    (equipment_relay.SUBMIT, {"data": '{"biztype":"payment"}', "flowType": "1"}),
    ("/WorkFlow3/WorkFlow/Approve", {}),
])
def test_equipment_broker_rejects_other_writes(path, form):
    store = browser_broker.BrowserBroker()
    base = "https://equipment-i8.invalid"
    connection = store.connect("owner", "device", base)
    with pytest.raises(StrictTargetMismatch):
        store.enqueue("owner", "device", method="POST", url=base + path,
                      headers={"content-type": "application/x-www-form-urlencoded"}, body=urlencode(form).encode(),
                      expected_generation=connection.generation, equipment_sync=True)
    assert store.take_pending("owner", "device", timeout=0) is None


def saved_form(calls, business):
    request = calls.call_args_list[1]
    assert request.args == (SAVE_PATH,)
    assert request.kwargs["retry_expired"] is False
    fields = request.kwargs["data"]
    assert set(fields) == {"customBusCode", "data", "billNoStatus", "isContinue"}
    assert fields["customBusCode"] == business
    assert fields["billNoStatus"] == "1"
    assert json.loads(fields["isContinue"]) == {"warn": "0", "validateWarn": "0", "checkProjOrgWarn": "0"}
    return json.loads(fields["data"])


def test_equipment_exact_lookup_reads_all_pages():
    first = [equipment_row() | {"phid": str(i), "u_device_code": f"{TEST_CODE}-{i}"} for i in range(100)]
    adapter, calls = custom_adapter({"total": 101, "data": first}, {"total": 101, "data": [equipment_row()]})
    assert adapter.lookup_by_code(TEST_CODE)["phid"] == "E1"
    common = {"customBusCode": "sbzx", "containerId": "p_form_sbzx_m_list", "limit": "100",
              "clientfilter": "e48f570da0f71818a59e798cfa48fa57bc388a6b8519dc9d0f237f397f1fdf63"
                              "f4b6f41b8fbed0c7a9520cd37c2e728810b59c1f0f0f253c",
              "queryfilter": "5e3410ab22038162"}
    assert [(c.args, c.kwargs) for c in calls.call_args_list] == [
        ((LIST_PATH,), {"data": common | {"page": "0", "start": "0"}}),
        ((LIST_PATH,), {"data": common | {"page": "1", "start": "100"}}),
    ]


@pytest.mark.parametrize("existing", [False, True])
def test_equipment_custom_form_create_or_modify(existing):
    row = equipment_row()
    original = row | {"bill_name": "旧名称", "bill_no": "原单号",
                      "bill_dt": "2026-11-03 13:21:30", "app_dt": None}
    after = page(row | {"ng_record_ver": 3}) if existing else page(row)
    adapter, calls = custom_adapter(page(original) if existing else page(), save_receipt("E1"), after)
    result = adapter.create_equipment({"code": TEST_CODE, "name": "样机", "current_project": "项目甲",
                                       "purchase_date": date(2026, 11, 3), "purchase_price": Decimal("0")})
    assert result.status == "synced"
    expected = {"bill_name": "样机", "u_device_code": TEST_CODE, "phid_pc": "P1",
                "u_spec": None, "u_indata": "2026-11-03 00:00:00", "u_yz": "0.00",
                "phid_org": "3700000000000014", "u_use_org": "3700000000000014", "u_bz": None}
    if existing:
        expected = original | {"bill_name": "样机", "u_indata": "2026-11-03", "u_yz": "0.00",
                               "bill_dt": "2026-11-03", "app_dt": ""}
    assert saved_form(calls, "sbzx") == {"p_form_sbzx_m": {
        "form": {"key": "phid", "modifiedRow" if existing else "newRow": expected}}}
    assert calls.call_args_list[-1].args == (LIST_PATH,)


def test_equipment_edit_requires_current_record_version():
    original = equipment_row() | {"bill_name": "旧名称", "ng_record_ver": None}
    adapter, calls = custom_adapter(page(original))
    with pytest.raises(ValueError, match="记录版本"):
        adapter.create_equipment({"code": TEST_CODE, "name": "样机", "current_project": "项目甲"})
    assert [c.args[0] for c in calls.call_args_list] == [LIST_PATH]


@pytest.mark.parametrize("unexpected", [
    {"total": 1, "data": []}, page(equipment_row(), equipment_row() | {"phid": "E2"}),
    page(equipment_row(), equipment_row()), {"Success": False, "total": 0, "data": []},
])
def test_unreliable_lookup_never_creates_equipment(unexpected):
    adapter, calls = custom_adapter(unexpected)
    with pytest.raises(ValueError, match=r".+"):
        adapter.create_equipment({"code": TEST_CODE, "name": "样机", "current_project": "项目甲"})
    assert calls.call_count == 1
    assert calls.call_args.args == (LIST_PATH,)


@pytest.mark.parametrize(("project", "project_id"), [("丙", "P3"), ("项目甲", "P3")])
def test_custom_transfer_conflict_blocks_save(project, project_id):
    adapter, calls = custom_adapter(page(equipment_row(project, project_id)))
    result = adapter.create_transfer(TEST_CODE, "项目甲", "项目乙")
    assert result.status == "conflict"
    assert result.conflict["local"]["from_project"] == "项目甲"
    assert result.conflict["local"]["to_project"] == "项目乙"
    assert result.conflict["snapshot"]["phid_pc"] == project_id
    assert calls.call_count == 1
    assert calls.call_args.args == (LIST_PATH,)


def test_custom_transfer_uses_mapped_source_phid_and_i8_display_name():
    origin = equipment_row("集团公司第四分公司机关工程")
    adapter, calls = custom_adapter(page(origin), save_receipt("B1"), page(transfer_bill()), page(origin))
    adapter.project_ids = {"宜阳仓库": "P1", "项目乙": "P2"}
    result = adapter.create_transfer(TEST_CODE, "宜阳仓库", "项目乙", transfer_date=date(2026, 11, 23))
    assert result.status == "pending"
    assert result.conflict["bill_no"] == "20261124-0001"
    payload = saved_form(calls, "ldzcdb")
    row = payload["p_form_ldzcdb_d"]["table"]["newRow"][0]["row"]
    assert (row["phid_pc"], row["phid_pc_EXName"]) == ("P1", "集团公司第四分公司机关工程")


@pytest.mark.parametrize(("bill_rows", "after", "status"), [
    (page(transfer_bill(approved=True)), page(equipment_row("项目乙全称", "P2")), "synced"),
    (page(transfer_bill()), page(equipment_row("项目乙全称", "P2")), "pending"),
    (page(transfer_bill()), page(equipment_row("项目甲全称")), "pending"),
    (page(transfer_bill(approved=True)), page(), "failed"),
    (page(transfer_bill(approved=True)), page(equipment_row("项目乙全称", "P9")), "failed"),
    (page(), page(equipment_row("项目乙全称", "P2")), "failed"),
])
def test_custom_transfer_save_and_readback(bill_rows, after, status):
    adapter, calls = custom_adapter(
        page(equipment_row("项目甲全称")), save_receipt("B1"), bill_rows, after,
        project_names={"项目甲": "项目甲全称", "项目乙": "项目乙全称"},
    )
    result = adapter.create_transfer(TEST_CODE, "项目甲", "项目乙", transfer_date=date(2026, 11, 23))
    assert result.status == status
    assert [c.args[0] for c in calls.call_args_list] == [LIST_PATH, SAVE_PATH, LIST_PATH, LIST_PATH]
    assert calls.call_args_list[2].kwargs["data"]["containerId"] == "p_form_ldzcdb_m_list"
    payload = saved_form(calls, "ldzcdb")
    assert payload["p_form_ldzcdb_m"] == {"form": {"key": "phid", "newRow": {
        "phid_fill_psn": "I8-P1", "phid_fill_psn_EXName": "测试录入人",
        "phid_schemeid": "3700000000000363", "phid_org": "3700000000000014",
        "phid_org_EXName": "第四工程公司", "phid_pc": "P1", "bill_dt": "2026-11-23",
        "bill_no": None, "bill_name": None, "app_status": None, "wf_flag": None,
    }}}
    detail = payload["p_form_ldzcdb_d"]
    assert detail["isChanged"] is True
    assert detail["table"]["key"] == "phid"
    row = detail["table"]["newRow"][0]["row"]
    assert json.loads(row.pop("imp_info")) == {
        "SchemePhId": "3700000000000363", "SSign": "p_form_sbzx_m", "TSign": "p_form_ldzcdb_d",
        "SOrgPhId": "3700000000000869", "STable": "p_form_sbzx_m", "SPk": "phid",
        "SPkValue": "E1", "SName": "流动资产台账",
    }
    assert detail["table"]["newRow"] == [{"row": {
        "rel_key1": None, "u_sbmc": "E1", "u_sbmc_EXName": "样机", "u_sbbm": TEST_CODE,
        "u_spe": None, "phid_pc": "P1", "phid_pc_EXName": "项目甲全称", "u_inproj": "P2",
        "u_inproj_EXName": "项目乙全称", "u_msuint": "U1", "u_msuint_EXName": "台",
        "key": None, "detail_row_no": 0,
    }}]
    if status == "pending":
        assert result.conflict["bill_phid"] == "B1"
        assert result.conflict["bill_no"] == "20261124-0001"


@pytest.mark.parametrize("bad_reply", [httpx.ReadTimeout("private transport URL"), {"data": [None], "total": 1}])
def test_custom_transfer_retries_bill_read_without_submitting_again(bad_reply, caplog):
    equipment = page(equipment_row("项目乙全称", "P2"))
    adapter, calls = custom_adapter(bad_reply, equipment, page(transfer_bill(approved=True)), equipment)
    evidence = {
        "bill_phid": "B1", "code": TEST_CODE, "phid": "E1", "origin_id": "P1",
        "to_project": "项目乙", "destination_id": "P2", "destination_linked": True,
        "workflow_phase": "submitting",
    }

    failed = adapter.verify_transfer(evidence)
    assert failed.status == "failed"
    assert failed.conflict == evidence
    assert adapter.verify_transfer(failed.conflict).status == "synced"
    assert [call.args[0] for call in calls.call_args_list] == [LIST_PATH] * 4
    assert "i8 调拨单读取失败" in caplog.text
    assert "private transport URL" not in caplog.text


def test_custom_adapter_injected_at_normal_sync_entry(client, use_adapter):
    adapter, calls = custom_adapter(page(), {"status": "validateWarn"})
    use_adapter(adapter)
    saved = add(client, in_rental="no")["equipment"][0]
    assert saved["i8_sync_status"] == "pending"
    calls.assert_not_called()
    assert sync(client, equipment=saved["id"])["equipment"][0]["status"] == "failed"
    assert [c.args[0] for c in calls.call_args_list] == [LIST_PATH, SAVE_PATH]
    assert saved_form(calls, "sbzx")["p_form_sbzx_m"]["form"]["newRow"]["u_yz"] == "100.13"


def test_i8_queue_uses_archive_phids_for_creation_and_transfer(client, use_adapter):
    with session_scope() as db:
        origin_id = archive_project(db, "乌兰察布项目", phid="ARCHIVE-1")
        destination_id = archive_project(db, "南平项目", phid="ARCHIVE-2")
    item, = add(client, name="样机", purchase_project=None, purchase_project_id=origin_id,
                purchase_project_custom="鄂旗项目", purchase_price=0, in_rental="no")["equipment"]
    before = equipment_row("i8 乌兰察布全名", "ARCHIVE-1")
    after = equipment_row("i8 南平全名", "ARCHIVE-2")
    adapter, calls = custom_adapter(page(), save_receipt("E1"), page(before), page(before),
                                    save_receipt("B1"), page(transfer_bill(approved=True) | {"phid_pc": "ARCHIVE-1"}), page(after))
    use_adapter(adapter)
    transfer, = request(client, "POST", "/transfers", dict(equipment_ids=[item["id"]], to_project_id=destination_id,
        to_project_custom="南平现场", transfer_date="2026-11-25"))["transfers"]
    assert sync(client, transfer=transfer["id"])["transfers"][0]["status"] == "synced"
    assert transfer["to_project"] == "南平现场"
    saves = [json.loads(call.kwargs["data"]["data"]) for call in calls.call_args_list if call.args[0] == SAVE_PATH]
    equipment_save, transfer_save = saves
    assert equipment_save["p_form_sbzx_m"]["form"]["newRow"]["phid_pc"] == "ARCHIVE-1"
    assert transfer_save["p_form_ldzcdb_m"]["form"]["newRow"]["phid_pc"] == "ARCHIVE-1"
    assert transfer_save["p_form_ldzcdb_d"]["table"]["newRow"][0]["row"]["u_inproj"] == "ARCHIVE-2"


def test_transfer_retry_reconciles_unknown_save_without_reposting(client, use_adapter):
    key = add(client, in_rental="no")["equipment"][0]["id"]
    code = request(client, "GET", f"/equipment/{key}")["equipment"]["code"]
    row = equipment_row() | {"u_device_code": code, "bill_name": BASE["name"], "u_yz": BASE["purchase_price"]}
    adapter, calls = custom_adapter(page(row), page(row), TimeoutError(), page(row),
                                    page(row | {"phid_pc": "P2", "phid_pc_EXName": "项目乙"}))
    use_adapter(adapter)
    transfer = request(client, "POST", "/transfers", dict(equipment_ids=[key], to_project="项目乙",
                                                          transfer_date="2026-11-23"))["transfers"][0]
    assert transfer["i8_sync_status"] == "pending"
    for _ in range(3):
        assert sync(client, transfer=transfer["id"])["transfers"][0]["status"] == "failed"
    assert [c.args[0] for c in calls.call_args_list] == [LIST_PATH, LIST_PATH, SAVE_PATH, LIST_PATH, LIST_PATH]


def test_saved_transfer_waits_for_equipment_project_without_reposting(client, use_adapter):
    key = add(client, in_rental="no")["equipment"][0]["id"]
    code = request(client, "GET", f"/equipment/{key}")["equipment"]["code"]
    row = equipment_row() | {
        "u_device_code": code, "bill_name": BASE["name"], "u_yz": BASE["purchase_price"],
        "u_indata": f"{BASE['purchase_date']} 00:00:00", "u_spec": BASE.get("spec"),
    }
    bill = page(transfer_bill(approved=True))
    moved = page(row | {"phid_pc": "P2", "phid_pc_EXName": "项目乙"})
    adapter, calls = custom_adapter(page(row), page(row), save_receipt("B1"), bill, page(row), bill, moved)
    use_adapter(adapter)
    saved = request(client, "POST", "/transfers", dict(equipment_ids=[key], to_project="项目乙",
                                                       transfer_date="2026-11-24"))["transfers"][0]
    assert saved["i8_sync_status"] == "pending"
    assert sync(client, transfer=saved["id"])["transfers"][0]["status"] == "pending"
    saved, = request(client, "GET", "/transfers")["items"]
    assert json.loads(saved["i8_conflict_json"])["bill_no"] == "20261124-0001"
    retried = request(client, "POST", "/i8-sync/retry", {"transfer_ids": [saved["id"]]})
    assert retried["transfers"][0]["status"] == "synced"
    assert [c.args[0] for c in calls.call_args_list] == [
        LIST_PATH, LIST_PATH, SAVE_PATH, LIST_PATH, LIST_PATH, LIST_PATH, LIST_PATH,
    ]


def test_pre_upgrade_transfer_waiting_for_readback_does_not_submit(client, use_adapter):
    item, = add(client, name="样机", in_rental="no")["equipment"]
    transfer_id = transfer_to(client, item["id"], "项目乙")
    with session_scope() as db:
        eq_row = db.get(EquipmentItem, item["id"])
        tr_row = db.get(EquipmentTransfer, transfer_id)
        assert eq_row is not None
        assert tr_row is not None
        eq_row.i8_sync_status = "synced"
        tr_row.i8_conflict_json = json.dumps({
            "awaiting_readback": True, "code": TEST_CODE, "phid": "E1", "bill_phid": "B1",
            "origin_id": "P1", "destination_id": "P2", "to_project": "项目乙",
        })
    adapter, calls = custom_adapter(page(transfer_bill(approved=True)), page(equipment_row("项目乙", "P2")))
    use_adapter(adapter)
    assert sync(client, transfer=transfer_id)["transfers"][0]["status"] == "synced"
    assert [call.args[0] for call in calls.call_args_list] == [LIST_PATH, LIST_PATH]
    assert adapter.transport.get_json.call_count == 0
    assert adapter.transport.post_json.call_count == 2


def test_transfer_receipt_commit_failure_does_not_repost(client, use_adapter):
    item, = add(client, name="样机", in_rental="no")["equipment"]
    key = item["id"]
    with session_scope() as db:
        eq_row = db.get(EquipmentItem, key)
        assert eq_row is not None
        eq_row.i8_sync_status = "synced"
    before = page(equipment_row())
    adapter, calls = custom_adapter(before, save_receipt("B1"), before)
    use_adapter(adapter)
    transfer = transfer_to(client, key, "项目乙")

    def fail_receipt(db, *_):
        if any(isinstance(row, EquipmentTransfer) and '"bill_phid"' in (row.i8_conflict_json or "")
               for row in db.dirty):
            raise RuntimeError("simulated receipt commit failure")

    event.listen(Session, "before_flush", fail_receipt)
    try:
        assert sync(client, transfer=transfer)["transfers"][0]["status"] == "failed"
    finally:
        event.remove(Session, "before_flush", fail_receipt)
    saved, = request(client, "GET", "/transfers")["items"]
    intent = json.loads(saved["i8_conflict_json"])
    assert intent["awaiting_readback"]
    assert "bill_phid" not in intent
    request(client, "DELETE", f"/transfers/{saved['id']}", status=409)
    retried = request(client, "POST", "/i8-sync/retry", {"transfer_ids": [saved["id"]]})
    assert retried["transfers"][0]["status"] == "failed"
    assert [call.args[0] for call in calls.call_args_list] == [LIST_PATH, SAVE_PATH, LIST_PATH]


def test_persisted_equipment_baseline_remains_readable_and_exportable(client):
    assert request(client, "GET", f"/rental?month={MONTH}")["projects"] == []
    assert request(client, "GET", "/rental?month=2026-12")["projects"] == []
    original_location = request(client, "POST", "/locations", dict(name="酒钢项目", is_active=False, sort_order=5))
    with session_scope() as db:
        jinjiang = archive_project(db, "晋江污泥项目")
        wulanchabu = archive_project(db, "乌兰察布项目")
        nanping = archive_project(db, "南平项目")
        inventory = InventoryItem(category="tool", name="样机", unit="台", unit_price=Decimal("2.00"),
                                  book_qty=3, book_amount=Decimal("6.01"), count_qty=3,
                                  count_amount=Decimal("6.00"), source_row="5")
        db.add(inventory)
        db.flush()
        item = EquipmentItem(code="甲-01", item_category="equipment", name="样机", unit="台",
                             purchase_date=date(2025, 1, 2), purchase_date_text="202501",
                             purchase_project="晋江污泥项目", purchase_project_id=jinjiang,
                             purchase_price=Decimal("2.00"), current_project="鄂旗项目",
                             current_project_id=wulanchabu, current_project_custom="鄂旗项目",
                             i8_sync_status="synced", source_info="分布原第 3 行",
                             inventory_item_id=inventory.id, inventory_source_row="5")
        scrapped = EquipmentItem(code="乙-01", item_category="equipment", name="样机乙",
                                 purchase_project="南平项目", current_project="南平项目",
                                 current_project_id=nanping, status="scrapped", asset_scope="fixed_asset",
                                 i8_sync_status="synced")
        turnover = EquipmentItem(code="转-01", item_category="turnover", name="样阀",
                                 purchase_project="晋江污泥项目", current_project="鄂旗项目",
                                 source_lists_inventory=False, i8_sync_status="not_applicable")
        db.add_all([item, scrapped, turnover, Location(name="鄂旗项目", default_project_id=wulanchabu),
                    Location(name="宜阳仓库")])
        db.flush()
        db.add_all([
            EquipmentTransfer(equipment_id=item.id, item_category="equipment",
                              from_project="酒钢项目", from_project_custom="酒钢项目",
                              to_project="乌兰察布项目", to_project_id=wulanchabu,
                              transfer_date=date(2026, 8, 11), remark="张永军；原备注",
                              i8_sync_status="synced", rental_attribution="not_applicable"),
            EquipmentScrap(equipment_id=scrapped.id, item_category="equipment", scrap_date=date(2026, 11, 1),
                           original_project="南平项目", original_project_id=nanping, reason="损坏"),
        ])
        db.add(RentalMonth(month=MONTH, status="draft"))
        db.flush()
        linked_line = RentalLine(month=MONTH, project_name="晋江污泥项目", project_id=jinjiang,
                                 equipment_id=item.id, name="样机", unit="台", members=[RentalLineEquipment(equipment=item)],
                                 unit_price=Decimal("5"), custom_unit_price=Decimal("5"),
                                 amount=Decimal("5.01"), project_sort_order=1)
        blank_line = RentalLine(month=MONTH, project_name="宜阳仓库", project_custom="宜阳仓库",
                                name="样机", unit="台", source_row="5", billing_status="blank", project_sort_order=2)
        db.add_all([linked_line, blank_line])
        db.flush()
        item_id, turnover_id, unlinked = item.id, turnover.id, blank_line.id
    detail = request(client, "GET", f"/equipment/{item_id}")
    assert detail["equipment"]["source_info"] == "分布原第 3 行"
    assert detail["equipment"]["purchase_project_id"] == jinjiang
    assert detail["equipment"]["current_project_id"] == wulanchabu
    assert detail["equipment"]["current_project_custom"] == "鄂旗项目"
    assert detail["inventory_item"]["source_row"] == "5"
    assert detail["transfers"][0]["from_project_custom"] == "酒钢项目"
    assert detail["transfers"][0]["to_project_id"] == wulanchabu
    scrap, = request(client, "GET", "/scraps")["items"]
    assert (scrap["reason"], scrap["original_project_id"]) == ("损坏", nanping)
    projects = request(client, "GET", f"/rental?month={MONTH}")["projects"]
    linked, blank = (project["lines"][0] for project in projects)
    assert linked["equipment_id"] == item_id
    assert Decimal(linked["custom_unit_price"]) == 5
    assert blank["equipment_id"] is None
    assert blank["billing_status"] == "blank"
    assert blank["amount"] is None
    assert linked["category_label"] == blank["category_label"] == "大型工机具"
    locations = {r["name"]: r for r in request(client, "GET", "/locations?include_inactive=true")["items"]}
    assert locations["鄂旗项目"]["default_project_id"] == wulanchabu
    assert locations["宜阳仓库"]["default_project_id"] is None
    assert locations["酒钢项目"] == original_location
    assert request(client, "GET", "/i8-sync/issues") == {"equipment": [], "transfers": []}
    edited = request(client, "PATCH", f"/equipment/{turnover_id}", {"remark": "核对"})
    assert edited["inventory_item_id"] is None
    exported = workbook(client, "distribution", data_only=True)
    assert [exported["周转材料"][cell].value for cell in ("L3", "O3")] == ["是", "否"]
    dist = exported["工机具基础信息"]
    assert (dist["A3"].value, dist["E3"].value, dist["A4"].value) == ("乙-01", None, "甲-01")
    assert (dist["E4"].value.date(), dist["F4"].value, dist["T4"].value) == (date(2025, 1, 2), "202501", 1)
    transfer_sheet = exported["调拨记录"]
    assert (transfer_sheet["J2"].value.date(), transfer_sheet["K2"].value) == (date(2026, 8, 11), "张永军；原备注")
    inv = workbook(client, "inventory")["流动资产盘点表"]
    assert inv["G5"].value == 6.01
    assert "H5*E5" in inv["I5"].value
    rent = workbook(client, f"rental?month={MONTH}").active
    assert rent["G4"].value == 5.01
    assert rent["G14"].value is None
    later = "/rental?month=2026-12"
    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    request(client, "PATCH", f"/rental/lines/{unlinked}", {"billing_status": "stopped"})
    lines = {group["project_name"]: group["lines"][0] for group in request(client, "GET", later)["projects"]}
    assert lines["宜阳仓库"]["billing_status"] == "stopped"
    assert lines["乌兰察布项目"]["billing_status"] == "normal"


@pytest.mark.parametrize("original_count", [None, "0", "0.5", "1.5"])
def test_spec_split_preserves_shared_inventory_count(client, original_count):
    created = add(client, quantity=2, purchase_price="10", in_rental="no")
    key = created["equipment"][0]["id"]
    inv_id = created["inventory_item"]["id"]
    with session_scope() as db:
        count = Decimal(original_count) if original_count is not None else None
        equipment_service.save_inventory(db, {"count_qty": count}, inv_id)
    request(client, "PATCH", f"/equipment/{key}", {"spec": "另一规格"})
    old, new = request(client, "GET", "/inventory")["items"]
    assert old["id"] == inv_id
    assert new["linked_equipment_ids"] == [key]
    count = Decimal(original_count) if original_count is not None else None
    split_count = min(count, Decimal(1)) if count is not None else None
    old_expected = (count - split_count) if (count is not None and split_count is not None) else None
    for row, expected in ((old, old_expected), (new, split_count)):
        assert Decimal(row["book_qty"]) == 1
        assert Decimal(row["book_amount"]) == 10
        if expected is None:
            assert all(row[field] is None for field in ("count_qty", "count_amount", "diff_qty", "diff_amount"))
        else:
            assert [Decimal(row[field]) for field in ("count_qty", "count_amount", "diff_qty", "diff_amount")] == [
                expected, expected * 10, expected - 1, (expected - 1) * 10,
            ]


def test_purchase_project_correction_follows_unmoved_equipment_and_rental(client):
    month = date.today().strftime("%Y-%m")
    next_month = (date.today().replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    with session_scope() as db:
        project_id = archive_project(db, "更正后项目")
    created = add(client, purchase_date=f"{month}-03", target_month=month)
    key = created["equipment"][0]["id"]
    resolve(client, created["rental_line_ids"][0], "this_month")
    open_next(client, month, next_month, keep_prev_draft=True)
    edited = request(client, "PATCH", f"/equipment/{key}",
                     {"purchase_project_id": project_id, "purchase_project_custom": "现场"})
    assert (edited["current_project_id"], edited["current_project_custom"], edited["i8_sync_status"]) == (
        project_id, "现场", "pending",
    )
    for period in (month, next_month):
        group, = request(client, "GET", f"/rental?month={period}")["projects"]
        assert group["project_id"] == project_id
        assert group["lines"][0]["project_custom"] == "现场"


@pytest.mark.parametrize("unknown_purchase", [True, False])
def test_undo_first_transfer_restores_recorded_origin(client, unknown_purchase):
    with session_scope() as db:
        original = archive_project(db, "原项目")
        replacement = archive_project(db, "更正项目")
    item, = add(client, item_category="turnover", in_rental="no", purchase_project_id=original)["equipment"]
    key = item["id"]
    if unknown_purchase:
        with session_scope() as db:
            row = db.get(EquipmentItem, key)
            assert row is not None
            row.purchase_project, row.purchase_project_id = "", None
            row.current_project = row.current_project_custom = "待核"
            row.current_project_id = None
        assert request(client, "PATCH", f"/equipment/{key}", {"remark": "已复核"})["purchase_project"] == ""
    transfer = transfer_to(client, key, "另一个项目")
    if not unknown_purchase:
        edited = request(client, "PATCH", f"/equipment/{key}", {"purchase_project_id": replacement})
        assert edited["current_project"] == "另一个项目"
    reverted = request(client, "DELETE", f"/transfers/{transfer}")
    assert (reverted["reverted_project_id"], reverted["reverted_project_custom"]) == (
        (None, "待核") if unknown_purchase else (original, None)
    )


def test_rental_edits_propagate_per_field_and_scrap_keeps_future_rows(client):
    created = add(client, item_category="turnover", custom_unit_price="5")
    key = created["equipment"][0]["id"]
    first = created["rental_line_ids"][0]
    resolve(client, first, "this_month")

    def row(month):
        return request(client, "GET", f"/rental?month={month}")["projects"][0]["lines"][0]

    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    open_next(client, "2026-12", "2027-01", keep_prev_draft=True)
    second, third = row("2026-12"), row("2027-01")
    # Even an explicit price equal to the inherited price starts its own continuation.
    request(client, "PATCH", f"/rental/lines/{second['id']}", {"custom_unit_price": "5"})
    request(client, "PATCH", f"/rental/lines/{first}", {"quantity": "3", "custom_unit_price": "7"})
    for month in ("2026-12", "2027-01"):
        current = row(month)
        assert [Decimal(current[field]) for field in ("quantity", "unit_price", "amount")] == [3, 5, 15]

    request(client, "POST", "/scraps", dict(equipment_id=key, scrap_date=f"{MONTH}-28"))
    resolve(client, first, "charge_this_month")
    for earlier in (second, third):
        current = row(earlier["month"])
        assert (current["id"], current["custom_unit_price"], current["billing_status"], current["amount"]) == (
            earlier["id"], "5.00", "stopped", None,
        )


def test_rental_pending_transition_and_existing_active_line(client):
    month = date.today().strftime("%Y-%m")
    next_month = (date.today().replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    created = add(client, purchase_date=f"{month}-03", target_month=month)
    key = created["equipment"][0]["id"]
    first, = created["rental_line_ids"]
    resolve(client, first, "this_month")
    open_next(client, month, next_month, keep_prev_draft=True)
    path = f"/equipment/{key}"

    def states():
        with session_scope() as db:
            return [(line.billing_status, line.pending_action_type, line.amount)
                    for line in rental.equipment_lines(db, key, month, include_current=True)]

    # Reproduce pending equipment with active rows left by the previous implementation.
    with session_scope() as db:
        eq_row = db.get(EquipmentItem, key)
        assert eq_row is not None
        eq_row.in_rental = "pending"
    request(client, "PATCH", path, {"in_rental": "yes"})
    assert [(status, action) for status, action, _ in states()] == [("normal", "none")] * 2
    request(client, "PATCH", path, {"in_rental": "pending"})
    assert states() == [("stopped", "none", None)] * 2
    with session_scope() as db:
        line = db.get(RentalLine, first)
        assert line is not None
        line.billing_status = "normal"
        rental.recalculate(line)
    request(client, "PATCH", path, {"in_rental": "no"})
    assert states() == [("stopped", "none", None)] * 2
    request(client, "PATCH", path, {"in_rental": "yes"})
    assert [(status, action) for status, action, _ in states()] == [
        ("skip_month", "new_purchase_start"), ("normal", "none"),
    ]


def test_rental_materialized_month_receives_unoverridden_price(client):
    created = add(client)
    first, = created["rental_line_ids"]
    resolve(client, first, "this_month")
    month = "/rental?month=2026-12"
    open_next(client, MONTH, "2026-12", keep_prev_draft=True)
    request(client, "PATCH", f"/rental/lines/{first}", {"custom_unit_price": "8"})
    later = request(client, "GET", month)["projects"][0]["lines"][0]
    assert Decimal(later["unit_price"]) == Decimal(later["amount"]) == 8


@pytest.mark.parametrize("known_turnover", [False, True])
def test_inventory_cover_marks_unknown_amounts_pending(client, known_turnover):
    with session_scope() as db:
        equipment_service.save_inventory(db, dict(category="tool", name="待盘点", book_qty=1, unit_price=9))
        if known_turnover:
            equipment_service.save_inventory(db, dict(
                category="turnover", name="已盘点", book_qty=1, count_qty=1, unit_price=8))
    cached = workbook(client, "inventory", data_only=True)["封皮"]
    assert [cached[cell].value for cell in ("H7", "H8", "I6", "E6")] == [
        "待核", 8 if known_turnover else 0, "待核", "待核",
    ]
    cover = workbook(client, "inventory")["封皮"]
    assert cover["H7"].value == '=IF(ISNUMBER(\'流动资产盘点表\'!I6),\'流动资产盘点表\'!I6,"待核")'
    assert cover["I6"].value == '=IF(AND(COUNT(\'流动资产盘点表\'!I5:I5)=1),H7+H8,"待核")'
    assert cover["E6"].value == "=I6"


def test_equipment_writes_follow_global_history_barrier(client):
    request(client, "POST", f"/rental/{date.today():%Y-%m}/open")
    preview = client.post(ROOT + "/equipment/preview", json={k: BASE[k] for k in ("name", "purchase_date")})
    assert preview.status_code == 200
    created = client.post(ROOT + "/equipment", json=BASE)
    assert created.status_code == 200


def test_equipment_list_orders_by_purchase_date_asc_nulls_first(client, rollback_db):
    from sqlalchemy import insert

    from app.mod16_equipment.models import EquipmentItem

    rollback_db.execute(insert(EquipmentItem), [
        dict(code="SORT-NULL-B", item_category="equipment", name="B无日期",
             purchase_project="项目甲", current_project="项目甲", purchase_date=None),
        dict(code="SORT-NEW", item_category="equipment", name="A较新",
             purchase_project="项目甲", current_project="项目甲", purchase_date=date(2026, 5, 1)),
        dict(code="SORT-OLD-B", item_category="equipment", name="B同日",
             purchase_project="项目甲", current_project="项目甲", purchase_date=date(2024, 1, 1)),
        dict(code="SORT-OLD-A2", item_category="equipment", name="A同日",
             purchase_project="项目甲", current_project="项目甲", purchase_date=date(2024, 1, 1)),
        dict(code="SORT-OLD-A1", item_category="equipment", name="A同日",
             purchase_project="项目甲", current_project="项目甲", purchase_date=date(2024, 1, 1)),
        dict(code="SORT-NULL-A", item_category="equipment", name="A无日期",
             purchase_project="项目甲", current_project="项目甲", purchase_date=None),
    ])

    got = [item["code"] for item in request(client, "GET", "/equipment")["items"] if item["code"].startswith("SORT-")]
    assert got == ["SORT-NULL-A", "SORT-NULL-B", "SORT-OLD-A1", "SORT-OLD-A2", "SORT-OLD-B", "SORT-NEW"]


def test_inventory_orders_by_purchase_date_and_sets_purchase_diff_reason(client):
    from app.mod16_equipment.models import EquipmentItem

    with session_scope() as db:
        equipment_service.save_inventory(db, dict(
            category="tool", sort_order=5, name="历史无日期", book_qty=1, count_qty=1, unit_price=Decimal("10.00"),
            source_row="5",
        ))
        imported = equipment_service.save_inventory(db, dict(
            category="tool", sort_order=7, name="电动倒链", book_qty=1, count_qty=1, unit_price=Decimal("1575.00"),
            diff_reason="5个按单价的50%电力事业部", source_row="7",
        ))
        same_day_hist = equipment_service.save_inventory(db, dict(
            category="tool", sort_order=146, name="同日历史行", book_qty=1, count_qty=1, unit_price=Decimal("500.00"),
            diff_reason="20260721历史项目", source_row="146",
        ))
        imported_eq = EquipmentItem(
            code="电动倒链-20201105", item_category="equipment", name="电动倒链",
            purchase_date=date(2020, 11, 5), purchase_project="项目甲", current_project="项目甲",
            asset_scope="current_asset", in_rental="no", inventory_item_id=imported.id,
        )
        same_day_eq = EquipmentItem(
            code="同日历史行-20260721", item_category="equipment", name="同日历史行",
            purchase_date=date(2026, 7, 21), purchase_project="历史项目", current_project="历史项目",
            asset_scope="current_asset", in_rental="no", inventory_item_id=same_day_hist.id,
        )
        db.add_all([imported_eq, same_day_eq])
        db.flush()
        imported_eq_id = imported_eq.id

    early = add(client, name="电缆输送机A", purchase_date="2026-05-09", purchase_project="新疆慧能项目", in_rental="no")
    late = add(client, name="电缆输送机B", purchase_date="2026-07-23", purchase_project="新疆慧能项目", in_rental="no")
    backdated = add(client, name="套丝机", purchase_date="2026-07-21", purchase_project="内蒙宜化项目",
                    purchase_price="2860.00", in_rental="no")
    shared = add(client, name="共用焊机", quantity=2, purchase_date="2026-06-01", purchase_project="晋江污泥项目", in_rental="no")

    assert early["inventory_item"]["diff_reason"] == "20260509新疆慧能项目"
    assert late["inventory_item"]["diff_reason"] == "20260723新疆慧能项目"
    assert backdated["inventory_item"]["diff_reason"] == "20260721内蒙宜化项目"
    assert shared["inventory_item"]["diff_reason"] == "20260601晋江污泥项目"

    items = request(client, "GET", "/inventory?category=tool")["items"]
    assert [(r["name"], r["diff_reason"]) for r in items] == [
        ("历史无日期", None),
        ("电动倒链", "5个按单价的50%电力事业部"),
        ("电缆输送机A", "20260509新疆慧能项目"),
        ("共用焊机", "20260601晋江污泥项目"),
        ("同日历史行", "20260721历史项目"),
        ("套丝机", "20260721内蒙宜化项目"),
        ("电缆输送机B", "20260723新疆慧能项目"),
    ]

    ws = workbook(client, "inventory")["流动资产盘点表"]
    assert [(ws.cell(row, 1).value, ws.cell(row, 2).value, ws.cell(row, 12).value) for row in range(5, 12)] == [
        (1, "历史无日期", None),
        (2, "电动倒链", "5个按单价的50%电力事业部"),
        (3, "电缆输送机A", "20260509新疆慧能项目"),
        (4, "共用焊机", "20260601晋江污泥项目"),
        (5, "同日历史行", "20260721历史项目"),
        (6, "套丝机", "20260721内蒙宜化项目"),
        (7, "电缆输送机B", "20260723新疆慧能项目"),
    ]

    eq_id = backdated["equipment"][0]["id"]
    request(client, "PATCH", f"/equipment/{eq_id}", {
        "purchase_date": "2026-08-01",
        "purchase_project": "安徽国风项目",
    })
    request(client, "PATCH", f"/equipment/{imported_eq_id}", {
        "purchase_date": "2020-11-06",
    })
    request(client, "PATCH", f"/equipment/{shared['equipment'][0]['id']}", {
        "purchase_project": "其他项目",
    })

    reordered = request(client, "GET", "/inventory?category=tool")["items"]
    assert [(r["name"], r["diff_reason"]) for r in reordered] == [
        ("历史无日期", None),
        ("电动倒链", "5个按单价的50%电力事业部"),
        ("电缆输送机A", "20260509新疆慧能项目"),
        ("共用焊机", "20260601晋江污泥项目"),
        ("同日历史行", "20260721历史项目"),
        ("电缆输送机B", "20260723新疆慧能项目"),
        ("套丝机", "20260801安徽国风项目"),
    ]
