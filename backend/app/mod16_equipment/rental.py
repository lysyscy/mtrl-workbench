"""月租的接续、当月决议与排序。"""
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import DataConflictError
from app.core.timing import now_cn
from .common import encoded, product, record, require, total
from . import rental_members as members
from .models import EquipmentItem, EquipmentScrap, EquipmentTransfer, RentalLine, RentalMonth
from .projects import ProjectRef, project_index
from .schemas import RentalProjectAdjustment, Reorder


RENTAL_CONFIRMATION_CUTOFF = '2026-12'
RentalStatus = Literal['draft', 'confirmed']


def meta(line):
    return json.loads(line.pending_meta_json or "{}")


def recalculate(line):
    base_price = line.custom_unit_price
    if base_price is None:
        base_price = product(line.original_value, Decimal("0.05"))
    line.unit_price = (product(base_price, line.monthly_discount_rate)
                       if line.monthly_discount_rate is not None else base_price)
    line.amount = product(line.unit_price, line.quantity) if line.billing_status == "normal" else None


def category_label(item_category):
    return "周转材料" if item_category == "turnover" else "大型工机具"


def imported_category_label(label):
    # Unlinked lines have no equipment category, so retain explicit turnover from the source.
    return category_label("turnover" if label == "周转材料" else "equipment")


def line_category(line, item_category):
    return category_label(item_category) if item_category else imported_category_label(line.category_label)


def eligible_items(line: RentalLine) -> list[EquipmentItem]:
    return [item for member in line.members if (item := member.equipment).status != "scrapped"
            and item.in_rental != "no"]


def carry_line(old: RentalLine, month: str, items: list[EquipmentItem], project: ProjectRef) -> RentalLine:
    values = record(old)
    for key in ("id", "equipment_id", "created_at", "updated_at", "pending_meta_json"):
        values.pop(key)
    values.update(project.fields("project", label="project_name"))
    values.update(month=month, pending_action_type="none", monthly_discount_rate=None)
    if old.billing_status == "skip_month":
        values["billing_status"] = "normal"
    new = RentalLine(**values)
    members.attach(new, items)
    recalculate(new)
    return new


COMPATIBLE_FIELDS = ("name", "spec", "unit", "category_label", "original_value", "custom_unit_price",
                     "monthly_discount_rate", "unit_price", "billing_status")


def billing_key(line: RentalLine) -> tuple:
    return (ProjectRef.from_row(line, "project").key(),
            *(getattr(line, field) for field in COMPATIBLE_FIELDS))


def carry_month(db: Session, prior: str, month: str) -> None:
    previous = rental_lines(db, prior)
    positions: dict[int | str, tuple[int, int]] = {}
    for line in previous:
        key = ProjectRef.from_row(line, "project").key()
        rank, next_row = positions.get(key, (line.project_sort_order, 0))
        positions[key] = rank, max(next_row, line.row_sort_order + 1)
    next_rank = max((rank for rank, _ in positions.values()), default=-1) + 1
    moved: list[RentalLine] = []
    candidates: dict[tuple, RentalLine] = {}
    for old in previous:
        if old.billing_status == "stopped" or meta(old).get("stop_next"):
            continue
        original = ProjectRef.from_row(old, "project")
        groups: dict[int | str, tuple[ProjectRef, list[EquipmentItem]]] = {}
        for item in eligible_items(old):
            project = ProjectRef.from_row(item, "current_project")
            groups.setdefault(project.key(), (project, []))[1].append(item)
        if not old.members:
            groups[original.key()] = original, []
        for key, (project, items) in groups.items():
            staying = key == original.key()
            line = carry_line(old, month, items, original if staying else project)
            if staying:
                db.add(line)
                if members.uses_unit_count(line):
                    candidates.setdefault(billing_key(line), line)
            else:
                moved.append(line)
    for line in moved:
        key = billing_key(line)
        countable = members.uses_unit_count(line)
        if countable and key in candidates:
            members.attach(candidates[key], [member.equipment for member in line.members])
            continue
        project = ProjectRef.from_row(line, "project").key()
        if project not in positions:
            positions[project] = next_rank, 0
            next_rank += 1
        line.project_sort_order, line.row_sort_order = positions[project]
        positions[project] = line.project_sort_order, line.row_sort_order + 1
        db.add(line)
        if countable:
            candidates[key] = line
    db.flush()


def next_month(ym: str) -> str:
    year, num = map(int, ym.split("-"))
    return f"{year + 1}-01" if num == 12 else f"{year:04d}-{num + 1:02d}"


def month_bounds(db: Session) -> tuple[str | None, str | None, RentalMonth | None]:
    earliest = db.scalar(select(func.min(RentalMonth.month)))
    latest_row = db.scalar(select(RentalMonth).order_by(RentalMonth.month.desc()).limit(1))
    return earliest, (latest_row.month if latest_row else None), latest_row


def draft_months(db: Session) -> list[str]:
    return list(db.scalars(select(RentalMonth.month).where(RentalMonth.status == "draft").order_by(RentalMonth.month)))


def open_draft_month(db: Session) -> str | None:
    return db.scalar(select(RentalMonth.month).where(RentalMonth.status == "draft").order_by(RentalMonth.month.desc()).limit(1))


def require_draft_month(db: Session, month: str) -> RentalMonth:
    row = db.scalar(select(RentalMonth).where(RentalMonth.month == month))
    if row is None:
        raise DataConflictError(f"{month} 租赁表尚未生成，请先开启 {month} 租赁表")
    if row.status != "draft":
        raise DataConflictError(f"{month} 租赁表已确认锁定，请先取消确认后再修改")
    return row


def classify_event_month(db: Session, month: str) -> Literal["draft", "historical", "unopened"]:
    row = db.scalar(select(RentalMonth).where(RentalMonth.month == month))
    if row is not None:
        return "draft" if row.status == "draft" else "historical"
    earliest, latest, _ = month_bounds(db)
    if earliest is not None and month < earliest:
        return "historical"
    if latest is not None and month < latest:
        return "historical"
    return "unopened"


def _open_eligibility(db: Session, month: str, row: RentalMonth | None = None) -> tuple[bool, str | None]:
    if row is not None:
        return False, None
    earliest, latest, latest_row = month_bounds(db)
    if latest_row is None:
        return True, None
    if earliest is not None and month < earliest:
        return False, f"{month} 早于台账起始月 {earliest}，不能开启历史空月"
    assert latest is not None
    expected = next_month(latest)
    if month != expected:
        return False, f"请按月顺序开启租赁表，当前只能开启 {expected}"
    if latest_row.status != "confirmed":
        return False, f"请先确认 {latest} 租赁费后再开启 {month}"
    return True, None


def has_lines(db, month):
    return db.scalar(select(RentalLine.id).where(RentalLine.month == month).limit(1)) is not None


def open_month(db: Session, month: str) -> dict:
    row = db.scalar(select(RentalMonth).where(RentalMonth.month == month))
    if row is not None:
        raise DataConflictError(f"{month} 租赁表已存在")
    can_open, reason = _open_eligibility(db, month, row)
    if not can_open:
        raise DataConflictError(reason or f"不能开启 {month} 租赁表")
    _, latest, _ = month_bounds(db)
    row = RentalMonth(month=month, status="draft")
    db.add(row)
    db.flush()
    if latest is not None:
        carry_month(db, latest, month)
    return stored_view(db, month)


def rental_lines(db: Session, month: str) -> list[RentalLine]:
    return list(db.scalars(select(RentalLine).where(RentalLine.month == month).order_by(
        RentalLine.project_sort_order, RentalLine.project_name, RentalLine.row_sort_order, RentalLine.id)))


def position(db, month, project):
    same_project = RentalLine.project_id == project.id
    if project.id is None:
        label = func.coalesce(func.nullif(func.trim(RentalLine.project_custom), ""), RentalLine.project_name)
        same_project = same_project & (label == project.key())
    sibling = db.scalar(select(RentalLine).where(RentalLine.month == month, same_project)
                        .order_by(RentalLine.row_sort_order.desc()).limit(1))
    if sibling:
        return sibling.project_sort_order, sibling.row_sort_order + 1
    highest = db.scalar(select(func.max(RentalLine.project_sort_order)).where(RentalLine.month == month))
    return (0 if highest is None else highest + 1), 0


def move(db, line, project):
    if ProjectRef.from_row(line, "project").key() != project.key():
        line.project_sort_order, line.row_sort_order = position(db, line.month, project)
    line.project_name, line.project_id, line.project_custom = project.legacy, project.id, project.custom


def correct_location(db, equipment_id, month, origin, project):
    for line in equipment_lines(db, equipment_id, month, include_current=True):
        if line.billing_status != "stopped" and same_position(line, origin):
            move(db, members.split(db, line, [equipment_id]), project)


TRANSFER_DETAILS = ("transfer_id", "from_project", "to_project", "transfer_date", "suggested_side")


def rename_location_metadata(db, old, new):
    for line in db.scalars(select(RentalLine).where(RentalLine.pending_meta_json.is_not(None))):
        data = meta(line)
        changed = False
        for details in (data, *(entry["details"] for entry in data.get("queue", []))):
            for field, prefix, id_field in (("from_project", "from_project", "transfer_id"),
                                            ("to_project", "to_project", "transfer_id"),
                                            ("next_project", "to_project", "next_transfer_id")):
                if details.get(field) != old:
                    continue
                key = details.get(id_field)
                transfer = db.get(EquipmentTransfer, key) if key is not None else None
                if transfer is None or ProjectRef.from_row(transfer, prefix).custom == new:
                    details[field] = new
                    changed = True
        if changed:
            line.pending_meta_json = encoded(data)


def drop_transfer_action(line, data, key):
    queue = [entry for entry in data.pop("queue", []) if not (
        entry["kind"] == "transfer_attribution" and entry["details"].get("transfer_id") == key)]
    if line.pending_action_type == "transfer_attribution" and data.get("transfer_id") == key:
        for field in TRANSFER_DETAILS:
            data.pop(field, None)
        line.pending_action_type = "none"
        if queue:
            upcoming = queue.pop(0)
            line.pending_action_type = upcoming["kind"]
            data.update(upcoming["details"])
    if queue:
        data["queue"] = queue


def same_position(line, project):
    current = ProjectRef.from_row(line, "project")
    return current.key() == project.key() and current.custom == project.custom


def merge_compatible(db: Session, line: RentalLine) -> RentalLine:
    if (len(line.members) != 1 or not members.uses_unit_count(line) or line.pending_action_type != "none"
            or line.billing_status not in ("normal", "blank")):
        return line
    data = meta(line)
    if data.keys() - {"next_transfer_id", "next_project", "overrides"}:
        return line
    key = billing_key(line)
    project = ProjectRef.from_row(line, "project")
    for target in rental_lines(db, line.month):
        if (target.id == line.id or not members.uses_unit_count(target) or target.pending_action_type != "none"
                or billing_key(target) != key or not same_position(target, project)):
            continue
        target_data = meta(target)
        if (target_data.keys() - {"next_transfer_id", "next_project", "overrides"}
                or target_data.get("overrides", []) != data.get("overrides", [])):
            continue
        target_data.pop("next_transfer_id", None)
        target_data.pop("next_project", None)
        target.pending_meta_json = encoded(target_data) if target_data else None
        return members.merge(db, line, target)
    return line


def route_later(db: Session, item_id: int, month: str, project: ProjectRef, *, origin: ProjectRef | None = None):
    for other in equipment_lines(db, item_id, month):
        if (other.pending_action_type != "none" or "next_project" in meta(other)
                or (origin is not None and not same_position(other, origin))):
            break
        if not same_position(other, project):
            separated = members.split(db, other, [item_id])
            move(db, separated, project)
            merge_compatible(db, separated)


def remove_transfer(db: Session, transfer: EquipmentTransfer, reverted: ProjectRef):
    if transfer.rental_month is None:
        for ym in draft_months(db):
            line = members.for_equipment(db, transfer.equipment_id, ym)
            if line is not None and line.billing_status != "stopped" and not same_position(line, reverted):
                separated = members.split(db, line, [transfer.equipment_id])
                move(db, separated, reverted)
                merge_compatible(db, separated)
        return
    require_draft_month(db, transfer.rental_month)
    line = members.for_equipment(db, transfer.equipment_id, transfer.rental_month)
    if line is None:
        return
    data = meta(line)
    drop_transfer_action(line, data, transfer.id)
    if transfer.rental_attribution in ("from_project", "to_project"):
        previous = db.scalar(select(EquipmentTransfer).where(
            EquipmentTransfer.equipment_id == transfer.equipment_id,
            EquipmentTransfer.rental_month == transfer.rental_month,
            EquipmentTransfer.id != transfer.id,
            EquipmentTransfer.rental_attribution.in_(("from_project", "to_project")),
        ).order_by(EquipmentTransfer.transfer_date.desc().nulls_last(), EquipmentTransfer.id.desc()).limit(1))
        project = continuation = reverted
        if previous:
            project = ProjectRef.from_row(previous, previous.rental_attribution)
            continuation = ProjectRef.from_row(previous, "to_project")
        charged = ProjectRef.from_row(transfer, transfer.rental_attribution)
        if same_position(line, charged) and not same_position(line, project):
            line = members.split(db, line, [transfer.equipment_id])
            move(db, line, project)
        data.pop("next_transfer_id", None)
        data.pop("next_project", None)
        if previous and len(line.members) == 1:
            data.update(next_transfer_id=previous.id, next_project=previous.to_project)
        route_later(db, transfer.equipment_id, line.month, continuation,
                    origin=ProjectRef.from_row(transfer, "to_project"))
    line.pending_meta_json = encoded(data) if data else None
    merge_compatible(db, line)


def new_line(db: Session, items: list[EquipmentItem], month: str, kind: str,
             project: ProjectRef, custom_price: Decimal | None) -> RentalLine:
    item = items[0]
    group, order = position(db, month, project)
    line = RentalLine(month=month, **project.fields("project", label="project_name"),
                      project_sort_order=group, row_sort_order=order, category_label=category_label(item.item_category),
                      name=item.name, spec=item.spec, unit=item.unit, quantity=item.quantity,
                      original_value=item.purchase_price, custom_unit_price=custom_price,
                      pending_action_type="none", billing_status="skip_month" if kind == "new_purchase_start" else "normal")
    members.attach(line, items)
    db.add(line)
    return line


def continue_purchase(db: Session, line: RentalLine, items: list[EquipmentItem]) -> None:
    following = db.scalars(select(RentalMonth.month).where(
        RentalMonth.month > line.month, RentalMonth.status == "draft",
    ).order_by(RentalMonth.month))
    ids = {item.id for item in items}
    if len(ids) == 1:
        item = items[0]
        for later in following:
            existing = members.for_equipment(db, item.id, later)
            if existing is not None:
                data = meta(existing)
                old_status = data.pop("suspended_billing", None)
                if old_status is None:
                    break
                existing = members.split(db, existing, ids)
                existing.billing_status = old_status
                existing.pending_meta_json = encoded(data) if data else None
                recalculate(existing)
                line = existing
                continue
            line = add_purchase_month(db, line, later, items)
    else:
        for later in following:
            line = add_purchase_month(db, line, later, items)


def add_purchase_month(db: Session, old: RentalLine, month: str, items: list[EquipmentItem]) -> RentalLine:
    project = ProjectRef.from_row(items[0], "current_project")
    line = carry_line(old, month, items, project)
    line.project_sort_order, line.row_sort_order = position(db, month, project)
    db.add(line)
    return line


def start_purchase(db: Session, items: list[EquipmentItem], month: str,
                   custom_price: Decimal | None = None, *, pending: bool = True) -> RentalLine:
    if pending:
        start = date.fromisoformat(month + "-01")
        following = (start.replace(day=28) + timedelta(days=4)).strftime("%Y-%m")
        return action(db, items, month, "new_purchase_start", {
            "purchase_date": items[0].purchase_date, "this_month": month, "next_month": following,
        }, custom_price)
    require_draft_month(db, month)
    item = items[0]
    line = members.for_equipment(db, item.id, month) if len(items) == 1 else None
    if line is None:
        line = new_line(db, items, month, "direct", ProjectRef.from_row(item, "current_project"), custom_price)
    elif line.billing_status == "stopped":
        line = members.split(db, line, [item.id])
        line.billing_status = "normal"
        state = meta(line)
        state.pop("stop_next", None)
        state.pop("suspended_billing", None)
        line.pending_meta_json = encoded(state) if state else None
    recalculate(line)
    continue_purchase(db, line, items)
    db.flush()
    return line


def apply_historical_transfer(db: Session, item: EquipmentItem, destination: ProjectRef) -> None:
    for ym in draft_months(db):
        line = members.for_equipment(db, item.id, ym)
        if line is not None and line.billing_status != "stopped" and not same_position(line, destination):
            separated = members.split(db, line, [item.id])
            move(db, separated, destination)
            merge_compatible(db, separated)


def apply_historical_scrap(db: Session, item: EquipmentItem) -> None:
    for ym in draft_months(db):
        line = members.for_equipment(db, item.id, ym)
        if line is not None and line.billing_status != "stopped":
            stop(members.split(db, line, [item.id]), suspend=False)


def action(db: Session, items: list[EquipmentItem], month: str, kind: str, details: dict,
           custom_price: Decimal | None = None, *, project: ProjectRef | None = None) -> RentalLine:
    require_draft_month(db, month)
    item = items[0]
    line = members.for_equipment(db, item.id, month) if len(items) == 1 else None
    if line is None:
        line = new_line(db, items, month, kind, project or ProjectRef.from_row(item, "current_project"), custom_price)
    elif kind != "new_purchase_start" or line.billing_status == "stopped":
        line = members.split(db, line, [item.id])
    state = meta(line)
    if kind == "new_purchase_start" and line.billing_status == "stopped":
        line.billing_status = "skip_month"
        state.pop("stop_next", None)
        state.pop("suspended_billing", None)
    if line.pending_action_type == "none":
        line.pending_action_type = kind
        state.update(details)
    elif kind != "new_purchase_start" or (line.pending_action_type != kind and not any(
            entry["kind"] == kind for entry in state.get("queue", []))):
        state.setdefault("queue", []).append({"kind": kind, "details": details})
    line.pending_meta_json = encoded(state)
    if kind == "new_purchase_start":
        recalculate(line)
        continue_purchase(db, line, items)
    db.flush()
    return line


def line_record(line: RentalLine, projects):
    category = line.members[0].equipment.item_category if line.members else None
    return (record(line) | ProjectRef.from_row(line, "project").response("project", projects, rental=True)
            | {"category_label": line_category(line, category), "equipment_ids": members.equipment_ids(line)})


def view(db, month, project=None):
    return stored_view(db, month, project)


def confirmation_state(row: RentalMonth | None, month: str):
    return {'month': month, 'status': row.status if row else 'draft',
            'confirmed_at': row.confirmed_at if row else None, 'confirmed_by': row.confirmed_by if row else None}


def set_confirmation(db, month: str, *, status: RentalStatus, operator: str):
    """Set the publication state under the caller's equipment ledger lock."""
    row = db.scalar(select(RentalMonth).where(RentalMonth.month == month))
    if status == 'confirmed' and (row is None or not has_lines(db, month)):
        raise DataConflictError('本月没有租赁明细，不能确认。')
    changed = row is not None and row.status != status
    if row is not None and changed:
        row.status = status
        row.confirmed_at = now_cn().replace(tzinfo=None) if status == 'confirmed' else None
        row.confirmed_by = operator if status == 'confirmed' else None
    return confirmation_state(row, month), changed


def stored_view(db, month, project=None):
    row = db.scalar(select(RentalMonth).where(RentalMonth.month == month))
    can_open, open_blocked_reason = _open_eligibility(db, month, row)
    earliest, latest, _ = month_bounds(db)
    drafts = draft_months(db)
    archive = project_index(db)
    groups = {}
    linked_projects: set[int] = set()
    unlinked_amounts: dict[str, list[Decimal | None]] = defaultdict(list)
    pending = 0
    line_count = 0
    for line in rental_lines(db, month):
        line_count += 1
        pending += line.pending_action_type != "none"
        ref = ProjectRef.from_row(line, "project")
        key = ref.key()
        if isinstance(key, int):
            linked_projects.add(key)
        else:
            unlinked_amounts[key].append(line.amount)
        if project is not None and ref.rental_name(archive) != project:
            continue
        values = line_record(line, archive)
        group = groups.setdefault(key, {"project_id": ref.id, "project_name": values["project_name"], "lines": []})
        group["lines"].append(values)
    projects = list(groups.values())
    for group in projects:
        group["lines"].sort(key=lambda line: (line["row_sort_order"], line["id"]))
        group["subtotal"] = total(line["amount"] for line in group["lines"])
    unlinked = [{'name': name, 'amount': amount, 'line_count': len(amounts)}
                for name, amounts in sorted(unlinked_amounts.items())
                if (amount := total(amounts)) is not None and amount > 0]
    return confirmation_state(row, month) | {
        'month_exists': row is not None,
        'can_open': can_open,
        'open_blocked_reason': open_blocked_reason,
        'earliest_month': earliest,
        'latest_month': latest,
        'open_draft_month': drafts[-1] if drafts else None,
        'draft_months': drafts,
        'confirmation_available': row is not None and line_count > 0,
        'line_count': line_count,
        'linked_project_count': len(linked_projects),
        'pending_count': pending,
        'unlinked_positive': unlinked,
        'projects': projects,
        'grand_total': total(g['subtotal'] for g in projects),
        'printable_project_count': sum((g['subtotal'] or 0) != 0 for g in projects),
    }


@dataclass(frozen=True)
class RentalChargeGroup:
    month: str
    project: int | str
    amount: Decimal | None
    line_count: int
    pending_count: int


@dataclass(frozen=True)
class CompanyRentalFacts:
    confirmed_months: set[str]
    draft_months: set[str]
    groups: list[RentalChargeGroup]


def load_company_rental_facts(db, *, since: str, through: str | None = None) -> CompanyRentalFacts:
    """Read published months and current amounts, plus the presence of unpublished lines."""
    stmt = select(RentalMonth.month, RentalMonth.status, RentalLine.id, RentalLine.project_id, RentalLine.project_name,
                  RentalLine.project_custom, RentalLine.amount, RentalLine.pending_action_type).outerjoin(
        RentalLine, RentalLine.month == RentalMonth.month).where(RentalMonth.month >= since)
    if through is not None:
        stmt = stmt.where(RentalMonth.month <= through)
    confirmed: set[str] = set()
    drafts: set[str] = set()
    grouped: dict[tuple[str, int | str], list[tuple[Decimal | None, bool]]] = defaultdict(list)
    for month, status, line_id, project_id, name, custom, amount, pending in db.execute(stmt):
        if status != 'confirmed':
            if line_id is not None:
                drafts.add(month)
            continue
        confirmed.add(month)
        if line_id is not None:
            project = ProjectRef(name, project_id, custom).key()
            grouped[month, project].append((amount, pending != 'none'))
    groups = [RentalChargeGroup(month, project, total(amount for amount, _ in lines), len(lines),
                                sum(pending for _, pending in lines))
              for (month, project), lines in grouped.items()]
    return CompanyRentalFacts(confirmed, drafts, groups)


def equipment_lines(db: Session, equipment_id: int, month: str, *, include_current=False, draft_only=True) -> list[RentalLine]:
    cutoff = RentalLine.month >= month if include_current else RentalLine.month > month
    stmt = members.lines_for([equipment_id]).where(cutoff)
    if draft_only:
        stmt = stmt.join(RentalMonth, RentalMonth.month == RentalLine.month).where(RentalMonth.status == "draft")
    return list(db.scalars(stmt.order_by(RentalLine.month, RentalLine.id)))


def later_lines(db: Session, line: RentalLine, *, draft_only=True):
    ids = set(members.equipment_ids(line))
    if ids:
        stmt = members.lines_for(ids).where(RentalLine.month > line.month)
        if draft_only:
            stmt = stmt.join(RentalMonth, RentalMonth.month == RentalLine.month).where(RentalMonth.status == "draft")
        for other in db.scalars(stmt.order_by(RentalLine.month, RentalLine.id)).all():
            yield other, ids.intersection(members.equipment_ids(other))
    elif line.source_row is not None:
        stmt = select(RentalLine).where(
            ~RentalLine.members.any(), RentalLine.month > line.month, RentalLine.source_row == line.source_row,
            RentalLine.name == line.name, RentalLine.spec == line.spec, RentalLine.unit == line.unit,
        )
        if draft_only:
            stmt = stmt.join(RentalMonth, RentalMonth.month == RentalLine.month).where(RentalMonth.status == "draft")
        candidates = db.scalars(stmt.order_by(RentalLine.month, RentalLine.id))
        project = ProjectRef.from_row(line, "project").key()
        for other in candidates:
            if ProjectRef.from_row(other, "project").key() == project:
                yield other, set()


def stop(line: RentalLine, *, suspend=False):
    data = meta(line)
    if suspend and line.billing_status != "stopped":
        data["suspended_billing"] = line.billing_status
    elif not suspend:
        data.pop("suspended_billing", None)
    line.pending_meta_json = encoded(data) if data else None
    line.billing_status, line.amount = "stopped", None


def stop_following(db: Session, line: RentalLine):
    for other, ids in later_lines(db, line):
        stop(members.split(db, other, ids) if ids else other)


def stop_lines(db: Session, equipment_id: int, month: str, *, include_current=False):
    for line in equipment_lines(db, equipment_id, month, include_current=include_current):
        stop(members.split(db, line, [equipment_id]), suspend=True)


def has_active_line(db, equipment_id, month):
    return any(line.billing_status != "stopped"
               for line in equipment_lines(db, equipment_id, month, include_current=True))


def propagate_edits(db: Session, line: RentalLine, before: dict, changes: dict):
    eligible = {field: set(members.equipment_ids(line)) or {None} for field in before}
    for other, ids in later_lines(db, line):
        matched = ids or {None}
        overrides = meta(other).get("overrides", [])
        edits: dict[frozenset, list[str]] = defaultdict(list)
        for field, value in before.items():
            if field in overrides or getattr(other, field) != value:
                eligible[field].difference_update(matched)
            elif selected := eligible[field].intersection(matched):
                edits[frozenset(selected)].append(field)
        if not any(eligible.values()):
            break
        for affected, fields in edits.items():
            target = members.split(db, other, affected) if None not in affected else other
            for field in fields:
                setattr(target, field, changes[field])
            recalculate(target)


def can_charge(line: RentalLine) -> bool:
    return (line.month < date.today().strftime("%Y-%m")
            or all(member.equipment.in_rental == "yes" for member in line.members))


def patch(db, key, changes):
    line = require(db, RentalLine, key)
    require_draft_month(db, line.month)
    if "quantity" in changes and line.members and line_category(line, line.members[0].equipment.item_category) != "周转材料":
        raise DataConflictError("大型工机具的租赁数量由关联的分布设备台数决定，请在设备分布中调整。")
    if changes.get("billing_status") == "normal" and not can_charge(line):
        raise DataConflictError("该设备当前未列租赁表，不能恢复计租")
    fields = {"quantity", "custom_unit_price"} & changes.keys()
    if fields:
        data = meta(line)
        data["overrides"] = sorted(fields | set(data.get("overrides", [])))
        line.pending_meta_json = encoded(data)
        before = {field: getattr(line, field) for field in fields if getattr(line, field) != changes[field]}
        if before:
            propagate_edits(db, line, before, changes)
    if changes.get("billing_status") == "stopped":
        stop(line)
        stop_following(db, line)
        for member in line.members:
            if member.equipment.in_rental != "no":
                member.equipment.in_rental = "no"
    for name, value in changes.items():
        setattr(line, name, value)
    recalculate(line)
    db.flush()
    return line_record(line, project_index(db))


def resolve_batch(db, items):
    results = [resolve(db, item.line_id, item.choice) for item in items]
    return {"resolved_count": len(items), "lines": results}


def resolve(db, key, choice):
    line = require(db, RentalLine, key)
    require_draft_month(db, line.month)
    data = meta(line)
    kind = line.pending_action_type
    following = {k: data[k] for k in ("next_project", "next_transfer_id", "stop_next", "overrides",
                                     "suspended_billing") if k in data}
    transfer = None
    if kind == "transfer_attribution" and choice in ("from_project", "to_project"):
        transfer = require(db, EquipmentTransfer, data["transfer_id"])
        move(db, line, ProjectRef.from_row(transfer, choice))
        transfer.rental_attribution = choice
        following["next_project"] = transfer.to_project
        following["next_transfer_id"] = transfer.id
    elif kind == "new_purchase_start" and choice in ("this_month", "next_month"):
        line.billing_status = "normal" if choice == "this_month" else "skip_month"
        recalculate(line)
    elif kind == "scrap_stop" and choice in ("stop_this_month", "charge_this_month"):
        line.billing_status = "stopped" if choice == "stop_this_month" else "normal"
        require(db, EquipmentScrap, data["scrap_id"]).rental_stop_status = (
            "stopped" if choice == "stop_this_month" else choice)
        following["stop_next"] = True
        following.pop("suspended_billing", None)
        line.amount = product(line.unit_price, line.quantity) if line.billing_status == "normal" else None
    else:
        raise DataConflictError("选择与当前待确认事项不符，请刷新租赁明细")
    queue = data.get("queue", [])
    line.pending_action_type = "none"
    if queue:
        upcoming = queue.pop(0)
        line.pending_action_type = upcoming["kind"]
        following.update(upcoming["details"], queue=queue)
    line.pending_meta_json = encoded(following) if following else None
    if kind == "scrap_stop":
        stop_following(db, line)
    elif transfer is not None:
        route_later(db, transfer.equipment_id, line.month, ProjectRef.from_row(transfer, "to_project"))
    if line.billing_status == "normal" and not can_charge(line):
        line.billing_status, line.amount = "stopped", None
    if transfer is not None:
        line = merge_compatible(db, line)
    db.flush()
    return line_record(line, project_index(db))


def matching_project_lines(db, request: Reorder | RentalProjectAdjustment):
    require_draft_month(db, request.month)
    archive = project_index(db)
    lines, keys = [], set()
    for line in rental_lines(db, request.month):
        ref = ProjectRef.from_row(line, "project")
        if "project_id" in request.model_fields_set and ref.id != request.project_id:
            continue
        if ref.rental_name(archive) == request.project_name:
            lines.append(line)
            keys.add(ref.key())
    return lines, keys


def adjust_project(db, request: RentalProjectAdjustment):
    lines, keys = matching_project_lines(db, request)
    if len(keys) != 1:
        raise DataConflictError("未找到对应项目或项目归属不唯一，请刷新租赁表")
    rate = None if request.discount_rate == Decimal("1") else request.discount_rate
    updated = 0
    for line in lines:
        if request.action == "set_discount":
            if line.monthly_discount_rate == rate:
                continue
            line.monthly_discount_rate = rate
        elif request.action == "skip_month" and line.billing_status == "normal":
            line.billing_status = "skip_month"
        elif (request.action == "restore_billing" and line.billing_status == "skip_month"
              and line.pending_action_type != "new_purchase_start" and can_charge(line)):
            line.billing_status = "normal"
        else:
            continue
        recalculate(line)
        updated += 1
    db.flush()
    return {"updated_count": updated, "month": request.month,
            "project_id": request.project_id, "project_name": request.project_name}


def reorder(db, request: Reorder):
    matches, keys = matching_project_lines(db, request)
    lines = {line.id: line for line in matches}
    ids = request.ordered_line_ids
    if len(keys) != 1 or set(ids) != lines.keys() or len(ids) != len(lines):
        raise DataConflictError("排序须包含该项目本月全部明细且无重复")
    for order, key in enumerate(ids):
        lines[key].row_sort_order = order
    db.flush()
    return {"ordered_line_ids": ids}


def reorder_projects(db, request):
    require_draft_month(db, request.month)
    ranks = {project.project_id if project.project_id is not None else project.project_name: order
             for order, project in enumerate(request.projects)}
    lines = db.scalars(select(RentalLine).where(RentalLine.month == request.month)).all()
    keys = {ProjectRef.from_row(line, "project").key() for line in lines}
    if len(ranks) != len(request.projects) or ranks.keys() != keys:
        raise DataConflictError("排序须包含本月全部项目且无重复")
    for line in lines:
        line.project_sort_order = ranks[ProjectRef.from_row(line, "project").key()]
    db.flush()
    return request.model_dump()
