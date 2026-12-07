"""Physical units and the corresponding rental quantity and compatibility projection."""
from collections.abc import Collection, Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DataConflictError
from .common import product, record
from .models import EquipmentItem, RentalLine, RentalLineEquipment


def equipment_ids(line: RentalLine) -> list[int]:
    return sorted(member.equipment.id for member in line.members)


def lines_for(ids: Collection[int]):
    return select(RentalLine).where(RentalLine.members.any(RentalLineEquipment.equipment_id.in_(ids)))


def for_equipment(db: Session, equipment_id: int, month: str) -> RentalLine | None:
    return db.scalar(lines_for([equipment_id]).where(RentalLine.month == month))


def uses_unit_count(line: RentalLine) -> bool:
    return bool(line.members) and all(
        member.equipment.item_category == 'equipment' and member.equipment.quantity == 1 for member in line.members
    )


def sync_quantity(line: RentalLine) -> None:
    ids = equipment_ids(line)
    line.equipment_id = ids[0] if len(ids) == 1 else None
    if uses_unit_count(line):
        line.quantity = Decimal(len(ids))
    line.amount = product(line.unit_price, line.quantity) if line.billing_status == 'normal' else None


def attach(line: RentalLine, items: Sequence[EquipmentItem]) -> None:
    line.members.extend(RentalLineEquipment(equipment=item) for item in items)
    sync_quantity(line)


def split(db: Session, line: RentalLine, ids: Collection[int]) -> RentalLine:
    selected = [member for member in line.members if member.equipment_id in ids]
    if not selected:
        raise DataConflictError('租赁明细的分布设备已变化，请刷新后重试')
    if len(selected) == len(line.members):
        return line
    values = record(line)
    for field in ('id', 'equipment_id', 'created_at', 'updated_at'):
        values.pop(field)
    separated = RentalLine(**values)
    for member in selected:
        line.members.remove(member)
    sync_quantity(line)
    db.flush()
    attach(separated, [member.equipment for member in selected])
    db.add(separated)
    db.flush()
    return separated


def merge(db: Session, source: RentalLine, target: RentalLine) -> RentalLine:
    items = [member.equipment for member in source.members]
    db.delete(source)
    db.flush()
    attach(target, items)
    return target
