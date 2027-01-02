import runpy
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text

from app.core.db import session_scope
from app.mod03_notice import list_view, notice_pay_actions, plan_audit_methods
from app.mod03_notice.models import PaymentNotice
from app.mod05_flow import repository as flows, router
from app.mod11_jc import api, repository as R, service as S
from app.mod11_jc.models import TAG_IN, TAG_OUT
from tests.test_acc_jc_pay_link import _contract, _project

pytestmark = pytest.mark.db


@pytest.fixture
def case(rollback_db, monkeypatch):
    with session_scope() as s:
        monkeypatch.setattr(router, "session_scope", lambda: nullcontext(s))
        monkeypatch.setattr(api, "session_scope", lambda: nullcontext(s))
        p = _project(s, "__分配测试__")
        a = _contract(s, project_id=p.id, amount="30000")
        b = _contract(s, project_id=p.id, amount="50000")
        a.contract_no, b.contract_no = "ALLOC-A", "ALLOC-B"
        a.payment_method = "银行承兑"
        for c in (a, b):
            c.payment_term = "90±10天"
            R.insert_invoice(s, contract_id=c.id, kind="supplier", invoice_date="2026-10-01", amount=c.contract_amt)
        n = PaymentNotice(ph_id="__alloc__", bill_no="__alloc__", category="jc", ownership_id=p.id,
                          approve_status="已批", amount_approved=60000, stat_paid=0)
        s.add(n)
        s.flush()
        yield s, n, a, b


def split(n, a, b, first="30000", last="30000"):
    return api.api_link(api.LinkIn(notice_id=n.id, allocations=[
        api.LinkAllocationIn(contract_id=a.id, amount=first), api.LinkAllocationIn(contract_id=b.id, amount=last)]))


def test_replace_and_validate(case):
    s, n, a, b = case
    n.amount_approved = Decimal("80000")
    n.jc_supplier = a.supplier
    s.flush()
    assert S.auto_link_plan(s, [n.id], payables=[])[0].outcome.target is None
    n.amount_approved = Decimal("60000")
    assert S.act_link_notice(s, notice_id=n.id, contract_id=a.id)["changed"]
    assert not split(n, a, a)["ok"]
    assert not split(n, a, b, "29999")["ok"]
    b.supplier = "其他"
    assert not split(n, a, b)["ok"]
    a.supplier = b.supplier = " "
    assert not split(n, a, b)["ok"]
    a.supplier = b.supplier = "业祥"
    b.tag = TAG_OUT
    assert not split(n, a, b)["ok"]
    b.tag = TAG_IN
    b.project_id = _project(s, "__其他项目__").id
    assert not split(n, a, b)["ok"]
    assert R.links_by_notice(s, [n.id])[n.id] == [a.id]
    b.project_id = a.project_id
    assert split(n, a, b)["contract_ids"] == [a.id, b.id]
    assert not split(n, a, b)["changed"]
    assert split(n, a, b, "40000", "20000")["changed"]
    rec = S.link_recommendations(s, n.id, supplier="其他")
    assert rec["current_links"] == [{"contract_id": a.id, "alloc_order": 1, "alloc_amount": "40000.00"},
                                    {"contract_id": b.id, "alloc_order": 2, "alloc_amount": "20000.00"}]
    assert {r["id"] for r in rec["rows"]} == {a.id, b.id}
    assert S.auto_link_plan(s, [n.id])[0].outcome.rule_code == "already_linked"
    shrink = S.act_link_notice(s, notice_id=n.id, allocations=[{"contract_id": a.id}])
    assert shrink["changed"] and "改为仅关联" in shrink["message"]
    assert [(p.contract_id, p.alloc_amount, p.alloc_order) for p in R.payments_of_notice(s, n.id)] == [(a.id, None, 0)]
    assert S.act_link_notice(s, notice_id=n.id, allocations=[{"contract_id": b.id}])["changed"]
    assert [(p.contract_id, p.alloc_amount, p.alloc_order) for p in R.payments_of_notice(s, n.id)] == [(b.id, None, 0)]
    assert split(n, b, a)["contract_ids"] == [b.id, a.id]
    assert S.act_unlink_notice(s, notice_id=n.id)["ok"]
    assert not R.payments_of_notice(s, n.id) and n.jc_auto_link_blocked and n.jc_supplier == "业祥"


def test_payment_and_revoke(case):
    s, n, a, b = case
    assert split(n, a, b)["ok"]
    flows.create_flow(s, notice_id=n.id, project_id=a.project_id, amount=40000, pay_date="2026-10-02")
    first = S.build_detail(s, a.id)
    assert first is not None and first["pay_sum"] == 30000
    detail = S.build_detail(s, b.id)
    assert detail is not None
    assert (detail["pay_sum"], detail["debt"]) == (10000, 40000)
    assert detail["payment_display_rows"][0]["display_kind"] == "flow"
    tail = flows.create_flow(s, notice_id=n.id, project_id=a.project_id, amount=20000, pay_date="2026-10-03")
    assert R.payments_of(s, a.id)[0]["date"] == "2026-10-02"
    n2 = PaymentNotice(ph_id="__alloc2__", category="jc", ownership_id=a.project_id, amount_approved=20000)
    s.add(n2)
    s.flush()
    assert S.act_link_notice(s, notice_id=n2.id, contract_id=b.id)["ok"]
    flows.create_flow(s, notice_id=n2.id, project_id=a.project_id, amount=20000, pay_date="2026-10-04")
    detail = api.api_detail(b.id)["data"]
    assert (detail["pay_sum"], detail["debt"]) == ("50000.00", "0.00")
    assert [(r["amount"], r["is_split"], r["display_kind"]) for r in detail["payment_display_rows"]] == [
        ("10000.00", True, "flow"), ("20000.00", True, "flow"), ("20000.00", False, "flow")]
    effect = router.api_revoke(tail.id, reason="撤销尾款", changed_by="测试")["jc_effect"]
    assert effect["contracts"] == [
        {"contract_id": a.id, "contract_no": a.contract_no, "before": "30000.00", "after": "30000.00"},
        {"contract_id": b.id, "contract_no": b.contract_no, "before": "50000.00", "after": "30000.00"}]
    remaining = S.build_detail(s, b.id)
    assert remaining is not None and remaining["debt"] == 20000


def test_context_audit_and_drift(case):
    s, n, a, b = case
    assert split(n, a, b)["ok"]
    ctx = S.payment_contexts(s, [n.id], "2026-10-04")[n.id]
    assert ctx["contract_payment_method"] == "银行承兑" and not ctx["method_conflict"]
    assert [w["contract_id"] for w in ctx["term_warnings"]] == [a.id, b.id]
    assert ctx["term_warning"] == ctx["contracts"][0]["term_warning"]
    assert ctx["contract_amounts"] == {"settlement": "80000.00", "paid": "0.00"}
    conn = s.connection()
    assert R.plan_audit_contexts(conn)[n.id]["payment_method"] == "银行承兑"
    b.payment_method = "现汇"
    n.amount_approved = Decimal("61000")
    b.tag = TAG_OUT
    s.flush()
    ctx = S.payment_contexts(s, [n.id])[n.id]
    assert ctx["method_conflict"] and not ctx["contract_payment_method"]
    row = list_view.build_rows(s, notice_ids=[n.id])[0]
    assert row.has_link and row.link_count == 2
    assert row.jc_contract_warning == ""
    assert "审批金额" in row.jc_link_warning and "不纳入" in row.jc_link_warning
    contract = R.plan_audit_contexts(conn)[n.id]
    assert contract["method_conflict"] and contract["contract_no"] == "ALLOC-A、ALLOC-B"
    assert [c["alloc_amount"] for c in contract["contracts"]] == ["30000.00", "30000.00"]
    change = dict(id=n.id, bill_no=n.bill_no, ownership_id=n.ownership_id, source_row=1, old="", new="现汇",
                  approved="61000", paid="0", flow_amount="61000", planned_amount="500", jc_contract=contract)
    preview = dict(schema=1, changes=[change], source_sha256="a"*64, snapshot=dict(database_fingerprint="b"*64))
    plan_audit_methods.validate_changes(preview)
    with pytest.raises(ValueError, match="多合同付款方式冲突"):
        plan_audit_methods.apply_changes(conn, preview)
    change["method_exception_confirmed"] = True
    plan_audit_methods.apply_changes(conn, preview)
    s.refresh(n)
    assert n.planned_pay_method == "现汇"
    n.excluded = True
    s.flush()
    cleared = notice_pay_actions.payment_context(s, ids=[n.id], pay_date="2026-10-04")["rows"][0]
    assert cleared["method_conflict"] and cleared["notice_paid"] == "0.00"
    assert not cleared["term_warnings"] and cleared["term_warning"] is None
    assert all(c["term_warning"] is None for c in cleared["contracts"])


def test_migration_and_audit_trigger(case):
    s, n, a, b = case
    conn = s.connection()
    migration = runpy.run_path(str(Path(__file__).parents[1] / "alembic/versions/jcalloc270101_jc_notice_allocations.py"))
    with Operations.context(MigrationContext.configure(conn)):
        migration["downgrade"]()
        assert "alloc_amount" not in {c["name"] for c in inspect(conn).get_columns("jc_payment")}
        migration["upgrade"]()
        assert split(n, a, b)["ok"]
        with pytest.raises(RuntimeError, match="多合同"):
            migration["downgrade"]()
        row = R.payments_of_notice(s, n.id)[0]
        row.alloc_amount = Decimal("30001")
        s.flush()
        assert S.act_unlink_notice(s, notice_id=n.id)["ok"]
        actions = conn.execute(text("SELECT action, after_data->>'alloc_amount' FROM audit_log "
                                    "WHERE table_name='jc_payment' AND row_pk=:pk ORDER BY id"), {"pk": str(row.id)}).all()
        assert actions == [("INSERT", "30000.00"), ("UPDATE", "30001.00"), ("DELETE", None)]
        migration["downgrade"]()
        assert {c["name"] for c in inspect(conn).get_unique_constraints("jc_payment")} == {"uq_jc_payment_notice"}
        migration["upgrade"]()
