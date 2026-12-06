"""Idempotent backfill for legacy rental lines missing equipment links or original values."""
from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.engine import Connection, RowMapping

from app.core.money import to_money

ProjectKey = tuple[int | None, str | None]
SeriesKey = tuple[str, str | None, str, str | None, str | None, ProjectKey]


def backfill_rental_links(db: Connection, *, apply: bool = True) -> dict[str, int | str]:
    metadata = sa.MetaData()
    lines = sa.Table('m16_rental_lines', metadata, autoload_with=db, resolve_fks=False)
    items = sa.Table('m16_equipment_items', metadata, autoload_with=db, resolve_fks=False)
    cols = lines.c

    missing_rows = db.execute(sa.select(cols.id, cols.unit_price, cols.custom_unit_price).where(
        cols.original_value.is_(None), cols.unit_price.is_not(None),
    )).all()
    backfilled_original: dict[int, Decimal] = {}
    for line in missing_rows:
        price = Decimal(line.unit_price)
        original = to_money(price * Decimal('20'))
        backfilled_original[line.id] = original
        if not apply:
            continue
        custom = line.custom_unit_price
        if custom is not None and Decimal(custom) == price == to_money(original * Decimal('0.05')):
            custom = None
        db.execute(lines.update().where(cols.id == line.id).values(original_value=original, custom_unit_price=custom))

    series: dict[tuple[SeriesKey, int], list[RowMapping]] = defaultdict(list)
    occurrences: dict[tuple[str, SeriesKey], int] = defaultdict(int)
    unlinked = sa.select(lines).where(cols.equipment_id.is_(None)).order_by(cols.month, cols.id)
    for line in db.execute(unlinked).mappings():
        project: ProjectKey = (line.project_id, None) if line.project_id is not None else (
            None, (line.project_custom or '').strip() or line.project_name,
        )
        source = line.source_row or None
        key: SeriesKey = ('src' if source else 'nosrc', source, line.name, line.spec, line.unit, project)
        month_key = (line.month, key)
        series[key, occurrences[month_key]].append(line)
        occurrences[month_key] += 1

    created_equipment = len(series)
    linked_rental_lines = sum(len(rows) for rows in series.values())
    if apply and series:
        codes = set(db.scalars(sa.select(items.c.code)))
        seq = 0
        for rows in series.values():
            latest = rows[-1]
            seq += 1
            code = f'{latest.name}-租赁补录-{seq}'
            while code in codes:
                seq += 1
                code = f'{latest.name}-租赁补录-{seq}'
            codes.add(code)
            purchase_price = next(
                (row.original_value if row.original_value is not None else backfilled_original.get(row.id)
                 for row in reversed(rows)
                 if row.original_value is not None or row.id in backfilled_original),
                None,
            )
            equipment_id = db.execute(items.insert().values(
                code=code, item_category='turnover' if latest.category_label == '周转材料' else 'equipment',
                name=latest.name, spec=latest.spec, unit=latest.unit, quantity=latest.quantity,
                purchase_project=latest.project_name, purchase_project_id=latest.project_id,
                purchase_project_custom=latest.project_custom, purchase_price=purchase_price,
                current_project=latest.project_name, current_project_id=latest.project_id,
                current_project_custom=latest.project_custom, status='in_use', asset_scope='off_book',
                in_rental='yes', i8_sync_status='not_applicable', source_lists_inventory=False,
                rental_source_row=latest.source_row, source_info='租赁表补录', created_by='migration', updated_by='migration',
            ).returning(items.c.id)).scalar_one()
            db.execute(lines.update().where(cols.id.in_([line.id for line in rows])).values(equipment_id=equipment_id))

    if apply:
        updated_purchase = db.execute(sa.text("""
            UPDATE m16_equipment_items AS item
            SET purchase_price = latest.original_value
            FROM (
                SELECT DISTINCT ON (equipment_id) equipment_id, original_value
                FROM m16_rental_lines
                WHERE equipment_id IS NOT NULL AND original_value IS NOT NULL
                ORDER BY equipment_id, month DESC
            ) AS latest
            WHERE item.id = latest.equipment_id AND item.purchase_price IS NULL
        """)).rowcount or 0
    else:
        updated_purchase = int(db.execute(sa.text("""
            SELECT COUNT(*) FROM m16_equipment_items AS item
            WHERE item.purchase_price IS NULL
              AND EXISTS (
                SELECT 1 FROM m16_rental_lines AS line
                WHERE line.equipment_id = item.id
                  AND (line.original_value IS NOT NULL OR line.unit_price IS NOT NULL)
              )
        """)).scalar_one())

    return {
        'mode': 'apply' if apply else 'dry-run',
        'backfilled_original_value': len(backfilled_original),
        'created_equipment': created_equipment,
        'linked_rental_lines': linked_rental_lines,
        'backfilled_purchase_price': updated_purchase,
    }
