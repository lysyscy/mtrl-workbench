"""Equipment accounting properties with integer amounts and a local i8 transport."""

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import example, given, settings, strategies as st
from sqlalchemy import select

from app.core.db import session_scope
from app.core.errors import DataConflictError
from app.mod01_projects.models import Project
from app.mod16_equipment import rental, service
from app.mod16_equipment.common import product
from app.mod16_equipment.models import EquipmentItem, EquipmentTransfer, InventoryItem
from app.mod16_equipment.schemas import EquipmentCreate, EquipmentPatch, Transfer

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
    moving_milli_qty=st.integers(1, 4100),
    split_index=st.integers(0, 3),
    charge_at_origin=st.booleans(),
    stop_other=st.booleans(),
    open_next_early=st.booleans(),
    day=st.integers(4, 21),
)
def test_equipment_split_transfer_undo_and_rental_follow_the_ledger(
    rollback_db, units, price_cents, moving_milli_qty, split_index,
    charge_at_origin, stop_other, open_next_early, day,
):
    december, january, february = "2025-12", "2026-01", "2026-02"
    moving_qty = Decimal(moving_milli_qty).scaleb(-3)
    moving_charge = (moving_milli_qty * price_cents + 500) // 1000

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

    def check_rent(session, month, moving_project, *, first_month=False):
        actual = rental.view(session, month)
        expected = {key: (origin, Decimal(1), price_cents) for key in keys}
        expected[moving] = (moving_project, moving_qty, moving_charge)
        if first_month:
            expected[other] = (origin, Decimal(1), None)
        elif stop_other:
            del expected[other]
        lines = [line for group in actual["projects"] for line in group["lines"]]
        assert {line["equipment_id"]: (
            line["project_id"], line["quantity"], None if line["amount"] is None else cents(line["amount"]),
        ) for line in lines} == expected
        assert len(lines) == len(expected) and actual["pending_count"] == 0
        assert cents(actual["grand_total"]) == sum(cost for _, _, cost in expected.values() if cost is not None)

    with example_savepoint(rollback_db):
        with session_scope() as session:
            locations = [Project(warehouse_name=name, name_full=name, disp=name)
                         for name in ("租赁性质甲", "租赁性质乙")]
            session.add_all(locations)
            session.flush()
            origin, destination = [project.id for project in locations]
            created = service.create(session, EquipmentCreate(
                name="性质设备", spec="原规格", unit="台", purchase_date=date(2025, 12, 2),
                quantity=units, purchase_project_id=origin, target_month=december,
                purchase_price=yuan(price_cents), custom_unit_price=yuan(price_cents),
            ))
            keys = [row["id"] for row in created["equipment"]]
            moving = keys[split_index % units]
            other = keys[(split_index + 1) % units]
            lines = dict(zip(keys, created["rental_line_ids"], strict=True))
            for key, line_id in lines.items():
                rental.resolve(session, line_id, "next_month" if key == other and not stop_other else "this_month")
            if stop_other:
                rental.patch(session, lines[other], {"billing_status": "stopped"})
            rental.patch(session, lines[moving], {"quantity": moving_qty})
            service.update(session, moving, EquipmentPatch(spec="更正规格").model_dump(exclude_unset=True))
        with session_scope() as session:
            check_inventory(session)
            older = create_transfer(session, destination, day, "from_project" if charge_at_origin else "to_project")
            latest = create_transfer(session, origin, day + 1, "to_project")
            check_rent(session, december, origin, first_month=True)
            if open_next_early:
                check_rent(session, january, origin)
        with session_scope() as session:
            with pytest.raises(DataConflictError):
                service.delete_transfer(session, older)
            assert session.get(EquipmentTransfer, older) is not None
            assert service.delete_transfer(session, latest)["reverted_project_id"] == destination
        with session_scope() as session:
            item = session.get(EquipmentItem, moving)
            assert item.current_project_id == destination
            remaining, = list(session.scalars(select(EquipmentTransfer)))
            assert (remaining.id, remaining.from_project_id, remaining.to_project_id, remaining.quantity) == (
                older, origin, destination, Decimal(1),
            )
            check_inventory(session)
            check_rent(session, december, origin if charge_at_origin else destination, first_month=True)
            check_rent(session, january, destination)
            check_rent(session, february, destination)
