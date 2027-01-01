"""通知书金额单格写入、余额回执与统计留痕。"""
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import identity
from app.mod03_notice import notice_api_router as routes
from app.mod03_notice.models import NoticeStatLog
from app.mod05_flow.service import build_debt_live
from tests.test_ledger_opening_range import notice, project
from tests.test_proc_split_cutoffs import session as session

pytestmark = pytest.mark.db
URL = "/api/m03/actions/amount"


@pytest.fixture
def client(session, monkeypatch):
    app = FastAPI()
    app.include_router(routes.api_router)
    app.dependency_overrides[routes.get_session] = lambda: session
    monkeypatch.setattr(identity, "current_operator", lambda: "金额测试")
    with TestClient(app) as api:
        yield api


@pytest.fixture
def row(session):
    p = project(session, "__amount_api__")
    item = notice(session, p, "material", "2026-01-10", 40)
    item.amount_approved = Decimal("120.00")
    item.is_manual = True
    session.flush()
    return item


def logs(session, row):
    return session.scalars(select(NoticeStatLog).where(NoticeStatLog.notice_id == row.id)).all()


@pytest.mark.parametrize(("field", "before", "after", "delta"), [
    ("stat_settle", "100.00", "80.00", -20),
    ("stat_paid", "40.00", "70.00", -30),
    ("amount_approved", "120.00", "150.00", 0),
])
def test_amount_change_and_retry(session, client, row, field, before, after, delta):
    total = Decimal(build_debt_live(session)["total"])
    payload = {"notice_id": row.id, "field": field, "value": after}
    receipt = client.post(URL, json=payload).json()
    assert receipt["ok"] is True and receipt["changed"] is True
    assert (receipt["notice_id"], receipt["field"]) == (row.id, field)
    assert (receipt["before"], receipt["after"]) == (before, after)
    session.refresh(row)
    assert getattr(row, field) == Decimal(after)
    if delta:
        assert f"合计 {total + delta:.2f}" in receipt["message"]
        trace, = logs(session, row)
        assert (trace.field, trace.changed_by) == (field, "金额测试")
        assert (trace.before_amount, trace.after_amount) == (Decimal(before), Decimal(after))
    repeated = client.post(URL, json=payload).json()
    assert repeated["ok"] is True and repeated["changed"] is False
    assert len(logs(session, row)) == (1 if delta else 0)


@pytest.mark.parametrize(("field", "value", "manual", "reason"), [
    ("stat_settle", "121", True, "审批金额"),
    ("stat_paid", "121", True, "审批金额"),
    ("amount_approved", "90", True, "审批金额"),
    ("amount_approved", "150", False, "i8"),
    ("amount_paid", "10", True, "请选择"),
])
def test_rejected_amount_preserves_row(session, client, row, field, value, manual, reason):
    row.is_manual = manual
    session.flush()
    receipt = client.post(URL, json={"notice_id": row.id, "field": field, "value": value}).json()
    assert receipt["ok"] is False and receipt["changed"] is False
    assert reason in receipt["message"]
    session.refresh(row)
    assert (row.amount_approved, row.stat_settle, row.stat_paid, row.amount_paid) == (120, 100, 40, 0)
    assert not logs(session, row)


def test_missing_notice_and_retired_stat_route(client):
    payload = {"notice_id": 2147483647, "field": "stat_paid", "value": "10"}
    receipt = client.post(URL, json=payload).json()
    assert receipt["ok"] is False and receipt["changed"] is False
    assert "不存在" in receipt["message"]
    assert client.post("/api/m03/actions/stat", json=payload).status_code == 404
