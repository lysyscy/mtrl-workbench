"""Properties of persisted notice edits, payment batches, and monthly ledgers."""

from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal

import pytest

pytestmark = pytest.mark.db
from hypothesis import HealthCheck, given, settings, strategies as st
from sqlalchemy import select

from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects.models import Project
from app.mod03_notice.models import NoticeStatLog, PaymentNotice
from app.mod03_notice.notice_amounts import save_amount
from app.mod03_notice.notice_pay_actions import apply_batch_pay
from app.mod05_flow import service
from app.mod05_flow.models import OpeningBalance, PaymentFlow
from app.mod05_flow.router import api_revoke
from app.mod06_proc.repository import save_mech
from app.mod11_jc import service as contracts
from app.mod11_jc.models import JcContract
from app.report_export.ledger_export import ledger_spec


db_examples = settings(
    max_examples=12,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


@contextmanager
def example_savepoint(connection):
    # constraint: rollback_db binds every session_scope to this connection, even across commits.
    savepoint = connection.begin_nested()
    try:
        yield
    finally:
        assert savepoint.is_active
        savepoint.rollback()


def persisted_columns(row):
    return {column.key: deepcopy(getattr(row, column.key)) for column in row.__table__.columns}


def yuan(cents):
    return Decimal(cents).scaleb(-2)


def cents(value):
    return Decimal(str(value)) * 100


def _project(session, name):
    project = Project(project_type="normal", warehouse_name=name, name_full=name, disp=name)
    session.add(project)
    session.flush()
    return project


@db_examples
@given(
    target=st.sampled_from(["amount_approved", "stat_settle", "stat_paid"]),
    source=st.booleans(),
    base=st.integers(4, 250_000),
    at_limit=st.booleans(),
    remark=st.text(alphabet="甲乙复核供货、，123", min_size=1, max_size=20),
)
def test_amount_edit_changes_only_the_selected_persisted_fact(
    rollback_db, target, source, base, at_limit, remark
):
    with example_savepoint(rollback_db), session_scope() as session:
        project = _project(session, "金额性质仓")
        manual = target == "amount_approved" or not source
        row = PaymentNotice(
            ph_id="MANUAL-property-cell" if manual else "property-cell",
            is_manual=manual, bill_no="性质-01", doc_date="2025-12-05",
            ownership_id=project.id, project_name="原项目名称", category="material",
            fields={"BillName": "供货单", "Remark": remark, "Evidence": {"line": 3}},
            amount_approved=yuan(base), stat_settle=yuan(base - 1), stat_paid=yuan(base - 2),
        )
        session.add(row)
        session.flush()
        notice_id = row.id
        session.add_all([
            PaymentFlow(
                notice_id=notice_id, project_id=project.id, flow_no=f"cell-flow-{index}",
                amount=yuan(base - index), pay_date="2025-12-06", pay_method="现汇",
                status=status, remark=remark, created_by="原付款人",
                revoke_reason="已撤回" if status == "revoked" else "",
            )
            for index, status in enumerate(("effective", "revoked"), start=1)
        ])
        session.flush()

        def snapshot():
            session.flush()
            session.expire_all()
            return (
                persisted_columns(session.get(PaymentNotice, notice_id)),
                [persisted_columns(flow) for flow in session.scalars(
                    select(PaymentFlow).where(PaymentFlow.notice_id == notice_id).order_by(PaymentFlow.id)
                )],
                [persisted_columns(log) for log in session.scalars(
                    select(NoticeStatLog).where(NoticeStatLog.notice_id == notice_id).order_by(NoticeStatLog.id)
                )],
            )

        before, payments, logs = snapshot()
        assert len(payments) == 2 and logs == []
        if target == "amount_approved":
            value = base - 1 if at_limit else base + 1
            rejected = base - 2
        else:
            value = base if at_limit else 0
            rejected = base + 1
        receipt = save_amount(session, notice_id, field=target, value=yuan(value), changed_by="更正人")
        assert receipt["changed"]
        saved, actual_payments, traces = snapshot()
        assert saved == {**before, target: yuan(value)}
        assert actual_payments == payments
        if target == "amount_approved":
            assert traces == []
        else:
            assert [(r["field"], r["before_amount"], r["after_amount"], r["changed_by"]) for r in traces] == [
                (target, before[target], yuan(value), "更正人")
            ]

        assert not save_amount(session, notice_id, field=target, value=yuan(value), changed_by="复核人")["changed"]
        assert snapshot() == (saved, payments, traces)
        with pytest.raises(MustReportError):
            save_amount(session, notice_id, field=target, value=yuan(rejected), changed_by="复核人")
        if not manual:
            with pytest.raises(MustReportError):
                save_amount(session, notice_id, field="amount_approved", value=yuan(base + 1), changed_by="复核人")
        assert snapshot() == (saved, payments, traces)


@db_examples
@given(
    caps=st.tuples(*(st.integers(2, 200_000) for _ in range(3))),
    order=st.permutations((0, 1)),
    invalid=st.sampled_from(["missing", "excluded", "withdrawn", "unapproved", "unlinked", "over-cap", "zero"]),
    remark=st.text(alphabet="代付复核甲乙、123", min_size=1, max_size=16),
)
def test_overlapping_batch_payments_and_undo_follow_the_cent_ledger(
    rollback_db, caps, order, invalid, remark
):
    linked_index = order[0]
    manual_payment = caps[2] + 1
    with example_savepoint(rollback_db):
        with session_scope() as session:
            project_id = _project(session, "付款性质仓").id
            notices = [
                PaymentNotice(
                    ph_id=f"property-pay-{index}", ownership_id=project_id,
                    category="jc" if index == linked_index or (index == 2 and invalid == "unlinked") else "material",
                    approve_status="未批" if index == 2 and invalid == "unapproved" else "已批",
                    excluded=index == 2 and invalid == "excluded",
                    i8_revoked=index == 2 and invalid == "withdrawn",
                    amount_approved=yuan(cap), stat_paid=0,
                )
                for index, cap in enumerate(caps)
            ]
            session.add_all(notices)
            session.flush()
            ids = [notice.id for notice in notices]
            contract = JcContract(project_id=project_id, contract_no="PROPERTY-PAY", supplier="性质供应商")
            session.add(contract)
            session.flush()
            contract_id = contract.id
            assert contracts.act_link_notice(session, notice_id=ids[linked_index], contract_id=contract_id)["ok"]
            assert contracts.act_add_payment(
                session, contract_id=contract_id, date="2026-01-05", amount=str(yuan(manual_payment)),
            )["ok"]

        cap_by_id = dict(zip(ids, caps, strict=True))
        a, b = [ids[index] for index in order]
        blocked = ids[2]
        ledger = []

        def pay(selected, amounts, request, *, accepts=True):
            with session_scope() as session:
                args = dict(
                    ids=selected, drafts={key: {"amount": yuan(amount)} for key, amount in amounts.items()},
                    pay_date="2026-01-06", remark=remark, request_id=request,
                )
                if not accepts:
                    with pytest.raises(MustReportError):
                        apply_batch_pay(session, **args)
                    return
                created, _ = apply_batch_pay(session, **args)
                assert created == list(dict.fromkeys(selected))

        def check_ledger():
            with session_scope() as session:
                flows = list(session.scalars(select(PaymentFlow).order_by(PaymentFlow.id)))
                assert [(f.notice_id, cents(f.amount), f.request_id, f.status) for f in flows] == ledger
                assert all(f.project_id == project_id and f.remark == remark for f in flows)
                paid = {
                    key: sum(amount for nid, amount, _, status in ledger if nid == key and status == "effective")
                    for key in ids
                }
                assert {key: cents(session.get(PaymentNotice, key).stat_paid) for key in ids} == paid
                assert cents(contracts.notice_payment_effect(session, a)["pay_sum"]) == manual_payment + paid[a]
                return [flow.id for flow in flows]

        first = {a: cap_by_id[a] // 2, b: cap_by_id[b] // 2}
        pay([a, b, a], first, "property-first")
        ledger.extend((key, first[key], "property-first", "effective") for key in (a, b))
        first_flow, _ = check_ledger()
        pay([a, b, a], first, "property-first", accepts=False)
        check_ledger()

        invalid_id = -1 if invalid == "missing" else blocked
        invalid_amount = cap_by_id[blocked] + 1 if invalid == "over-cap" else int(invalid != "zero")
        pay([b, invalid_id, b], {b: 1, invalid_id: invalid_amount}, "property-rejected", accepts=False)
        check_ledger()

        receipt = api_revoke(first_flow, reason="性质测试撤销", changed_by="复核人")["jc_effect"]
        assert receipt["contract_id"] == contract_id and not receipt["protected"]
        assert (cents(receipt["before"]), cents(receipt["after"])) == (manual_payment + first[a], manual_payment)
        ledger[0] = (a, first[a], "property-first", "revoked")
        check_ledger()
        pay([b, a, b], {}, "property-second")
        ledger.extend([
            (b, cap_by_id[b] - first[b], "property-second", "effective"),
            (a, cap_by_id[a], "property-second", "effective"),
        ])
        check_ledger()


@db_examples
@given(
    amounts=st.lists(st.integers(1, 80_000), min_size=8, max_size=8),
    year=st.integers(2022, 2025),
    include_extra_undated=st.booleans(),
)
def test_historical_manual_and_undated_payments_keep_all_normal_months(
    rollback_db, amounts, year, include_extra_undated
):
    early, middle, late = f"{year}-12", f"{year + 1}-01", f"{year + 1}-02"
    with example_savepoint(rollback_db), session_scope() as session:
        projects = [_project(session, f"历史性质仓{i}") for i in range(2)]
        expected = {}
        for index, project in enumerate(projects):
            for side, category in enumerate(("material", "mechanical")):
                offset = 2 * index + side
                settle, paid = amounts[offset] + offset, amounts[offset + 4] + offset
                undated_parts = [paid, paid + 1] if include_extra_undated else [paid]
                notice_dates = [(f"{early}-05", paid, False), (f"{late}-03", paid + 2, False)]
                notice_dates += [("", amount, False) for amount in undated_parts] + [("", 999_999, True)]
                for n, (date, pay, excluded) in enumerate(notice_dates):
                    session.add(PaymentNotice(
                        ph_id=f"property-history-{offset}-{n}", ownership_id=project.id,
                        category=category, doc_date=date, stat_settle=yuan(settle), stat_paid=yuan(pay),
                        excluded=excluded,
                    ))
                for n in range(2):
                    session.add(OpeningBalance(
                        category=category, project_id=project.id, cutoff_ym=middle, entry_kind="manual",
                        settle_amount=yuan(settle + n), paid_amount=yuan(paid + n), remark=f"历史{n}",
                    ))
                if category == "mechanical":
                    for month in (early, late):
                        save_mech(session, warehouse=project.warehouse_name, ym=month,
                                  values={"mech_2": yuan(settle), "mech_3": yuan(1)})
                historical_mechanical = category == "mechanical" and year < 2025
                monthly_settle = settle + int(historical_mechanical)
                expected[project.id, category] = {
                    ("month", early, ""): (monthly_settle, paid),
                    ("month", late, ""): (monthly_settle, paid + 2),
                    ("undated", "", ""): (0, sum(undated_parts)),
                    ("manual", middle, "历史0"): (settle, paid),
                    ("manual", middle, "历史1"): (settle + 1, paid + 1),
                }
        session.flush()
        session.expire_all()
        for project in projects:
            for side in service.build_ledger(session, project_id=project.id, end_ym=late)["sides"]:
                rows = side["display_rows"]
                actual = {(r["row_kind"], r["month"], r["remark"]): (cents(r["other_expense"]), cents(r["payment"]))
                          for r in rows}
                facts = expected[project.id, side["category"]]
                assert actual == facts and len(rows) == len(facts)
                settle = sum(s for s, _ in facts.values())
                paid = sum(p for _, p in facts.values())
                sheet = "辅材" if side["category"] == "material" else "机械"
                assert ledger_spec(sheet, side, display=project.disp)["tail"][0][1] == {
                    "C": yuan(settle), "D": yuan(paid), "E": yuan(settle - paid),
                }
