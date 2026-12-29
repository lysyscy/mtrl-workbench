"""Refresh and restore operations respect the identity and scope of existing records."""

import pytest
pytestmark = pytest.mark.db

from contextlib import nullcontext
from unittest.mock import patch

from hypothesis import given, settings, strategies as st
from sqlalchemy import select

from app.core.db import session_scope
from app.mod01_projects import repository as projects
from app.mod01_projects.archive import plan_archive
from app.mod01_projects.models import Project
from app.mod02_i8.router import sync_warehouses
from app.mod03_notice.models import PaymentNotice
from app.mod03_notice.notice_api_router import DetachIn, IdsIn, api_exclude, api_restore
from app.mod08_inv.models import InvAdjustment, InvDetail
from app.mod08_inv.repository import save_adjustment, upsert_details
from app.mod11_jc.fetch_service import run_fetch
from app.mod11_jc.models import JcContract

from tests.test_payment_ledger_properties import cents, db_examples, example_savepoint, persisted_columns, yuan


@db_examples
@given(
    starting=st.integers(1, 550_000),
    increase=st.integers(1, 900),
    seq=st.integers(1, 50),
    retained=st.booleans(),
)
def test_warehouse_refreshes_keep_foreign_rows_and_adjustments_and_commute(
    rollback_db, starting, increase, seq, retained
):
    period, previous = "2025-11", "2025-10"
    a, b = "库存性质甲仓", "库存性质乙仓"
    warehouses = {a: starting, b: starting + 1}
    first, adjusted, removed, incoming = map(str, range(seq, seq + 4))

    def source(month, warehouse, entries):
        return [dict(ym=month, warehouse_name=warehouse, doc_no="SAME-VOUCHER", seq=key,
                     amount=yuan(amount), material_name=f"材料{key}")
                for key, amount in entries.items()]

    def snapshot(month, warehouse):
        with session_scope() as session:
            rows = list(session.scalars(select(InvDetail).where(
                InvDetail.ym == month, InvDetail.warehouse_name == warehouse,
            )))
            ids = [row.id for row in rows]
            adjustments = list(session.scalars(select(InvAdjustment).where(InvAdjustment.row_id.in_(ids))))
            return (
                {row.seq: persisted_columns(row) for row in rows},
                {row.row_id: persisted_columns(row) for row in adjustments},
            )

    with example_savepoint(rollback_db):
        with session_scope() as session:
            for month, warehouse in ((period, a), (period, b), (previous, b)):
                start = warehouses[warehouse]
                initial = {first: start, adjusted: start + 10, removed: start + 20}
                session.add_all(InvDetail(**row) for row in source(month, warehouse, initial))
                session.flush()
                row_id = session.scalar(select(InvDetail.id).where(
                    InvDetail.ym == month, InvDetail.warehouse_name == warehouse, InvDetail.seq == adjusted,
                ))
                assert row_id is not None
                save_adjustment(session, row_id=row_id, new_amount=yuan(start + 50),
                                remark="原人工调整", operator="库存复核人")

        older = snapshot(previous, b)
        baseline = {warehouse: snapshot(period, warehouse) for warehouse in warehouses}
        orders = []
        for order in ((b, a), (a, b)):
            with example_savepoint(rollback_db):
                end = {}
                for warehouse in order:
                    start = warehouses[warehouse]
                    new = {first: start + increase, incoming: start + 100}
                    if retained:
                        new[adjusted] = start + 110
                    for attempt in range(2):
                        with session_scope() as session:
                            result = upsert_details(session, ym=period, warehouse=warehouse,
                                                    rows=source(period, warehouse, new))
                        current = snapshot(period, warehouse)
                        if attempt == 0:
                            end[warehouse] = current
                        else:
                            assert result["inserted"] == result["deleted"] == 0
                            assert current == end[warehouse]
                    rows, adjustments = current
                    expected = {adjusted: start + 10} | new
                    assert {key: cents(row["amount"]) for key, row in rows.items()} == expected
                    assert rows[first]["id"] == baseline[warehouse][0][first]["id"]
                    assert rows[adjusted]["id"] == baseline[warehouse][0][adjusted]["id"]
                    assert adjustments == baseline[warehouse][1]
                    if not retained:
                        assert rows[adjusted] == {**baseline[warehouse][0][adjusted], "missing_in_i8": True}
                    else:
                        assert rows[adjusted]["missing_in_i8"] is False
                    neighbor = b if warehouse == a else a
                    assert snapshot(period, neighbor) == end.get(neighbor, baseline[neighbor])
                    assert snapshot(previous, b) == older
                orders.append({warehouse: {
                    key: (row["amount"], row["material_name"]) for key, row in rows.items()
                } for warehouse, (rows, _) in end.items()})
        assert orders[0] == orders[1]


@db_examples
@given(
    day=st.integers(1, 28),
    amount=st.integers(1, 650_000),
    locked=st.integers(0, 1),
    order=st.permutations((0, 1)),
)
def test_contract_refetch_updates_approval_without_replacing_locked_dates(
    rollback_db, day, amount, locked, order
):
    names = ["合同性质甲项目", "合同性质乙项目"]
    numbers = ["PBT-C-01", "PBT-C-02"]
    manual_date, new_date = f"2025-10-{day:02}", f"2025-12-{day:02}"

    def fetch(indices, *, stage):
        rows = [
            {"contract_no": numbers[i], "project_name": names[i], "supplier_name": f"供应商{i}-{stage}",
             "bill_name": f"合同证据{i}-{stage}", "material_name": "抓取材料",
             "sign_date": new_date if stage else "2025-11-01", "contract_amt": str(yuan(amount + i + stage)),
             "approve_status": "已批" if stage else "未批"}
            for i in indices
        ]
        return run_fetch(confirmed=True, client_factory=object, fetch=lambda client: rows,
                         loaders=(list, list))

    with example_savepoint(rollback_db):
        with session_scope() as session:
            ids = [projects.create_project(session, project_type="normal", name_full=name,
                                           warehouse_name=f"{name}仓").id for name in names]
        initial = fetch(order, stage=0)
        assert initial["ok"] and initial["stats"]["inserted"] == 2
        with session_scope() as session:
            existing = {row.contract_no: row for row in session.scalars(select(JcContract))}
            assert len(existing) == 2
            assert {row.approve_status for row in existing.values()} == {"未审批"}
            before_ids = {number: row.id for number, row in existing.items()}
            existing[numbers[locked]].contract_date = manual_date
            existing[numbers[locked]].contract_date_locked = True
            existing[numbers[locked]].remark = "手工核对"

        updated = fetch(reversed(order), stage=1)
        assert updated["ok"] and updated["stats"]["inserted"] == 0 and updated["stats"]["refreshed"] == 2
        replay = fetch(order, stage=1)
        assert replay["ok"] and replay["stats"]["inserted"] == replay["stats"]["changed"] == 0
        with session_scope() as session:
            rows = list(session.scalars(select(JcContract).order_by(JcContract.contract_no)))
            assert [row.contract_no for row in rows] == numbers
            for i, row in enumerate(rows):
                assert (row.id, row.project_id) == (before_ids[numbers[i]], ids[i])
                assert (row.contract_date, row.contract_date_locked, row.remark) == (
                    manual_date if i == locked else new_date, i == locked, "手工核对" if i == locked else "",
                )
                assert (row.approve_status, row.supplier, row.bill_name, cents(row.contract_amt)) == (
                    "已审批", f"供应商{i}-1", f"合同证据{i}-1", amount + i + 1,
                )


@settings(max_examples=36, deadline=None, derandomize=True)
@given(
    archived=st.booleans(),
    registered=st.sets(st.integers(0, 3)),
    order=st.permutations((0, 1, 2, 3)),
)
def test_archive_pending_lists_each_missing_child_even_when_shell_exists(archived, registered, order):
    shell = "既有分类项目" if archived else "新增小微项目"
    names = [f"库存仓【{index}】" for index in range(4)]
    plan = plan_archive(
        common_rows=[{"name_full": shell, "phid": "PROPERTY-SHELL"}],
        warehouse_rows=[{"owner_full_name": shell, "warehouse_name": names[index]} for index in order],
        existing={shell} if archived else set(),
        taken_names={names[index] for index in registered},
        shell_names_in_archive={shell} if archived else set(),
    )
    missing = set(range(4)) - registered
    assert len(plan["exists"]) == int(archived)
    assert len(plan["create"]) == int(not archived)
    assert len(plan["manual"]) == int(bool(missing))
    if missing:
        pending, = plan["manual"]
        assert pending["name_full"] == shell
        assert {index for index, name in enumerate(names) if name in pending["reason"]} == missing


@db_examples
@given(order=st.permutations((0, 1, 2, 3)), custom_display=st.booleans())
def test_warehouse_sync_promotes_only_the_unique_placeholder(rollback_db, order, custom_display):
    source_rows = [
        {"warehouse_name": warehouse, "owner_full_name": owner}
        for warehouse, owner in [
            ("扶正新仓", "占位性质项目(TBLX2025000001)"),
            ("歧义甲仓", "待核性质项目"),
            ("歧义乙仓", "待核性质项目"),
            ("未建档性质仓", "未建档性质项目"),
        ]
    ]
    with example_savepoint(rollback_db), patch("app.mod02_i8.router.unified_i8_session", return_value=nullcontext()):
        with session_scope() as session:
            unique = projects.create_project(session, project_type="normal", name_full="占位性质项目",
                                             warehouse_name="未建仓-唯一", phid="PROPERTY-UNIQUE",
                                             disp="手工展示" if custom_display else "")
            ambiguous = projects.create_project(session, project_type="normal", name_full="待核性质项目",
                                                warehouse_name="未建仓-歧义", phid="PROPERTY-AMBIGUOUS")
            notice = PaymentNotice(ph_id="property-promote-notice", project_name=unique.name_full,
                                   ownership_id=unique.id)
            session.add(notice)
            session.flush()
            unique_id, ambiguous_id, notice_id = unique.id, ambiguous.id, notice.id
            before_ambiguous = persisted_columns(ambiguous)
            before_notice = persisted_columns(notice)
        for indices, promotions in ((order, 1), (tuple(reversed(order)), 0)):
            result = sync_warehouses(
                session_mode="browser", device_id="property-test", expected_account=None,
                rows_loader=lambda allow, indices=indices: [source_rows[i] for i in indices],
            )
            assert result.counts["promote"] == promotions
            assert result.counts["unresolved"] >= 2
            with session_scope() as session:
                actual = {row.id: row for row in session.scalars(select(Project))}
                assert set(actual) == {unique_id, ambiguous_id}
                updated = actual[unique_id]
                assert (updated.warehouse_name, updated.phid, updated.disp) == (
                    "扶正新仓", "PROPERTY-UNIQUE", "手工展示" if custom_display else "扶正新仓",
                )
                assert persisted_columns(actual[ambiguous_id]) == before_ambiguous
                assert persisted_columns(session.get(PaymentNotice, notice_id)) == before_notice


@db_examples
@given(order=st.permutations((0, 1, 2, 3, 4, 5)), restore_extra=st.booleans())
def test_notice_restore_changes_only_selected_exclusions_and_resolves_ownership(
    rollback_db, order, restore_extra
):
    with example_savepoint(rollback_db):
        with session_scope() as session:
            north, south = [
                projects.create_project(session, project_type="normal", name_full=f"归属{side}(TBLX202500000{i})",
                                        warehouse_name=f"{side}归属仓").id
                for i, side in enumerate(("北", "南"), 1)
            ]
            rows = [
                ("rule", "归属北", None),
                ("manual", "归属北", south),
                ("rule", "无项目性质", None),
                ("rule", "归属南", None),
                ("manual", "归属南", None),
                ("", "归属北", None),
            ]
            notices = [
                PaymentNotice(ph_id=f"property-restore-{i}", excluded=bool(source), exclude_source=source,
                              project_name=name, ownership_id=owner, fields={"BillName": "持久原备注"},
                              i8_revoked=i == 4)
                for i, (source, name, owner) in enumerate(rows)
            ]
            session.add_all(notices)
            session.flush()
            ids = [row.id for row in notices]
            assert api_exclude(DetachIn(ids=[ids[5]]), session)["marked"] == [ids[5]]
            before = {row.id: persisted_columns(row) for row in notices}

        restored = {0: north, 1: south, 2: None}
        if restore_extra:
            restored[5] = north
        expected = before | {ids[i]: before[ids[i]] | {
            "excluded": False, "exclude_source": "", "ownership_id": owner,
        } for i, owner in restored.items()}
        for ordering in (order, tuple(reversed(order))):
            keys = [ids[i] for i in ordering if i in restored]
            with example_savepoint(rollback_db):
                with session_scope() as session:
                    result = api_restore(IdsIn(ids=[*keys, keys[0], -1]), session)
                    assert result["ok"] and set(result["restored"]) == set(keys)
                    filled = {key for key in keys if before[key]["ownership_id"] is None
                              and expected[key]["ownership_id"] is not None}
                    assert set(result["ownership_filled"]) == filled
                with session_scope() as session:
                    actual = {row.id: persisted_columns(row) for row in session.scalars(select(PaymentNotice))}
                    assert actual == expected
