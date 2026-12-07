"""Reconcile the approved November and December 2026 equipment audit."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from .common import ledger_lock, product
from .reconcile_matches import BACKFILL_MATCHES, VERIFIED_ITEMS

ITEM = 'm16_equipment_items'
LINE = 'm16_rental_lines'
MEMBER = 'm16_rental_line_equipments'
TRANSFER = 'm16_equipment_transfers'
SCRAP = 'm16_equipment_scraps'
LOCATION = 'm16_locations'
TABLES = (ITEM, LINE, MEMBER, TRANSFER, SCRAP, LOCATION)
MONTH_TOTALS = {'2026-11': Decimal('19780.97'), '2026-12': Decimal('19635.97')}
BACKFILL_SOURCE = '租赁表补录'
LADDER_TRANSFER = '核实去向补录调拨'

Row = dict[str, Any]


@dataclass
class Change:
    table: str
    before: Row | None
    after: Row | None


def demand(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


class Ledger:
    def __init__(self, db: Connection):
        self.tables = {name: sa.Table(name, sa.MetaData(), autoload_with=db, resolve_fks=False) for name in TABLES}
        self.rows: dict[str, dict[int, Row]] = {
            name: {row['id']: dict(row) for row in db.execute(sa.select(table)).mappings()}
            for name, table in self.tables.items()
        }
        self.changes: list[Change] = []

    def update(self, table: str, key: int, **values: Any) -> None:
        row = self.rows[table][key]
        updated = row | values
        if updated != row:
            self.changes.append(Change(table, row, updated))
            self.rows[table][key] = updated

    def delete(self, table: str, key: int) -> None:
        self.changes.append(Change(table, self.rows[table].pop(key), None))

    def insert(self, table: str, **values: Any) -> None:
        self.changes.append(Change(table, None, values))
        self.rows[table][-len(self.changes)] = values


def links_by_line(ledger: Ledger) -> dict[int, list[tuple[int, int]]]:
    result: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for key, member in ledger.rows[MEMBER].items():
        result[member['rental_line_id']].append((member['equipment_id'], key))
    return result


def sync_legacy_links(ledger: Ledger) -> None:
    indexed = links_by_line(ledger)
    occupied = {(r['month'], r['equipment_id']) for r in ledger.rows[MEMBER].values()}
    for key, line in sorted(ledger.rows[LINE].items()):
        equipment_id = line['equipment_id']
        if equipment_id is None or indexed.get(key):
            continue
        member = line['month'], equipment_id
        demand(member not in occupied, f'{line["month"]} 设备 {equipment_id} 有重复租赁关联')
        ledger.insert(MEMBER, rental_line_id=key, month=line['month'], equipment_id=equipment_id)
        occupied.add(member)


def verify_candidates(ledger: Ledger) -> None:
    for key, expected in VERIFIED_ITEMS.items():
        row = ledger.rows[ITEM].get(key, {})
        actual = tuple(row.get(field) for field in ('code', 'name', 'current_project', 'current_project_id'))
        if key == 20 and actual[2:] == ('南靖项目', None):
            expected = (*expected[:2], '南靖项目', None)
        demand(actual == expected and row.get('quantity') == 1 and row.get('item_category') == 'equipment'
               and row.get('source_info') != BACKFILL_SOURCE, f'分布档案 {key} 与审计实物不符')


def replace_backfills(ledger: Ledger) -> None:
    indexed = links_by_line(ledger)
    items = ledger.rows[ITEM]
    lines = ledger.rows[LINE]
    existing = {key for key, row in items.items() if row['source_info'] == BACKFILL_SOURCE}
    demand(existing <= BACKFILL_MATCHES.keys(), '发现审计范围外的租赁补录档案')
    for duplicate, (source_row, nov, dec, wanted) in BACKFILL_MATCHES.items():
        if duplicate in existing:
            row = items[duplicate]
            demand(row['quantity'] == len(wanted) and row['rental_source_row'] == source_row,
                   f'补录档案 {duplicate} 数量或底稿行与审计不符')
            demand(not any(r['equipment_id'] == duplicate for table in (TRANSFER, SCRAP)
                           for r in ledger.rows[table].values()), f'补录档案 {duplicate} 已有调拨或报废')
        else:
            demand(duplicate not in items, f'补录档案 {duplicate} 的来源已改变')
        for key, month in ((nov, '2026-11'), (dec, '2026-12')):
            line = lines.get(key, {})
            demand(line.get('month') == month and line.get('source_row') == source_row
                   and line.get('quantity') == len(wanted), f'租赁明细 {key} 的月份、底稿行或数量与审计不符')
            linked = sorted(indexed.get(key, ()))
            ids = tuple(equipment for equipment, _ in linked)
            if duplicate not in existing:
                demand(ids == tuple(sorted(wanted)), f'补录档案 {duplicate} 已移除但明细 {key} 的关联不完整')
                continue
            demand(ids in ((), (duplicate,)) and line['equipment_id'] == duplicate,
                   f'租赁明细 {key} 的旧关联已变化')
            if linked:
                ledger.delete(MEMBER, linked[0][1])
            for item_id in wanted:
                ledger.insert(MEMBER, rental_line_id=key, month=month, equipment_id=item_id)
            ledger.update(LINE, key, equipment_id=wanted[0] if len(wanted) == 1 else None)
        if duplicate in existing:
            ledger.delete(ITEM, duplicate)


def reconcile_locations(ledger: Ledger) -> None:
    lines = ledger.rows[LINE]
    historic, draft = lines[50], lines[178]
    demand(historic['project_name'] == '新疆慧能项目' and historic['billing_status'] == 'normal'
           and historic['unit_price'] == Decimal('72.50') and historic['amount'] == Decimal('145.00'),
           '新疆慧能 11 月合像水平仪的已确认金额或归属已改变')
    demand(draft['original_value'] == Decimal('1450.00') and draft['unit_price'] == Decimal('72.50')
           and (draft['project_id'], draft['billing_status'], draft['amount']) in (
               (1, 'normal', Decimal('145.00')), (12, 'blank', None)), '12 月合像水平仪的金额或归属已改变')
    if draft['project_id'] != 12:
        lingbao = [r for r in lines.values() if r['month'] == '2026-12' and r['project_id'] == 12]
        ranks = {r['project_sort_order'] for r in lingbao}
        demand(len(ranks) == 1, '12 月灵宝项目排序组不唯一')
        ledger.update(LINE, 178, project_id=12, project_name='灵宝项目', project_custom=None,
                      project_sort_order=ranks.pop(), row_sort_order=1 + max(r['row_sort_order'] for r in lingbao),
                      billing_status='blank', amount=None)
    for key, item_id in ((262, 73), (263, 74)):
        row = ledger.rows[TRANSFER].get(key, {})
        demand(row.get('equipment_id') == item_id and row.get('from_project_id') == 1 and row.get('to_project_id') == 12
               and (row['transfer_date'], row['rental_month'], row['rental_attribution']) in (
                   (None, None, 'not_applicable'), (date(2026, 12, 1), '2026-12', 'to_project')),
               f'合像水平仪调拨 {key} 与审计不符')
        ledger.update(TRANSFER, key, transfer_date=date(2026, 12, 1), rental_month='2026-12',
                      rental_attribution='to_project')

    demand(any(r['name'] == '南靖项目' and r['default_project_id'] is None and r['is_active']
               for r in ledger.rows[LOCATION].values()), '南靖项目的自定义位置档案不存在')
    for key in (112, 240):
        demand(lines[key]['project_id'] is None and lines[key]['project_custom'] == '南靖项目',
               f'南靖租赁明细 {key} 的自定义归属已改变')
    values = dict(equipment_id=20, item_category='equipment', quantity=Decimal(1), from_project='廉江项目',
                  from_project_id=None, from_project_custom='廉江项目', to_project='南靖项目',
                  to_project_id=None, to_project_custom='南靖项目', transfer_date=None, rental_month=None,
                  rental_attribution='not_applicable', i8_sync_status='not_applicable', remark=LADDER_TRANSFER,
                  created_by='migration')
    matches = [r for r in ledger.rows[TRANSFER].values() if r['equipment_id'] == 20 and r['remark'] == LADDER_TRANSFER]
    demand(len(matches) <= 1 and all(all(r[k] == v for k, v in values.items() if k != 'created_by') for r in matches),
           '南靖铝合金梯已存在不同的补录调拨')
    if not matches:
        demand(ledger.rows[ITEM][20]['current_project'] == '廉江项目', '铝合金梯已变更去向，请核对调拨')
        ledger.insert(TRANSFER, **values)
    ledger.update(ITEM, 20, current_project='南靖项目', current_project_id=None,
                  current_project_custom='南靖项目', rental_source_row='197')


def reconcile_prices(ledger: Ledger) -> None:
    items, lines = ledger.rows[ITEM], ledger.rows[LINE]
    indexed = links_by_line(ledger)
    for ids, value in (
        (tuple(range(54, 69)), '1132.74'), ((230, 231), '2068.98'), ((27,), '2122.12'),
        ((86, 87), '1415.93'), ((84, 85), '1415.93'),
    ):
        price = Decimal(value)
        demand(all(items[key]['purchase_price'] == price for key in ids), f'分布设备 {ids} 的购置价已变化')
        matches = [r for key, r in lines.items() if r['month'] in MONTH_TOTALS
                   and tuple(sorted(item for item, _ in indexed[key])) == ids]
        demand({r['month'] for r in matches} == MONTH_TOTALS.keys() and len(matches) == 2,
               f'分布设备 {ids} 的两个月租赁明细不唯一')
        for row in matches:
            demand(row['billing_status'] == 'blank' and row['amount'] is None, f'租赁明细 {row["id"]} 已参与计租')
            ledger.update(LINE, row['id'], original_value=price, custom_unit_price=None,
                          unit_price=product(price, Decimal('0.05')))

    for key in (10, 138):
        line = lines[key]
        demand(line['equipment_id'] == 413 and all(
            line[field] == Decimal('1100.00') for field in ('custom_unit_price', 'unit_price', 'amount')),
            f'晋江皮卡车明细 {key} 的保留单价或金额已变化')

    for key in (414, 415):
        demand(items[key]['purchase_price'] in (None, Decimal('2400.00')), f'等离子切割机 {key} 原值已有其他价格')
        ledger.update(ITEM, key, purchase_price=Decimal('2400.00'))

    for key, row in sorted(lines.items()):
        if (row['monthly_discount_rate'] is None and row['custom_unit_price'] is not None
                and row['custom_unit_price'] == product(row['original_value'], Decimal('0.05'))):
            ledger.update(LINE, key, custom_unit_price=None)


def verified_summary(ledger: Ledger) -> Row:
    lines = ledger.rows[LINE]
    indexed = links_by_line(ledger)
    occupied = {(r['month'], r['equipment_id']) for r in ledger.rows[MEMBER].values()}
    demand(len(occupied) == len(ledger.rows[MEMBER]), '同一设备同月关联了多条租赁明细')
    demand(all(r['equipment_id'] in ledger.rows[ITEM] and r['month'] == lines[r['rental_line_id']]['month']
               for r in ledger.rows[MEMBER].values()), '设备关联的分布档案或月份不符')
    for key, row in lines.items():
        ids = [item for item, _ in indexed[key]]
        demand(row['equipment_id'] == (ids[0] if len(ids) == 1 else None), f'租赁明细 {key} 的旧关联投影不符')
        demand(row['category_label'] == '周转材料' or not ids or row['quantity'] == len(ids),
               f'租赁明细 {key} 的数量与关联台数不符')
    summary = {
        'remaining_backfill_items': sum(r['source_info'] == BACKFILL_SOURCE for r in ledger.rows[ITEM].values()),
        'equipment_qty_not_one': sum(r['item_category'] == 'equipment' and r['quantity'] != 1
                                     for r in ledger.rows[ITEM].values()),
        'rental_lines_without_members': sum(not indexed[key] for key in lines),
        'month_totals': {},
        'month_line_counts': {},
    }
    for month, expected in MONTH_TOTALS.items():
        rows = [r for r in lines.values() if r['month'] == month]
        amount = sum((r['amount'] or Decimal(0) for r in rows), Decimal(0))
        demand(len(rows) == 128 and amount == expected, f'{month} 期望 128 行且合计 {expected}，实际 {len(rows)} 行、{amount}')
        summary['month_totals'][month] = str(amount)
        summary['month_line_counts'][month] = len(rows)
    demand(not any(summary[key] for key in ('remaining_backfill_items', 'equipment_qty_not_one',
                                           'rental_lines_without_members')), '对账后还有补录档案、非单台分布或缺少关联')
    return summary


def constraint_state(db: Connection) -> dict[str, bool]:
    return {name: valid for name, valid in db.execute(sa.text("""
        SELECT conname, convalidated FROM pg_constraint
        WHERE connamespace = current_schema()::regnamespace AND conname IN (
            'ck_m16_equipment_items_equipment_qty', 'ck_m16_equipment_transfers_equipment_qty',
            'ck_m16_equipment_scraps_equipment_qty'
        )
    """))}


def apply_change(db: Connection, table: sa.Table, change: Change) -> Change:
    before, after = change.before, change.after
    if before is None:
        stmt = table.insert().values(after or {})
    else:
        match = table.c.id == before['id']
        actual = db.execute(sa.select(table).where(match)).mappings().one_or_none()
        demand(actual == before, f'{table.name} 记录 {before["id"]} 已变化，事务已停止')
        stmt = (table.delete().where(match) if after is None
                else table.update().where(match).values({k: v for k, v in after.items() if k != 'id'}))
    actual_after = dict(db.execute(stmt.returning(*table.c)).mappings().one())
    return Change(change.table, before, actual_after if after is not None else None)


def lock_tables(db: Connection) -> None:
    ledger_lock(db)
    db.exec_driver_sql(f'LOCK TABLE {", ".join(TABLES)} IN SHARE ROW EXCLUSIVE MODE')


def reconcile(db: Connection, *, apply: bool = False) -> tuple[Row, list[Change], dict[str, bool]]:
    if apply:
        lock_tables(db)
    ledger = Ledger(db)
    checks = constraint_state(db)
    demand(len(checks) == 3, '请先运行设备单台约束迁移')
    verify_candidates(ledger)
    replace_backfills(ledger)
    sync_legacy_links(ledger)
    reconcile_locations(ledger)
    reconcile_prices(ledger)
    summary = verified_summary(ledger)
    summary['pending_mutations'] = len(ledger.changes) + sum(not value for value in checks.values())
    applied: list[Change] = []
    if apply:
        for change in ledger.changes:
            applied.append(apply_change(db, ledger.tables[change.table], change))
        for table in (ITEM, TRANSFER, SCRAP):
            if not checks[f'ck_{table}_equipment_qty']:
                db.exec_driver_sql(f'ALTER TABLE {table} VALIDATE CONSTRAINT ck_{table}_equipment_qty')
        summary.update(verified_summary(Ledger(db)))
        summary['constraints_validated'] = constraint_state(db)
    return summary, applied, checks


def typed_row(table: sa.Table, row: Row | None) -> Row | None:
    if row is None:
        return None
    decoders = {date: date.fromisoformat, datetime: datetime.fromisoformat, Decimal: Decimal}
    return {k: decoders[typ](v) if isinstance(v, str) and (typ := table.c[k].type.python_type) in decoders else v
            for k, v in row.items()}


def undo(db: Connection, journal: Row) -> int:
    lock_tables(db)
    demand(journal['format'] == 1, '撤销文件版本不支持')
    ledger = Ledger(db)
    check = f'ck_{ITEM}_equipment_qty'
    was_invalid = not journal['checks'][check]
    if was_invalid:
        db.exec_driver_sql(f'ALTER TABLE {ITEM} DROP CONSTRAINT {check}')
    for entry in reversed(journal['changes']):
        table = ledger.tables[entry['table']]
        apply_change(db, table, Change(table.name, typed_row(table, entry['after']), typed_row(table, entry['before'])))
    if was_invalid:
        db.exec_driver_sql(f"ALTER TABLE {ITEM} ADD CONSTRAINT {check} CHECK (item_category <> 'equipment' OR quantity = 1) NOT VALID")
    return len(journal['changes'])


def journal_text(changes: list[Change], checks: dict[str, bool], identity: Row) -> str:
    return json.dumps({'format': 1, 'identity': identity, 'checks': checks,
                       'changes': [vars(change) for change in changes]}, ensure_ascii=False, default=str)
