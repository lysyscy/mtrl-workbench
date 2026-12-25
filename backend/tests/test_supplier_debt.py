"""供应商明细、欠款页和 Excel 按同一批隔离数据逐项目对账。"""
from contextlib import nullcontext
from decimal import Decimal
from io import BytesIO
from urllib.parse import unquote

from fastapi import FastAPI
from fastapi.testclient import TestClient
import openpyxl
import pytest

pytestmark = pytest.mark.db

from app.mod01_projects.models import Project
from app.mod03_notice.models import PaymentNotice
from app.mod05_flow import router as routes, service
from app.mod06_proc.models import ProcMechManual
from app.mod11_jc.models import JcContract, JcInvoice, JcPayment, TAG_IN, TAG_OUT
from tests.test_proc_split_cutoffs import session as session

OPENING = "历史期初（未区分供应商）"
CATEGORIES = {"jc": "jc", "material": "material", "mechanical": "mech"}


@pytest.fixture
def sample(session):
    a = Project(warehouse_name="_supplier_a", name_full="甲项目", disp="甲")
    b = Project(warehouse_name="_supplier_b", name_full="乙项目", disp="乙")
    session.add_all([a, b])
    session.flush()

    notices = [
        (a.id, "material", "2025-12-01", " 联合 ", "100.05", "0", False),
        (a.id, "material", "2026-01-01", "联合", "0", "0.02", False),
        (a.id, "material", "2025-11-30", "旧供应商", "30.10", "14", False),
        (a.id, "material", "", "未填日期", "5.01", "1", False),
        (a.id, "material", "2025-12-15", "已结清", "7.50", "7.50", False),
        (a.id, "material", "2025-12-15", "剔除的收款单位", "9999", "0", True),
        (a.id, "material", "2025-12-15", "抵销", "1.01", "0", False),
        (a.id, "mechanical", "2025-11-30", "旧供应商", "999", "10", False),
        (a.id, "mechanical", "2025-12-05", "联合", "9.97", "40", False),
        (a.id, "mechanical", "2026-01-04", "抵销", "0", "1.01", False),
        (b.id, "material", "2026-01-01", "联合", "0", "100.03", False),
        (b.id, "material", "2026-01-01", "=普通供应商", "0.13", "0", False),
        (b.id, "mechanical", "2026-01-01", " ", "10", "30.50", False),
        (None, "material", "2026-01-01", "待指定收款单位", "3.10", "0", False),
    ]
    for i, (pid, category, doc_date, payee, settle, paid, excluded) in enumerate(notices):
        session.add(PaymentNotice(ph_id=f"_supplier_debt_{i}", ownership_id=pid, category=category,
                                  doc_date=doc_date, payee=payee, stat_settle=Decimal(settle),
                                  stat_paid=Decimal(paid), excluded=excluded))
    session.add_all([
        ProcMechManual(warehouse_name=a.warehouse_name, project_id=a.id, ym="2025-11", mech_2=Decimal("200.01")),
        ProcMechManual(warehouse_name=a.warehouse_name, project_id=a.id, ym="2025-12", mech_2=Decimal("99999")),
    ])

    trade = JcContract(project_id=a.id, supplier=" 联合 ", trade_co="贸易公司", tag=TAG_IN)
    missing = JcContract(project_id=a.id, supplier="", tag=TAG_IN)
    excluded = JcContract(project_id=a.id, supplier="剔除的合同供应商", tag=TAG_OUT)
    other = JcContract(project_id=b.id, supplier="联合", tag=TAG_IN)
    session.add_all([trade, missing, excluded, other])
    session.flush()
    session.add_all([
        JcInvoice(contract_id=trade.id, kind="supplier", amount=Decimal("9999")),
        JcInvoice(contract_id=trade.id, kind="trade", amount=Decimal("55.55")),
        JcPayment(contract_id=trade.id, amount=Decimal("5.55")),
        JcPayment(contract_id=missing.id, amount=Decimal("4.25")),
        JcInvoice(contract_id=excluded.id, amount=Decimal("9999")),
        JcInvoice(contract_id=other.id, amount=Decimal("5.05")),
    ])
    session.flush()
    return a.id, b.id


@pytest.fixture
def client(session, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "session_scope", lambda: nullcontext(session))
    with TestClient(app) as client:
        yield client


def supplier_response(client, category, project_id=None):
    params = {"category": category}
    if project_id is not None:
        params["project_id"] = project_id
    response = client.get("/api/m05/debt/suppliers", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_supplier_popovers_reconcile_with_company_and_every_project(client, session, sample):
    a, b = sample
    response = client.get("/api/m05/debt")
    assert response.status_code == 200
    page = response.json()
    rows = {row["project_id"]: row for row in page["by_project_category"]}
    total_rows = {row["project_id"]: row for row in service.total_debt_rows(session)["items"]}
    company = {row["category"]: row["amount"] for row in page["by_category"]}
    assert set(rows) == {a, b, None}
    expected = {
        a: {"jc": "45.75", "material": "121.15", "mechanical": "158.97"},
        b: {"jc": "5.05", "material": "-99.90", "mechanical": "-20.50"},
        None: {"jc": "0.00", "material": "3.10", "mechanical": "0.00"},
    }
    assert company == {"jc": "50.80", "material": "24.35", "mechanical": "138.47"}
    for project_id, row in rows.items():
        for category, column in CATEGORIES.items():
            breakdown = supplier_response(client, category, project_id or 0)
            reference = Decimal(row[column])
            assert reference == Decimal(expected[project_id][category])
            if project_id in total_rows:
                assert reference == total_rows[project_id][column]
            assert Decimal(breakdown["total_debt"]) == reference
            assert sum(Decimal(item["amount"]) for item in breakdown["items"]) - reference == Decimal("0.00")
    for category in CATEGORIES:
        breakdown = supplier_response(client, category)
        assert Decimal(breakdown["total_debt"]) == Decimal(company[category])
        assert sum(Decimal(item["amount"]) for item in breakdown["items"]) == Decimal(company[category])

    jc = supplier_response(client, "jc", a)["items"]
    assert [(item["supplier"], item["amount"]) for item in jc] == [("联合", "50.00"), ("未填供应商", "-4.25")]
    material = supplier_response(client, "material", a)
    assert material["hidden_zero_count"] == 1
    assert material["items"][-1] == {"supplier": OPENING, "amount": "20.11", "is_opening": True}
    material_company = supplier_response(client, "material")
    assert material_company["hidden_zero_count"] == 2
    assert all(item["supplier"] != "联合" for item in material_company["items"])
    mech = supplier_response(client, "mechanical", a)
    assert [(item["supplier"], item["amount"]) for item in mech["items"]] == [
        ("抵销", "-1.01"), ("联合", "-30.03"), (OPENING, "190.01"),
    ]
    assert client.get("/api/m05/debt/suppliers", params={"category": "other"}).status_code == 422


def test_supplier_export_excel_order_numeric_totals_and_notes(client, sample):
    a, b = sample
    response = client.post("/api/m05/debt/export-by-supplier", json={"project_ids": [b, a, a]})
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert unquote(response.headers["X-Export-Filename"]).startswith("按供应商欠款_")
    wb = openpyxl.load_workbook(BytesIO(response.content))
    try:
        ws = wb.active
        rows = list(ws.values)
        assert rows[0] == ("项目", "供应商", "集采欠款", "辅材欠款", "机械欠款", "欠款合计")
        assert rows[1:9] == [
            ("乙", "=普通供应商", 0, 0.13, 0, 0.13),
            ("乙", "未填供应商", 0, 0, -20.50, -20.50),
            ("乙", "联合", 5.05, -100.03, 0, -94.98),
            ("甲", "联合", 50, 100.03, -30.03, 120),
            ("甲", "抵销", 0, 1.01, -1.01, 0),
            ("甲", "未填供应商", -4.25, 0, 0, -4.25),
            ("甲", OPENING, 0, 20.11, 190.01, 210.12),
            ("合计", None, 50.80, 21.25, 138.47, 210.52),
        ]
        assert ws["B2"].data_type == "s"
        assert all(cell.data_type == "n" for row in ws.iter_rows(
            min_row=2, max_row=9, min_col=3, max_col=6) for cell in row)
        footer = "\n".join(row[0] for row in rows[9:] if row[0])
        assert "项目供应商行 1 条" in footer
        assert "合同原始供应商" in footer
        assert OPENING in footer
        assert "自 2025-12 起取付款通知书" in footer
    finally:
        wb.close()

    for ids in ([], [max(a, b) + 100]):
        failure = client.post("/api/m05/debt/export-by-supplier", json={"project_ids": ids})
        assert failure.status_code == 200
        assert failure.json()["ok"] is False
        assert failure.json()["message"]
