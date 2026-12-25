"""Equipment accounting properties with integer amounts and a local i8 transport."""

from datetime import date
from decimal import Decimal

import pytest

pytestmark = pytest.mark.db
from hypothesis import example, given, settings, strategies as st
from sqlalchemy import select

from app.core.db import session_scope
from app.core.errors import DataConflictError
from app.mod01_projects.models import Project
from app.mod16_equipment import rental, service
from app.mod16_equipment.common import product
from app.mod16_equipment.models import EquipmentItem, EquipmentTransfer, InventoryItem, RentalLine, RentalMonth
from app.mod16_equipment.schemas import EquipmentCreate, EquipmentPatch, Scrap, Transfer

from tests.test_equipment_ledger import (
    SAVE_PATH,
    TEST_CODE,
    custom_adapter,
    equipment_row,
    page,
    save_receipt,
    saved_form,
    transfer_bill,
)
from tests.test_payment_ledger_properties import cents, db_examples, example_savepoint, yuan


@settings(max_examples=45, deadline=None, derandomize=True)
@given(milli_qty=st.integers(0, 100_000), price_ticks=st.integers(0, 1_000_000))
@example(milli_qty=500, price_ticks=100)
@example(milli_qty=1500, price_ticks=300)
def test_equipment_amount_rounds_the_exact_product_to_cents(milli_qty, price_ticks):
    qty = Decimal(milli_qty).scaleb(-3)
    price = Decimal(price_ticks).scaleb(-4)
    expected_cents = (milli_qty * price_ticks + 50_000) // 100_000
    assert product(qty, price) == yuan(expected_cents)
    assert product(None, price) is None
    assert product(qty, None) is None


@settings(max_examples=30, deadline=None, derandomize=True)
@given(milli_yuan_from_limit=st.integers(-1000, 1000))
@example(milli_yuan_from_limit=-5)
@example(milli_yuan_from_limit=-6)
def test_equipment_amount_enforces_the_ledger_limit_after_rounding(milli_yuan_from_limit):
    limit = 10**16
    price = Decimal(limit) + Decimal(milli_yuan_from_limit).scaleb(-3)
    expected_cents = limit * 100 + (milli_yuan_from_limit + 5) // 10
    if expected_cents >= limit * 100:
        with pytest.raises(DataConflictError):
            product(Decimal(1), price)
    else:
        assert product(Decimal(1), price) == yuan(expected_cents)


@settings(max_examples=32, deadline=None, derandomize=True)
@given(
    same_phid=st.booleans(),
    same_name=st.booleans(),
    suffix=st.integers(1, 50),
    explicit_mapping=st.booleans(),
)
def test_transfer_precondition_uses_mapped_phid_even_when_display_names_disagree(
    same_phid, same_name, suffix, explicit_mapping
):
    local_name = "项目甲"
    remote_name = local_name if same_name else f"i8 调出全称{suffix}"
    remote_phid = "P1" if same_phid else f"不同项目-{suffix}"
    original = equipment_row(remote_name, remote_phid)
    matching_reply = (save_receipt("B1"), page(transfer_bill(approved=True)), page(equipment_row("项目乙", "P2")))
    adapter, calls = custom_adapter(page(original), *matching_reply)
    if explicit_mapping:
        adapter.project_ids[local_name] = "忽略此名称映射"
    result = adapter.create_transfer(
        TEST_CODE, local_name, "项目乙", transfer_date=date(2025, 12, suffix % 28 + 1),
        from_project_phid="P1" if explicit_mapping else None,
    )
    saves = [call for call in calls.call_args_list if call.args == (SAVE_PATH,)]
    if not same_phid:
        assert result.status == "conflict"
        assert result.snapshot["phid_pc"] == remote_phid
        assert saves == []
    else:
        assert result.status == "synced"
        assert len(saves) == 1
        payload = saved_form(calls, "ldzcdb")
        source = payload["p_form_ldzcdb_d"]["table"]["newRow"][0]["row"]
        assert (source["phid_pc"], source["phid_pc_EXName"], source["u_inproj"]) == ("P1", remote_name, "P2")


@db_examples
@given(
    units=st.integers(2, 4),
    price_cents=st.integers(1, 90_000),
    split_index=st.integers(0, 3),
    charge_at_origin=st.booleans(),
    open_next_early=st.booleans(),
    day=st.integers(4, 21),
)
def test_equipment_split_transfer_undo_and_rental_follow_the_ledger(
    rollback_db, units, price_cents, split_index, charge_at_origin, open_next_early, day,
):
    december, january, february = "2025-12", "2026-01", "2026-02"

    def create_transfer(session, destination, on_day, attribution):
        result = service.transfer(session, Transfer(
            equipment_ids=[moving], to_project_id=destination, transfer_date=date(2025, 12, on_day),
        ))
        line_id, = result["rental_line_ids"]
        rental.resolve(session, line_id, attribution)
        transfer, = result["transfers"]
        return transfer["id"]

    def check_inventory(session):
        records = list(session.scalars(select(InventoryItem)))
        assert {row.spec: (row.book_qty, row.count_qty, cents(row.book_amount), cents(row.count_amount))
                for row in records} == {
            "原规格": (units - 1, units - 1, (units - 1) * price_cents, (units - 1) * price_cents),
            "更正规格": (1, 1, price_cents, price_cents),
        }
        assert len(records) == 2
        links = {row.id: row.inventory_item_id for row in session.scalars(select(EquipmentItem))}
        by_spec = {row.spec: row.id for row in records}
        assert links == {key: by_spec["更正规格" if key == moving else "原规格"] for key in keys}

    def check_rent(session, month, moving_project):
        actual = rental.view(session, month)
        expected = {key: origin for key in keys}
        expected[moving] = moving_project
        lines = [line for group in actual["projects"] for line in group["lines"]]
        members = [(key, line["project_id"]) for line in lines for key in line["equipment_ids"]]
        assert len(members) == units
        assert dict(members) == expected
        assert all(line["quantity"] == len(line["equipment_ids"]) for line in lines)
        assert all(cents(line["amount"]) == len(line["equipment_ids"]) * price_cents for line in lines)
        assert actual["pending_count"] == 0
        assert cents(actual["grand_total"]) == units * price_cents

    with example_savepoint(rollback_db):
        with session_scope() as session:
            locations = [Project(warehouse_name=name, name_full=name, disp=name)
                         for name in ("租赁性质甲", "租赁性质乙")]
            session.add_all(locations)
            session.flush()
            origin, destination = [project.id for project in locations]
            rental.open_month(session, december)
            created = service.create(session, EquipmentCreate(
                name="性质设备", spec="原规格", unit="台", purchase_date=date(2025, 12, 2),
                quantity=units, purchase_project_id=origin, target_month=december,
                purchase_price=yuan(price_cents), custom_unit_price=yuan(price_cents),
            ))
            keys = [row["id"] for row in created["equipment"]]
            moving = keys[split_index % units]
            line_id, = created["rental_line_ids"]
            resolved = rental.resolve(session, line_id, "this_month")
            assert resolved["equipment_ids"] == sorted(keys)
            assert resolved["equipment_id"] is None
            service.update(session, moving, EquipmentPatch(spec="更正规格").model_dump(exclude_unset=True))
        with session_scope() as session:
            check_inventory(session)
            older = create_transfer(session, destination, day, "from_project" if charge_at_origin else "to_project")
            latest = create_transfer(session, origin, day + 1, "to_project")
            check_rent(session, december, origin)
            if open_next_early:
                rental.set_confirmation(session, december, status="confirmed", operator="prop-test")
                rental.open_month(session, january)
                check_rent(session, january, origin)
                # Confirmed month blocks deleting its transfer until explicitly unlocked.
                with pytest.raises(DataConflictError):
                    service.delete_transfer(session, latest)
                rental.set_confirmation(session, december, status="draft", operator="prop-test")
        with session_scope() as session:
            with pytest.raises(DataConflictError):
                service.delete_transfer(session, older)
            assert session.get(EquipmentTransfer, older) is not None
            assert service.delete_transfer(session, latest)["reverted_project_id"] == destination
        with session_scope() as session:
            item = session.get(EquipmentItem, moving)
            assert item is not None
            assert item.current_project_id == destination
            remaining, = list(session.scalars(select(EquipmentTransfer)))
            assert (remaining.id, remaining.from_project_id, remaining.to_project_id, remaining.quantity) == (
                older, origin, destination, Decimal(1),
            )
            check_inventory(session)
            check_rent(session, december, origin if charge_at_origin else destination)
            rental.set_confirmation(session, december, status="confirmed", operator="prop-test")
            if not open_next_early:
                rental.open_month(session, january)
            check_rent(session, january, destination)
            rental.set_confirmation(session, january, status="confirmed", operator="prop-test")
            rental.open_month(session, february)
            check_rent(session, february, destination)


@db_examples
@given(
    old_month=st.sampled_from(["2026-04", "2026-05", "2026-10"]),
    future_month=st.sampled_from(["2027-01", "2027-02"]),
    history_event_month=st.sampled_from(["2026-08", "2026-11"]),
    do_scrap=st.booleans(),
)
def test_confirmed_months_and_empty_history_are_immutable(
    rollback_db, old_month, future_month, history_event_month, do_scrap,
):
    """Confirmed months never change under reads, backdated purchases, historical transfers/scraps, or direct edits."""

    def snapshot_confirmed(session):
        rows = session.scalars(select(RentalLine).where(RentalLine.month == "2026-11").order_by(RentalLine.id)).all()
        return [(r.id, r.project_id, r.name, r.quantity, r.unit_price, r.amount, r.billing_status, r.pending_action_type)
                for r in rows]

    with example_savepoint(rollback_db):
        with session_scope() as session:
            p1 = Project(warehouse_name="封账仓甲", name_full="封账仓甲", disp="封账仓甲")
            p2 = Project(warehouse_name="封账仓乙", name_full="封账仓乙", disp="封账仓乙")
            session.add_all([p1, p2])
            session.flush()
            rental.open_month(session, "2026-11")
            base = service.create(session, EquipmentCreate(
                name="基准设备", spec="A1", unit="台", purchase_date=date(2026, 11, 5),
                quantity=1, purchase_project_id=p1.id, target_month="2026-11",
                purchase_price=Decimal("20000.00"),
            ))
            base_eq_id = base["equipment"][0]["id"]
            base_line_id = base["rental_line_ids"][0]
            rental.resolve(session, base_line_id, "this_month")
            rental.set_confirmation(session, "2026-11", status="confirmed", operator="tester")
            rental.open_month(session, "2026-12")
            before_snapshot = snapshot_confirmed(session)
            before_months = list(session.scalars(select(RentalMonth.month).order_by(RentalMonth.month)))
            assert before_months == ["2026-11", "2026-12"]

        with session_scope() as session:
            # 1) Pure read of historical or future empty months must never create months or lines.
            old_view = rental.stored_view(session, old_month)
            assert not old_view["month_exists"]
            assert not old_view["can_open"]
            assert old_view["line_count"] == 0
            future_view = rental.stored_view(session, future_month)
            assert not future_view["month_exists"]
            assert not future_view["can_open"]
            assert future_view["line_count"] == 0
            # 2) Direct edit on confirmed month is rejected.
            with pytest.raises(DataConflictError):
                rental.patch(session, base_line_id, {"custom_unit_price": Decimal("999.00")})
            # 3) Backdated purchase defaults to open draft month (2026-12) and starts normal directly.
            backdated = service.create(session, EquipmentCreate(
                name="补录小客车", spec="YQZ", unit="台",
                purchase_date=date.fromisoformat(old_month + "-22"),
                quantity=1, purchase_project_id=p1.id,
                purchase_price=Decimal("100000.00"),
            ))
            back_line = session.get(RentalLine, backdated["rental_line_ids"][0])
            assert back_line is not None
            assert back_line.month == "2026-12"
            assert back_line.billing_status == "normal"
            assert back_line.pending_action_type == "none"
            assert back_line.amount == Decimal("5000.00")
            # 4) Historical transfer or scrap never touches 2026-11 or creates empty history months,
            #    and applies directly to open draft month 2026-12 without pending action.
            event_date = date.fromisoformat(history_event_month + "-15")
            if do_scrap:
                res = service.scrap(session, Scrap(equipment_id=base_eq_id, scrap_date=event_date, reason="历史报废"))
                assert res["rental_line_ids"] == []
                dec_lines = [line for line in rental.rental_lines(session, "2026-12")
                             if base_eq_id in [m.equipment_id for m in line.members]]
                assert dec_lines
                assert dec_lines[0].billing_status == "stopped"
                assert dec_lines[0].pending_action_type == "none"
            else:
                res = service.transfer(session, Transfer(equipment_ids=[base_eq_id], to_project_id=p2.id, transfer_date=event_date))
                assert res["rental_line_ids"] == []
                dec_lines = [line for line in rental.rental_lines(session, "2026-12")
                             if base_eq_id in [m.equipment_id for m in line.members]]
                assert dec_lines
                assert dec_lines[0].project_id == p2.id
                assert dec_lines[0].pending_action_type == "none"
            # 5) Unopened future transfer is rejected.
            with pytest.raises(DataConflictError):
                service.transfer(session, Transfer(
                    equipment_ids=[backdated["equipment"][0]["id"]],
                    to_project_id=p2.id,
                    transfer_date=date.fromisoformat(future_month + "-10"),
                ))

            assert snapshot_confirmed(session) == before_snapshot
            assert list(session.scalars(select(RentalMonth.month).order_by(RentalMonth.month))) == ["2026-11", "2026-12"]
