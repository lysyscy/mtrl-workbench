"""机械在新旧口径交界处逐月取数，历史覆盖同步进入公司及项目欠款。"""
from decimal import Decimal

import pytest

pytestmark = pytest.mark.db
from sqlalchemy import text

from app.core.errors import MustReportError
from app.mod01_projects.models import Project
from app.mod03_notice.models import PaymentNotice
from app.mod05_flow import history, service
from app.mod05_flow.models import CATEGORY_MECH, OpeningBalance
from app.mod06_proc import repository
from tests.test_proc_split_cutoffs import session as session


def test_mechanical_settlement_switch_and_history_override(session):
    project = Project(project_type="normal", name_full="普康", warehouse_name="_tail273_warehouse")
    session.add(project)
    session.flush()
    for month, values in (
        ("2025-10", {"mech_2": 100}),
        ("2025-11", {"mech_1": 700, "mech_2": 52600, "mech_3": 33000, "mech_4": 51067.96, "mech_5": 32266.02}),
        ("2025-12", {"mech_2": 900000}),
        ("2026-02", {"mech_3": 800000}),
    ):
        repository.save_mech(session, ym=month, warehouse=project.warehouse_name,
                             values=values, project_id=project.id)

    for number, doc_date, settle, paid, excluded in (
        (1, "2025-11-15", "999999", "5000", False),
        (2, "2025-12-01", "110.10", "10.05", False),
        (3, "2025-12-31", "220.20", "20.15", False),
        (4, "2025-12-31", "444444", "9999", True),
        (5, "", "999999", "12.00", False),
    ):
        session.add(PaymentNotice(ph_id=f"_tail273_{number}", doc_date=doc_date, category=CATEGORY_MECH,
                                  ownership_id=project.id, stat_paid=Decimal(paid),
                                  stat_settle=Decimal(settle), excluded=excluded, fields={}))
    record_id = session.scalar(text("""
        INSERT INTO opening_balance (project_id, category, cutoff_ym, entry_kind,
            settle_amount, paid_amount, remark, created_at)
        VALUES (:project_id, 'mechanical', '2025-11', 'month', 0, 4000, '', now())
        RETURNING id
    """), {"project_id": project.id})
    session.flush()

    def ledger_rows():
        data = service.build_ledger(session, project_id=project.id)
        return next(side["rows"] for side in data["sides"] if side["category"] == CATEGORY_MECH)

    def assert_debt(expected):
        facts = service.assemble_debt_facts(session)
        amount = next(item["amount"] for item in service.build_debt_live(session, facts=facts)["by_category"]
                      if item["category"] == CATEGORY_MECH)
        [row] = service.total_debt_rows(session, facts=facts, order=[project.warehouse_name])["items"]
        assert Decimal(amount) == row["mech"] == Decimal(expected)
        assert sum(Decimal(row["debt"]) for row in ledger_rows()) == Decimal(expected)

    assert [(row["month"], row["other_expense"], row["payment"]) for row in ledger_rows()] == [
        ("", "0.00", "12.00"),
        ("2025-10", "100.00", "0.00"),
        ("2025-11", "85600.00", "4000.00"),
        ("2025-12", "330.30", "30.20"),
    ]
    assert_debt("81988.10")

    def save_month(month, settle, paid):
        row = next(row for row in ledger_rows() if row["month"] == month)
        return history.save(session, {
            "id": row["record_id"], "project_id": project.id, "category": CATEGORY_MECH, "cutoff_ym": month,
            "entry_kind": "month", "settle_amount": settle, "paid_amount": paid, "remark": "已核对",
        }, row["token"])

    assert save_month("2025-11", "85600", "4100")["id"] == record_id
    assert session.get(OpeningBalance, record_id).entry_kind == "month"
    repository.save_mech(session, ym="2025-11", warehouse=project.warehouse_name, values={"mech_2": 53000})
    assert_debt("82288.10")

    assert save_month("2025-11", "280000", "4100")["id"] == record_id
    repository.save_mech(session, ym="2025-11", warehouse=project.warehouse_name, values={"mech_2": 1})
    assert_debt("276288.10")

    assert save_month("2025-11", "0", "4100")["id"] == record_id
    assert session.get(OpeningBalance, record_id).settle_amount == 0
    assert_debt("-3711.90")
    assert save_month("2025-10", "25.50", "0")["ok"]
    assert_debt("-3786.40")
    with pytest.raises(MustReportError, match="2025-11"):
        save_month("2025-12", "500", "30.20")
