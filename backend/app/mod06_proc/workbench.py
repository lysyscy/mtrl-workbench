"""Mechanical workbench public API. Amounts are decimal yuan strings everywhere.

Saved details/source facts live here; effective six-column amounts use repository.save_mech.
No source-file writes, i8 writes, implicit database setup, or live session acquisition.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from typing import NamedTuple
from uuid import uuid4

from sqlalchemy import Text, case, column as sql_column, func, literal, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DataError

from app.core.errors import MustReportError
from app.core.money import to_money
from app.mod01_projects import service as project_service
from app.mod03_notice import service as notices
from app.mod16_equipment import service as equipment
from app.mod06_proc.company_rental import (CompanyRentalProjection, load_company_rental_projection,
                                           reject_company_rental_write)
from app.mod06_proc.domain import normalize_ym
from app.mod06_proc.models import ProcMechManual
from app.mod06_proc import repository as repo
from app.mod06_proc import workbench_view as view
from app.mod06_proc import mech_reconciliation as recon
from app.mod06_proc import reconciling_items as items
from app.mod06_proc.month_offsets import RELATIONS as OFFSET_RELATIONS, apply_month_offsets, load_offsets, offset_limit
from app.mod06_proc.notice_matching import manual_selection, permanent_target
from app.mod06_proc.mech_reconciliation import total, source_totals
from app.mod06_proc.workbench_records import key, read, write, money, warehouse
from app.mod06_proc.workbench_models import MechanicalMonthOffset, MechanicalNoticeMatch
from app.mod06_proc.workbench_models import MechanicalWorkbenchRecord as Record
from app.mod06_proc.workbench_models import MechanicalWorkbenchPreview as Preview

DEFAULT_KEYWORDS = ['挖机', '挖掘机', '叉车', '铲车', '压路机', '发电机', '塔吊', '履带吊', '升降', '直臂式高空作业车', '直臂车']
CATEGORY_COLUMNS = {'zero': ('mech_2', 'mech_4'), 'monthly': ('mech_3', 'mech_5')}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def settings(s, *, records=None):
    data, revision = read(s, 'settings', records=records)
    return {'shown_projects': list(data.get('shown_projects', [])),
            'plate_keywords': list(data.get('plate_keywords', DEFAULT_KEYWORDS)), 'revision': revision}


def monthly_args(s, data):
    wh = warehouse(s, data.get('warehouse'))
    ym = normalize_ym(data.get('ym'))
    category = data.get('category')
    if not ym or category not in CATEGORY_COLUMNS:
        raise MustReportError('请选择有效月份和零租／包月类别')
    return wh, ym, category


def effective(s, wh, ym, *, lock=False, cached_rows=None, company_rental=None):
    if lock:
        row = repo.mech_row(s, wh, ym)
    elif cached_rows is None:
        row = s.scalar(select(ProcMechManual).where(
            ProcMechManual.warehouse_name == wh, ProcMechManual.ym == ym))
    else:
        row = cached_rows.get((wh, ym))
    if company_rental is None:
        company_rental = load_company_rental_projection(s, through=ym)
    return repo.mech_effective(row, wh, ym, company_rental=company_rental)


def check_effective(s, wh, ym, signature, *, company_rental=None):
    current = effective(s, wh, ym, lock=True, company_rental=company_rental)
    if not signature or signature != current['signature']:
        raise MustReportError('有效月值已变化，请刷新并重新确认')
    return current


def normalize_rows(rows):
    if not isinstance(rows, list) or len(rows) > 10000:
        raise MustReportError('明细格式不正确或超过10000行')
    output, ids = [], set()
    for original in rows:
        if not isinstance(original, dict):
            raise MustReportError('明细必须逐行提供字段')
        row = deepcopy(original)
        row['id'] = str(row.get('id') or uuid4())
        if row['id'] in ids:
            raise MustReportError('明细标识重复，拆合行请明确对应关系')
        ids.add(row['id'])
        for field in ('amount', 'rate', 'sourceNet', 'original'):
            if field in row:
                row[field] = money(row[field], precise=True)
        for field in ('qty', 'plan', 'used'):
            if row.get(field) not in (None, ''):
                try:
                    value = Decimal(str(row[field]))
                except (InvalidOperation, ValueError):
                    # Original quantity text is evidence, never an implicit zero multiplier.
                    row[field] = str(row[field])
                else:
                    if not value.is_finite() or value < 0:
                        raise MustReportError('数量须为非负有限数字或原报文字')
                    row[field] = str(value)
        output.append(row)
    return output


def row_net(row):
    tax = str(row.get('tax') or '').strip()
    gross = row.get('amount')
    if gross is None or not tax:
        return None
    ordinary = '普票' in tax
    match = re.fullmatch(r'(?:专票\s*)?(\d+(?:\.\d+)?)\s*%(?:\s*专票?)?(?:[，,\s].*)?', tax)
    if not ordinary and (not match or Decimal(match[1]) > 100):
        return None
    if (tax == row.get('originalTax') and row.get('original') is not None
            and Decimal(gross) == Decimal(row['original']) and row.get('sourceNet') is not None):
        return row['sourceNet']
    if ordinary:
        return gross
    assert match is not None
    return format(to_money(Decimal(gross) / (1 + Decimal(match[1]) / 100)), '.2f')


def detail_view(s, payload, revision, *, keywords=None, page_only=False):
    if page_only:
        data = {field: payload[field] for field in ('warehouse', 'ym', 'category') if field in payload}
        if 'rows' in payload:
            data['rows'] = [row.copy() for row in payload['rows'] or ()]
    else:
        data = deepcopy(payload)
    if keywords is None:
        keywords = settings(s)['plate_keywords']
    issues = []
    for row in data.get('rows', []):
        missing = []
        if not str(row.get('device') or '').strip():
            missing.append('设备名称')
        net = row_net(row)
        if row.get('amount') is None:
            missing.append('合价')
        if net is None:
            missing.append('票种／税率')
        plate_required = not (data['category'] == 'monthly' and data['ym'] < '2026-06') and not any(
            word in str(row.get('device') or '') for word in keywords)
        plate = str(row.get('plate') or '').strip()
        if plate_required and (not plate or re.fullmatch(r'无|无牌|场内|炮捶|加班.*|有加班', plate)):
            missing.append('车牌')
        if missing:
            issues.append({'id': row['id'], 'fields': missing})
        row['net'] = net
        row['plateRequired'] = plate_required
    amount_rows = [row for row in data.get('rows', []) if row.get('amount') is not None]
    data.update(revision=revision, totals={'gross': total(row['amount'] for row in amount_rows) if amount_rows else None,
                                         'net': total(row['net'] for row in amount_rows) if amount_rows else None}, issues=issues)
    return data


def amount_inputs(rows, *, net=False):
    """Only monetary inputs can replace an explicit process-page manual override."""
    def canonical(value):
        return None if value is None else format(Decimal(str(value)).normalize(), 'f')
    return sorted([[row['id'], canonical(row['amount']), *([
        str(row.get('tax') or '').strip(), canonical(row_net(row))] if net else [])]
        for row in rows if row.get('amount') is not None])


def apply_detail_amounts(s, payload, revision, columns, operator=''):
    wh, ym, cat = (payload[field] for field in ('warehouse', 'ym', 'category'))
    view = detail_view(s, payload, revision)
    current = effective(s, wh, ym)
    basis = {'category': cat, 'detail_revision': revision, 'rows': deepcopy(payload['rows']),
             'source': deepcopy(payload.get('source')), 'operator': operator,
             'at': datetime.now().isoformat(), 'previous_effective': current['values']}
    values = {column: view['totals']['net' if column == CATEGORY_COLUMNS[cat][1] else 'gross']
              for column in columns}
    repo.save_mech(s, ym=ym, warehouse=wh, values=values,
                   detail_sources={column: {**basis, 'amount': value} for column, value in values.items()})
    if not amount_inputs(payload['rows']):
        repo.source_manual(s, warehouse=wh, ym=ym, columns=columns, operator=operator)
    mark_adoption(s, wh, ym, columns)


def restore_missing_detail_month(s, wh, ym, operator='', *, expected_detail_signature=None):
    """Initialize an absent month from both saved categories; existing rows are decisions."""
    wh = warehouse(s, wh)
    ym = normalize_ym(ym)
    if not ym:
        raise MustReportError('请选择有效月份')
    if repo.mech_row(s, wh, ym) is not None:
        if expected_detail_signature is not None:
            raise MustReportError('月金额已存在，请重新核对，不能按缺失月份修复')
        return []
    if (expected_detail_signature is not None and
            expected_detail_signature != detail_signatures(s).get(wh, {}).get(ym, '')):
        raise MustReportError('明细已变化，请重新读取并核对修复范围')
    # Read both categories before creating the shared month carrier.
    saved = [(cat, *read(s, key('details', wh, ym, cat))) for cat in CATEGORY_COLUMNS]
    restored = []
    for cat, payload, revision in saved:
        if amount_inputs(payload.get('rows', [])):
            apply_detail_amounts(s, payload, revision, list(CATEGORY_COLUMNS[cat]), operator)
            restored.append(cat)
    return restored


def store_details(s, wh, ym, cat, old, revision, rows, operator='', extra=None):
    payload = {**old, 'warehouse': wh, 'ym': ym, 'category': cat, 'rows': rows, **(extra or {})}
    for field in ('confirmed_signature', 'confirmation_request', 'confirmation_result', 'previous_effective'):
        payload.pop(field, None)
    new_revision = write(s, key('details', wh, ym, cat), payload, revision)
    view = detail_view(s, payload, new_revision)
    restored = restore_missing_detail_month(s, wh, ym, operator)
    gross, net = CATEGORY_COLUMNS[cat]
    changed = [column for column in (gross, net)
               if amount_inputs(old.get('rows', []), net=column == net) != amount_inputs(rows, net=column == net)]
    if changed and cat not in restored:
        apply_detail_amounts(s, payload, new_revision, changed, operator)
    return view


def save_details(s, data, operator=''):
    wh, ym, cat = monthly_args(s, data)
    repo.lock_mech_month(s, wh, ym)
    record_key = key('details', wh, ym, cat)
    old, revision = read(s, record_key)
    return store_details(s, wh, ym, cat, old, data.get('revision', -1),
                         normalize_rows(data.get('rows')), operator)


def detail_signatures(s):
    """Only nonempty saved details trigger the process-page decision, across categories."""
    grouped = {}
    details = _detail_columns(Record.payload)
    stmt = (select(Record.key, Record.revision, details.c.warehouse, details.c.ym)
            .select_from(Record).join(details, true())
            .where(Record.key.like('details:%'), func.jsonb_array_length(details.c.rows) > 0))
    rows = _read_detail_projection(s, stmt)
    if rows is None:
        records = s.scalars(select(Record).where(Record.key.like('details:%')).execution_options(populate_existing=True))
        rows = [(r.key, r.revision, r.payload['warehouse'], r.payload['ym']) for r in records if r.payload.get('rows')]
    for record_key, revision, wh, ym in rows:
        grouped.setdefault((wh, ym), []).append([record_key, revision])
    result = {}
    for (wh, ym), revisions in grouped.items():
        result.setdefault(wh, {})[ym] = digest(sorted(revisions))
    return result


def save_process_mech(s, *, warehouse, ym, values, confirmed=False, effective_signature='',
                      detail_signature='', operator=''):
    """One transaction checks the decision, changes source and saves only edited cells."""
    reject_company_rental_write(values)
    current = effective(s, warehouse, ym, lock=True)
    has_row = repo.mech_row(s, warehouse, ym) is not None
    changed = {column: value for column, value in values.items()
               if (None if current['values'][column] is None else Decimal(current['values'][column])) != value
               or value is None and not has_row}
    if not changed:
        return
    details = detail_signatures(s).get(warehouse, {}).get(ym, '')
    if details or any(current['sources'][column]['mode'] == 'detail' for column in changed):
        if confirmed is not True:
            raise MustReportError('同项目同月已有机械明细，请确认后保存手填金额；原明细保留。')
        check_effective(s, warehouse, ym, effective_signature)
        if detail_signature != details:
            raise MustReportError('机械明细已变化，请重读并重新确认金额。')
        repo.source_manual(s, warehouse=warehouse, ym=ym, columns=list(changed), operator=operator)
    repo.save_mech(s, warehouse=warehouse, ym=ym, values=changed, project_id=None, allow_empty=True)


def source_manual(s, data, operator=''):
    wh = warehouse(s, data.get('warehouse'))
    ym = normalize_ym(data.get('ym'))
    columns = data.get('columns')
    if (not ym or not isinstance(columns, list) or not columns or
            any(not isinstance(column, str) or column not in {f'mech_{i}' for i in range(6)} for column in columns)):
        raise MustReportError('请选择有效月份和金额格')
    reject_company_rental_write(columns)
    if data.get('confirmed') is not True:
        raise MustReportError('请明确确认切换为手填')
    check_effective(s, wh, ym, data.get('effective_signature'))
    repo.source_manual(s, warehouse=wh, ym=ym, columns=list(dict.fromkeys(columns)), operator=operator)
    return effective(s, wh, ym)


def rebase_empty_month(s, wh, ym, row, history):
    """Move only this cleared month's existing delta into the active reference bases."""
    if not history:
        return history
    history_key = key('history', wh)
    adopted, _ = read(s, key('adoption', wh, ym))
    records = {history_key: Record(key=history_key, payload=history, revision=0),
               key('adoption', wh, ym): Record(payload=adopted, revision=0)}
    present, absent = {wh: [row]}, {wh: []}
    rebased = deepcopy(history)
    company_rental = CompanyRentalProjection()
    if history.get('report_total') is not None:
        contribution = (Decimal(report_total(s, wh, records=records, manual_rows=present)) -
                        Decimal(report_total(s, wh, records=records, manual_rows=absent)))
        rebased['report_total'] = format(Decimal(str(history['report_total'])) + contribution, 'f')

    def adjust(base, period):
        with_month = cumulative(s, wh, period, records=records, manual_rows=present, company_rental=company_rental)
        without_month = cumulative(s, wh, period, records=records, manual_rows=absent, company_rental=company_rental)
        return {category: (format(Decimal(str(amount)) + Decimal(with_month[category]) -
                                  Decimal(without_month[category]), 'f')
                           if category != 'company' and amount is not None and with_month.get(category) is not None else amount)
                for category, amount in base.items()}

    for period, base in history.get('cumulative_at', {}).items():
        rebased['cumulative_at'][period] = adjust(base, period)
    # Later months use category_totals and reference_months, rather than a dated reference_at.
    fallback = {**history, 'cumulative_at': {}, 'reference_at': {}}
    records[history_key].payload = fallback
    if history.get('category_totals'):
        rebased['category_totals'] = adjust(history['category_totals'], max(ym, history.get('base_month') or ym))
    cleared = dict.fromkeys(repo.MECH_KEYS[1:], '0.00')
    rebased.setdefault('reference_months', {}).setdefault(ym, {}).update(cleared)
    for period, references in rebased.get('reference_at', {}).items():
        if period >= ym:
            references.setdefault(ym, {}).update(cleared)
    effective_base = rebased.get('effective_base', {})
    old_month = effective_base.pop(ym, {})
    if 'mech_0' in old_month:
        effective_base[ym] = {'mech_0': old_month['mech_0']}
    return rebased


def empty_month_remove(s, data, operator=''):
    from sqlalchemy import func
    from app.mod06_proc.models import (BATCH_ACTIVE, ProcHistoryBatch, ProcHistorySnapshot,
                                       ProcMechImportChange)

    wh = warehouse(s, data.get('warehouse'))
    ym = normalize_ym(data.get('ym'))
    if not ym:
        raise MustReportError('请选择有效月份')
    if data.get('confirmed') is not True:
        raise MustReportError('请明确确认删除空月份')
    equipment.lock_ledger(s)
    company_rental = load_company_rental_projection(s, through=ym)
    if ym in company_rental.amounts.get(wh, {}):
        raise MustReportError('该月有工程公司内租核定记录或设备租赁明细，不能删除')
    current = check_effective(s, wh, ym, data.get('effective_signature'), company_rental=company_rental)
    row = repo.mech_row(s, wh, ym)
    if row is None:
        raise MustReportError('该月没有可删除的机械记录')
    if any(Decimal(value or '0') != 0 for value in current['values'].values()):
        raise MustReportError('该月机械费尚有金额，不能删除')
    if any(current['sources'][column].get('mode') == 'detail' for column in repo.MECH_KEYS[1:]):
        raise MustReportError('该月仍有明细确认金额，不能删除')
    details = list(s.scalars(select(Record).where(Record.key.in_(
        [key('details', wh, ym, category) for category in CATEGORY_COLUMNS])).with_for_update()))
    if any(record.payload.get('rows') for record in details):
        raise MustReportError('该月仍有设备明细，不能删除')
    if any(item.get('warehouse') == wh and item.get('ym') == ym for item in repo.load_inv_rows(s)):
        raise MustReportError('该月仍有库存单据，不能删除')
    batches = list(s.scalars(select(ProcHistoryBatch).where(
        ProcHistoryBatch.warehouse_name == wh, ProcHistoryBatch.status == BATCH_ACTIVE).with_for_update()))
    snapshots = list(s.scalars(select(ProcHistorySnapshot).where(
        ProcHistorySnapshot.warehouse_name == wh, ProcHistorySnapshot.ym == ym,
        ProcHistorySnapshot.batch_no.in_([batch.batch_no for batch in batches])).with_for_update()))
    material_columns = [f'{direction}_{i}' for direction in ('in', 'out') for i in range(5)]
    if any(Decimal(str(getattr(snapshot, column) or 0)) != 0
           for snapshot in snapshots for column in material_columns):
        raise MustReportError('该月仍有材料金额，不能删除')
    history_key = key('history', wh)
    history_record = s.scalar(select(Record).where(Record.key == history_key).with_for_update()
                              .execution_options(populate_existing=True))
    history = deepcopy(history_record.payload) if history_record else {}
    revision = history_record.revision if history_record else 0
    rebased = rebase_empty_month(s, wh, ym, row, history)
    changes = list(s.scalars(select(ProcMechImportChange).where(
        ProcMechImportChange.warehouse_name == wh, ProcMechImportChange.ym == ym).with_for_update()))
    affected = {snapshot.batch_no for snapshot in snapshots}
    batch_counts = {batch.batch_no: s.scalar(select(func.count()).select_from(ProcHistorySnapshot).where(
        ProcHistorySnapshot.batch_no == batch.batch_no)) - sum(snapshot.batch_no == batch.batch_no for snapshot in snapshots)
        for batch in batches if batch.batch_no in affected}

    def saved_row(item):
        return json.loads(json.dumps({column.key: getattr(item, column.key)
                                      for column in item.__table__.columns}, default=str))

    audit_key = key('empty-month-removal', wh, ym, str(uuid4()))
    audit = {'warehouse': wh, 'ym': ym, 'operator': operator, 'at': datetime.now().isoformat(),
             'effective_before': current, 'mechanical_row': saved_row(row), 'history_before': history,
             'snapshots': [saved_row(snapshot) for snapshot in snapshots],
             'batches_before': [saved_row(batch) for batch in batches if batch.batch_no in affected],
             'import_changes': [saved_row(change) for change in changes]}
    with s.begin_nested():
        write(s, audit_key, audit, 0)
        if history:
            write(s, history_key, rebased, revision)
        for snapshot in snapshots:
            s.delete(snapshot)
        for batch in batches:
            if batch.batch_no in batch_counts:
                batch.row_count = batch_counts[batch.batch_no]
        s.delete(row)
        s.flush()
    return {'removed': True, 'warehouse': wh, 'ym': ym, 'audit_key': audit_key,
            'removed_snapshots': len(snapshots), 'report_total': report_total(s, wh)}


def internal_save(s, data):
    wh = warehouse(s, data.get('warehouse'))
    ym = normalize_ym(data.get('ym'))
    if not ym:
        raise MustReportError('月份格式不正确')
    values = data.get('values') or {}
    reject_company_rental_write(values)
    if set(values) != {'mech_1'}:
        raise MustReportError('此处仅保存租赁公司内租金额')
    check_effective(s, wh, ym, data.get('effective_signature'))
    parsed = {k: Decimal(money(v, nullable=False)) for k, v in values.items()}
    repo.save_mech(s, ym=ym, warehouse=wh, values=parsed)
    mark_adoption(s, wh, ym, list(parsed))
    return effective(s, wh, ym)


def mark_adoption(s, wh, ym, columns):
    record_key = key('adoption', wh, ym)
    old, revision = read(s, record_key)
    versions = {c: old.get('versions', {}).get(c, revision) for c in old.get('columns', [])}
    for column in columns:
        versions[column] = versions.get(column, 0) + 1
    write(s, record_key, {'columns': sorted(versions), 'versions': versions}, revision)


def merge_rows(baseline, incoming, current):
    """Stable ids only; uncertain insertion/deletion is a row-level decision."""
    b, n, c = ({r['id']: r for r in rows} for rows in (baseline, incoming, current))
    merged, conflicts = [], []
    for row_id in dict.fromkeys([*c, *n, *b]):
        before, new, present = b.get(row_id), n.get(row_id), c.get(row_id)
        if new == before:
            chosen = present
        elif present == before or new == present:
            chosen = new
        elif before is None or new is None or present is None:
            conflict_id = row_id + ':__row__'
            conflicts.append({'id': conflict_id, 'row_id': row_id, 'field': '__row__',
                              'baseline': before, 'incoming': new, 'current': present})
            chosen = present
        else:
            chosen = dict(present)
            for field in set(before) | set(new) | set(present):
                bv, nv, cv = before.get(field), new.get(field), present.get(field)
                if nv == bv:
                    continue
                if cv == bv or cv == nv:
                    if field in new:
                        chosen[field] = nv
                    else:
                        chosen.pop(field, None)
                else:
                    conflicts.append({'id': row_id + ':' + field, 'row_id': row_id, 'field': field,
                                      'baseline': bv, 'incoming': nv, 'current': cv})
        if chosen is not None:
            merged.append(deepcopy(chosen))
    return merged, conflicts


def make_preview(s, kind, data, payload):
    request_id = str(data.get('request_id') or uuid4())
    preview_id = digest([kind, request_id])[:64]
    existing = s.get(Preview, preview_id)
    request_hash = digest(data)
    if existing:
        if existing.payload.get('request_hash') != request_hash:
            raise MustReportError('同一请求标识不能用于不同内容')
        return {'preview_id': preview_id, **deepcopy(existing.payload), 'result': existing.result}
    payload = {**payload, 'request_hash': request_hash}
    s.add(Preview(id=preview_id, kind=kind, payload=payload))
    s.flush()
    return {'preview_id': preview_id, **payload}


def get_preview(s, data, kind):
    preview = s.scalar(select(Preview).where(Preview.id == str(data.get('preview_id'))).with_for_update())
    if not preview or preview.kind != kind:
        raise MustReportError('找不到对应预览，请重新预览')
    return preview


def record_details(s, data, operator=''):
    """Trusted local skill entry: revision-checked source merge and one atomic write."""
    request_id = str(data.get('request_id') or '').strip()
    if not request_id or len(request_id) > 160:
        raise MustReportError('录入须提供本批请求标识')
    repo.lock_mech_month(s, 'recording', request_id)
    request_hash = digest({**data, 'batches': [{k: v for k, v in batch.items() if k != 'revision'}
                                            for batch in data.get('batches', [])]})
    receipt_key = key('recording', request_id)
    receipt, _ = read(s, receipt_key)
    if receipt:
        if receipt['request_hash'] != request_hash:
            raise MustReportError('同一请求标识不能用于不同内容')
        return deepcopy(receipt['result'])
    incoming = data.get('batches') or []
    if not isinstance(incoming, list) or not incoming:
        raise MustReportError('没有可录入的明细')
    scopes = [monthly_args(s, item) for item in incoming]
    if len(set(scopes)) != len(scopes):
        raise MustReportError('同批项目／月份／类别重复')
    for wh, ym in sorted({(wh, ym) for wh, ym, _ in scopes}):
        repo.lock_mech_month(s, wh, ym)
    batches = []
    resolutions = data.get('resolutions') or {}
    # Resolve every scope before mutating any detail/effective record.
    for item, (wh, ym, cat) in zip(incoming, scopes, strict=False):
        record_key = key('details', wh, ym, cat)
        old, revision = read(s, record_key)
        if revision != item.get('revision'):
            raise MustReportError('明细已变化，请重新读取并核对本批')
        rows_in = normalize_rows(item.get('rows'))
        if not rows_in or not item.get('source'):
            raise MustReportError('录入须有明细及原报来源，整类清空请在明细页办理')
        merged, conflicts = merge_rows(old.get('baseline_rows', []), rows_in, old.get('rows', []))
        rows = {row['id']: row for row in merged}
        for conflict in conflicts:
            choice = resolutions.get(record_key + '|' + conflict['id'], resolutions.get(conflict['id']))
            if choice not in ('incoming', 'current'):
                raise MustReportError(f"原报与现有明细有修订冲突，请逐项选择：{wh} {ym} {cat} {conflict['id']}")
            chosen = conflict[choice]
            if conflict['field'] == '__row__':
                if chosen is None:
                    rows.pop(conflict['row_id'], None)
                else:
                    rows[conflict['row_id']] = deepcopy(chosen)
            else:
                rows[conflict['row_id']][conflict['field']] = chosen
        batches.append((item, wh, ym, cat, old, revision, list(rows.values()), rows_in))
    results = []
    for item, wh, ym, cat, old, revision, rows, rows_in in batches:
        version = {'source': deepcopy(item['source']), 'rows': rows_in, 'request_id': request_id}
        saved = store_details(s, wh, ym, cat, old, revision, rows, operator, {
            'baseline_rows': rows_in, 'source': deepcopy(item['source']),
            'versions': [*old.get('versions', []), version]})
        results.append({k: saved[k] for k in ('warehouse', 'ym', 'category', 'revision', 'totals')})
    result = {'ok': True, 'request_id': request_id, 'batches': results}
    write(s, receipt_key, {'request_hash': request_hash, 'result': result}, 0)
    return result


def normalize_sources(sources):
    result = {}
    for kind in ('usage', 'project', 'team'):
        rows, ids = [], set()
        for source in sources.get(kind, []):
            row = deepcopy(source)
            document_id = str(row.get('id') or row.get('bill') or '')
            if not document_id or document_id in ids:
                raise MustReportError('i8来源缺少唯一单据标识或单据重复')
            ids.add(document_id)
            row['id'] = document_id
            row['amount'] = money(row.get('amount'))
            row['approval'] = money(row.get('approval'))
            rows.append(row)
        result[kind] = sorted(rows, key=lambda r: r['id'])
    return result


def i8_preview(s, data):
    projects, seen = [], set()
    overrides = items.cycle_map(s)
    grouped = reconciliation_items(s)
    for item in data.get('projects') or []:
        wh = warehouse(s, item.get('warehouse'))
        if wh in seen:
            raise MustReportError('同批i8项目重复')
        seen.add(wh)
        sources = normalize_sources(item.get('sources') or {})
        old, revision = read(s, key('i8', wh))
        complete = all(item.get('complete', {}).get(kind) is True and kind in item.get('sources', {})
                       for kind in ('usage', 'project', 'team'))
        no_records = complete and not any(sources.values()) and (not old or item.get('source_status') == 'no-records')
        source_status = 'no-records' if no_records else 'available' if complete else 'incomplete'
        totals = source_totals(sources)
        if no_records:
            totals = dict.fromkeys(('usage', 'project', 'team'))
        check_key = key('i8-check', wh)
        _, check_revision = read(s, check_key)
        write(s, check_key, {'warehouse': wh, 'projectId': str(item.get('projectId') or ''),
                            'source_status': source_status, 'fetched_at': item.get('fetched_at'),
                            'scope': deepcopy(item.get('scope', data.get('scope')))}, check_revision)
        old_totals = old.get('totals', {})
        diff = recon.adoption_diff(wh, old, {'sources': sources}, overrides)
        unmapped_bills = [{'kind': kind, **recon.bill_view(wh, kind, row, overrides)}
                          for kind, rows in sources.items() for row in rows
                          if recon.bill_month(wh, kind, row, overrides) == recon.UNMAPPED]
        diff['unmapped_count'] = len(unmapped_bills)
        reduction = bool(diff['removed']) or any(
            new_total is not None and (old_total := old_totals.get(kind)) is not None
            and Decimal(new_total) < Decimal(old_total) for kind, new_total in totals.items())
        changed = not no_records and (any(diff[k] for k in ('added', 'changed', 'removed'))
                                      or (complete and old_totals != totals))
        impact = i8_preview_impact(s, wh, old_totals, totals, grouped.get(wh, [])) if complete and not no_records else None
        projects.append({'warehouse': wh, 'sources': sources, 'totals': totals, 'complete': complete and not no_records,
                         'source_status': source_status,
                         'projectId': str(item.get('projectId') or ''),
                         'unknown_documents': [{'kind': kind, **r} for kind, rows in sources.items() for r in rows
                                               if r.get('approval' if kind == 'team' else 'amount') is None],
                         'fetched_at': item.get('fetched_at'), 'scope': item.get('scope', data.get('scope')),
                         'revision': revision, 'before': old, 'reduction': reduction, 'changed': changed,
                         'diff': diff, 'unmapped_bills': unmapped_bills, 'impact': impact})
    unmapped_projects = []
    for original in data.get('unmapped_projects') or []:
        project_id = str(original.get('projectId') or original.get('project_id') or '')
        if not project_id:
            raise MustReportError('未匹配项目须保留i8项目原键')
        sources = normalize_sources(original.get('sources') or {})
        unmapped_projects.append({'projectId': project_id,
                'projectName': str(original.get('projectName') or original.get('project_name') or ''),
                'sources': sources, 'totals': source_totals(sources),
                'counts': {kind: len(rows) for kind, rows in sources.items()},
                'candidate_warehouses': deepcopy(original.get('candidate_warehouses', []))})
    missing_projects = []
    if data.get('full_scope'):
        for row in s.scalars(select(Record).where(Record.key.like('i8:%')).order_by(Record.key)):
            old = row.payload
            if old['warehouse'] not in seen:
                missing_projects.append({'warehouse': old['warehouse'], 'totals': old['totals'],
                                         'fetched_at': old.get('fetched_at')})
    return make_preview(s, 'i8', data, {'projects': projects, 'unmapped_projects': unmapped_projects,
                                        'missing_projects': missing_projects})


def i8_confirm(s, data):
    preview = get_preview(s, data, 'i8')
    selected = set(data.get('warehouses') or [])
    if not selected or selected - {p['warehouse'] for p in preview.payload['projects']}:
        raise MustReportError('请选择预览中的项目')
    adopted = set((preview.result or {}).get('warehouses', []))
    if selected <= adopted:
        return deepcopy(preview.result)
    projects = [p for p in preview.payload['projects'] if p['warehouse'] in selected - adopted]
    reason = data.get('reduction_reason')
    reduction_reason = reason.strip() if isinstance(reason, str) else ''
    for item in projects:
        if item.get('source_status') == 'no-records':
            raise MustReportError('本次来源无记录，不能将首次未取得的累计按0采用')
        if not item['complete']:
            raise MustReportError('三类来源未完整取得，项目旧值保持不变')
        if read(s, key('i8', item['warehouse']))[1] != item['revision']:
            raise MustReportError('预览后i8已更新，请重新预览')
        if item['reduction'] and not (data.get('allow_reduction') is True and reduction_reason):
            raise MustReportError('单据减少或金额降低，须核实查询范围并填写采用依据')
    overrides = items.cycle_map(s)
    for item in projects:
        if not item['changed']:
            continue
        wh = item['warehouse']
        payload = {k: deepcopy(item[k]) for k in ('warehouse', 'sources', 'totals', 'complete', 'source_status',
                                                  'projectId', 'unknown_documents', 'fetched_at', 'scope')}
        payload['reduction_reason'] = reduction_reason
        diff = {**recon.adoption_diff(wh, item['before'], payload, overrides),
                'adopted_at': datetime.now(recon.BEIJING).isoformat()}
        write(s, key('i8', wh), payload, item['revision'])
        diff_key = key('i8-diff', wh)
        write(s, diff_key, diff, read(s, diff_key)[1])
    preview.result = {'ok': True, 'warehouses': sorted(selected | adopted)}
    s.flush()
    return deepcopy(preview.result)


def history_basis(s, wh, *, records=None, manual_rows=None):
    history, revision = read(s, key('history', wh), records=records)
    rows = (list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh)))
            if manual_rows is None else manual_rows.get(wh, []))
    values = {r.ym: {f'mech_{i}': money(getattr(r, f'mech_{i}')) for i in range(6)} for r in rows}
    adoptions = {r.ym: adoption_versions(s, wh, r.ym, records=records) for r in rows}
    return {'warehouse': wh, 'revision': revision, 'signature': digest([values, adoptions]), 'can_initialize': not revision,
            'base_month': history.get('base_month', ''), 'category_totals': deepcopy(history.get('category_totals', {})),
            'i6': history.get('i6'), 'note': str(history.get('source', {}).get('note') or '')}


def initialize_history(s, data, operator='', *, reference_months=None, source=None):
    """Establish an explicitly confirmed cumulative opening; never rewrite monthly facts.

    File-based repairs may supply the source's included monthly components. The
    interactive action anchors the entered cumulative to the current saved months.
    Existing imported references cannot be replaced through this entry point.
    """
    wh = warehouse(s, data.get('warehouse'))
    # Validate and anchor the exact same captured rows. A later concurrent monthly
    # change is then a delta, never swallowed by a second read into the opening.
    rows = list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh)))
    records = {r.key: r for r in s.scalars(select(Record).where(
        (Record.key == key('history', wh)) | Record.key.like('adoption:%')))}
    basis = history_basis(s, wh, records=records, manual_rows={wh: rows})
    if not basis['can_initialize'] or data.get('revision') != 0:
        raise MustReportError('已有累计起点，不能重复初始化或覆盖原历史参考')
    if not data.get('effective_signature') or basis['signature'] != data['effective_signature']:
        raise MustReportError('已录入月值已变化，请刷新后重新核对累计起点')
    month = normalize_ym(data.get('base_month'))
    note = str(data.get('note') or '').strip()
    if not month or not note:
        raise MustReportError('请填写累计截止月和已确认的来源说明')
    categories = data.get('category_totals') or {}
    amounts = {k: money(categories.get(k), nullable=k not in ('zero', 'monthly', 'internal'))
               for k in ('zero', 'monthly', 'internal', 'company', 'weekly')}
    i6 = money(data.get('i6'), nullable=False)
    rows = [r for r in rows if r.ym <= month]
    initial = {r.ym: {f'mech_{i}': money(getattr(r, f'mech_{i}')) for i in range(6)} for r in rows}
    refs = deepcopy(initial)
    if reference_months is not None:
        refs = {}
        for ym, values in reference_months.items():
            if normalize_ym(ym) != ym or ym > month:
                raise MustReportError('原累计已含月份须为截止月以内的有效月份')
            if any(k not in {f'mech_{i}' for i in range(6)} for k in values):
                raise MustReportError('原累计月份字段无效')
            refs[ym] = {k: money(v) for k, v in values.items()}
    payload = {'warehouse': wh, 'base_month': month, 'category_totals': amounts, 'i6': i6,
               'report_total': total(amounts[k] for k in ('zero', 'monthly', 'internal')),
               'reference_months': refs, 'effective_base': initial,
               'adoption_base': {r.ym: adoption_versions(s, wh, r.ym, records=records) for r in rows},
               'source': {**deepcopy(source or {}), 'kind': 'cumulative-opening', 'note': note,
                          'operator': operator, 'confirmed_at': datetime.now().isoformat()}}
    revision = write(s, key('history', wh), payload, 0)
    return {'warehouse': wh, 'revision': revision}


def adoption_versions(s, wh, ym, *, records=None):
    adopted, revision = read(s, key('adoption', wh, ym), records=records)
    return {c: adopted.get('versions', {}).get(c, revision) for c in adopted.get('columns', [])}


def adopted_after_history(s, history, wh, ym, column, *, records=None):
    versions = adoption_versions(s, wh, ym, records=records)
    if history.get('source', {}).get('kind') == 'cumulative-opening':
        return versions.get(column, 0) != history.get('adoption_base', {}).get(ym, {}).get(column, 0)
    return column in versions


def report_total(s, wh, *, records=None, manual_rows=None):
    history, _ = read(s, key('history', wh), records=records)
    rows = (list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh)))
            if manual_rows is None else manual_rows.get(wh, []))
    if not history:
        return None
    base = money(history.get('report_total'), precise=True)
    if base is None:
        return None
    refs = history.get('reference_months', {})
    delta = Decimal(0)
    for row in rows:
        for column in ('mech_1', 'mech_2', 'mech_3'):
            reference = refs.get(row.ym, {}).get(column)
            current = money(getattr(row, column))
            initial = history.get('effective_base', {}).get(row.ym, {}).get(column)
            if (row.ym <= str(history.get('base_month') or '') and current == initial
                    and not adopted_after_history(s, history, wh, row.ym, column, records=records)):
                continue
            if reference is None:
                if history.get('source', {}).get('kind') == 'cumulative-opening':
                    reference = initial or '0.00'
                elif row.ym <= str(history.get('base_month') or ''):
                    continue
                else:
                    reference = '0.00'
            delta += Decimal(current or '0') - Decimal(str(reference))
    return format(to_money(Decimal(base) + delta), '.2f')


def cumulative(s, wh, ym, *, records=None, manual_rows=None, company_rental=None):
    history, _ = read(s, key('history', wh), records=records)
    reference = history.get('cumulative_at', {}).get(ym, {})
    if not reference and ym >= str(history.get('base_month') or '~'):
        reference = history.get('category_totals', {})
    refs = history.get('reference_at', {}).get(ym, history.get('reference_months', {}))
    mapping = {'zero': 'mech_2', 'monthly': 'mech_3', 'internal': 'mech_1'}
    rows = (list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh, ProcMechManual.ym <= ym)))
            if manual_rows is None else [r for r in manual_rows.get(wh, []) if r.ym <= ym])
    result = {}
    for category in ('zero', 'monthly', 'weekly', 'internal'):
        base = reference.get(category)
        if base is None:
            result[category] = None
            continue
        amount = Decimal(str(base))
        column = mapping.get(category)
        if column:
            for row in rows:
                old = refs.get(row.ym, {}).get(column)
                initial = history.get('effective_base', {}).get(row.ym, {}).get(column)
                if (money(getattr(row, column)) == initial
                        and not adopted_after_history(s, history, wh, row.ym, column, records=records)):
                    continue
                if old is not None:
                    amount += Decimal(str(getattr(row, column) or 0)) - Decimal(str(old))
                elif history.get('source', {}).get('kind') == 'cumulative-opening':
                    amount += Decimal(str(getattr(row, column) or 0)) - Decimal(str(initial or 0))
                elif row.ym > str(history.get('base_month') or '~'):
                    amount += Decimal(str(getattr(row, column) or 0))
        result[category] = format(to_money(amount), '.2f')
    if company_rental is None:
        company_rental = load_company_rental_projection(s, through=ym)
    result['company'] = company_rental.cumulative(wh, ym)
    return result


def reconciliation_items(s, records=None):
    if records is None:
        records = {row.key: row for row in s.scalars(select(Record).where(
            Record.key.like('ignore:%') | Record.key.like('matter:%') | Record.key.like('reconciling-item:%')))}
    return items.grouped_items(records, recon.as_of_month())


def reconciliation_amounts(report, i6, totals):
    usage, project, team = (totals.get(k) for k in recon.KINDS)
    return {'report': (report, total([i6, usage])), 'internal': (usage, total([project, team]))}


def i8_preview_impact(s, wh, old_totals, totals, grouped):
    history, _ = read(s, key('history', wh))
    i6 = money(history.get('i6'), precise=True)
    report = report_total(s, wh)
    before = reconciliation_amounts(report, i6, old_totals)
    after = reconciliation_amounts(report, i6, totals)
    impact = {}
    for relation, (baseline, comparison) in after.items():
        raw = recon.difference(comparison, baseline)
        account = recon.account(raw, [item for item in grouped if item['relation'] == relation])
        old_baseline, old_comparison = before[relation]
        impact[relation] = {'delta': recon.difference(raw, recon.difference(old_comparison, old_baseline)),
                            'needs_clearing_review': account['needs_clearing_review']}
    return impact


def reconciliations(s, warehouses, *, records=None, manual_rows=None, page_only=False, grouped=None, cycle_map=None):
    if grouped is None:
        grouped = reconciliation_items(s, records)
    overrides = cycle_map if cycle_map is not None else items.cycle_map(s, records=records)
    result, bill_differences = [], []
    for wh in warehouses:
        history, _ = read(s, key('history', wh), records=records)
        snapshot, revision = read(s, key('i8', wh), records=records)
        check, _ = read(s, key('i8-check', wh), records=records)
        totals = snapshot.get('totals', {})
        usage, project, team = (totals.get(k) for k in ('usage', 'project', 'team'))
        i6 = money(history.get('i6'), precise=True)
        report_left = report_total(s, wh, records=records, manual_rows=manual_rows)
        rows = (list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh)))
                if manual_rows is None else manual_rows.get(wh, []))
        known = [money(getattr(r, column)) for r in rows for column in ('mech_1', 'mech_2', 'mech_3')
                 if getattr(r, column) is not None]
        recorded_months = sorted({r.ym for r in rows if any(getattr(r, c) is not None for c in ('mech_1', 'mech_2', 'mech_3'))})
        for relation, (baseline, comparison) in reconciliation_amounts(report_left, i6, totals).items():
            raw = recon.difference(comparison, baseline)
            ignored, ignore_revision = read(s, key('ignore', wh, relation), records=records)
            ignored_amount = items.reverse_amount(ignored.get('amount', '0.00'))
            account = recon.account(raw, [i for i in grouped.get(wh, []) if i['relation'] == relation])
            missing = []
            if relation == 'report':
                if report_left is None:
                    missing.append('累计起点待补')
                if i6 is None:
                    missing.append('固定i6待补')
            if (usage is None if relation == 'report' else any(v is None for v in (usage, project, team))):
                missing.append('来源金额待补' if snapshot else
                               '本次i8来源无记录' if check.get('source_status') == 'no-records' else
                               'i8本次取数待采用' if check.get('source_status') == 'available' else
                               '本次i8来源未齐' if check else 'i8尚未取得')
            result.append({'warehouse': wh, 'relation': relation, 'left': baseline, 'right': comparison,
                           'raw': raw, 'ignored': ignored_amount, 'pending': account['unexplained'], **account,
                           'revision': ignore_revision, 'i8_revision': revision,
                           'fetched_at': snapshot.get('fetched_at'), 'scope': deepcopy(snapshot.get('scope')),
                           'unknown_documents': deepcopy([view.source_row(row) for row in snapshot.get('unknown_documents', [])]
                                                         if page_only else snapshot.get('unknown_documents', [])),
                           'recorded_total': total(known) if relation == 'report' and known else None,
                           'recorded_months': recorded_months if relation == 'report' else [],
                           'i8_usage': usage, 'missing_reasons': missing,
                           'i8_checked_at': check.get('fetched_at'), 'i8_source_status': check.get('source_status'),
                           'i6': i6 if relation == 'report' else None})
        for row in snapshot.get('sources', {}).get('team', []):
            a, b = row.get('amount'), row.get('approval')
            if a is not None and b is not None and a != b:
                fact = digest([wh, row['id'], a, b])
                ignored, ignore_revision = read(s, key('document-ignore', wh, fact), records=records)
                bill_differences.append({**deepcopy(view.source_row(row) if page_only else row), 'warehouse': wh, 'document_id': row['id'],
                                         'fact': fact, 'settlement': a, 'approval': b,
                                         'title': str(row.get('title') or ''),
                                         'month': recon.bill_month(wh, 'team', row, overrides),
                                         'difference': money(Decimal(b) - Decimal(a), nonnegative=False),
                                         'ignored': bool(ignored.get('ignored')), 'revision': ignore_revision})
    return result, bill_differences


def ignore(s, data):
    wh = warehouse(s, data.get('warehouse'))
    relation = data.get('relation')
    if relation not in ('report', 'internal'):
        raise MustReportError('核对关系不正确')
    row = next(r for r in reconciliations(s, [wh])[0] if r['relation'] == relation)
    if ('raw' in data and data['raw'] != row['raw']) or ('i8_revision' in data and data['i8_revision'] != row['i8_revision']):
        raise MustReportError('核对数据已变化，请刷新后重新确认忽略')
    if row['raw'] is None:
        raise MustReportError('来源不完整，不能忽略未知差额')
    amount = '0.00' if data.get('undo') else total([row['ignored'], row['unexplained']])
    revision = write(s, key('ignore', wh, relation), {'warehouse': wh, 'relation': relation,
                                                    'amount': items.reverse_amount(amount)}, data.get('revision', -1))
    return {'amount': amount, 'revision': revision}


def document_ignore(s, data):
    wh = warehouse(s, data.get('warehouse'))
    rows = reconciliations(s, [wh])[1]
    row = next((r for r in rows if r['document_id'] == str(data.get('document_id'))), None)
    if not row or (data.get('fact') and data['fact'] != row['fact']):
        raise MustReportError('单据两额事实已变化，请刷新后确认')
    revision = write(s, key('document-ignore', wh, row['fact']), {'ignored': not bool(data.get('undo'))}, data.get('revision', -1))
    return {'revision': revision, 'ignored': not bool(data.get('undo'))}


def matter_save(s, data):
    wh = warehouse(s, data.get('warehouse'))
    text = str(data.get('text') or '').strip()
    if not text:
        raise MustReportError('请写一句事项／处理备注')
    matter_id = str(data.get('id') or uuid4())
    record_key = key('matter', matter_id)
    old, _ = read(s, record_key)
    if old.get('migrated_to') or old.get('withdrawn'):
        raise MustReportError('该事项已转换或撤回，请刷新后重试')
    payload = {**old, 'id': matter_id, 'warehouse': wh, 'text': text,
               'completed': bool(data.get('completed')), 'metadata': {**old.get('metadata', {}), **(data.get('metadata') or {})}}
    revision = write(s, record_key, payload, data.get('revision', 0))
    return {**payload, 'revision': revision}


class _ReportRecord(NamedTuple):
    key: str
    revision: int
    payload: dict


def _detail_columns(payload):
    return func.jsonb_to_record(payload).table_valued(
        sql_column('warehouse', Text), sql_column('ym', Text), sql_column('category', Text),
        sql_column('rows', JSONB)).render_derived(with_types=True)


def _read_detail_projection(s, stmt):
    """SQL 提取遇到历史 JSON 中的 NUL 或孤立代理项时，改由原 JSON 解码器读取。"""
    try:
        with s.begin_nested():
            return s.execute(stmt).all()
    except DataError as exc:
        if getattr(exc.orig, 'sqlstate', None) not in ('22P05', '22P02', '22023'):
            raise
    return None


def _report_records(s, eligible, page_month):
    is_detail = Record.key.like('details:%')
    details = _detail_columns(case((is_detail, Record.payload), else_=literal({}, type_=JSONB)))
    rows = details.c.rows
    if page_month:
        rows = case((details.c.ym == page_month, rows), else_=None)
    stmt = (select(Record.key, Record.revision, case((~is_detail, Record.payload)),
                   details.c.warehouse, details.c.ym, details.c.category, rows)
            .select_from(Record).join(details, true()).where(*eligible))
    projected = _read_detail_projection(s, stmt)
    if projected is None:
        return {r.key: r for r in s.scalars(select(Record).where(*eligible))}
    records = {}
    for record_key, rev, payload, wh, ym, category, visible_rows in projected:
        if record_key.startswith('details:'):
            payload = {'warehouse': wh, 'ym': ym, 'category': category, 'rows': visible_rows or []}
        records[record_key] = _ReportRecord(record_key, rev, payload)
    return records


def workbench_inputs(s, *, page_month=None, reconciliation=False):
    archive = [p for p in sorted(project_service.all_projects(s), key=lambda p: (p.ord, p.id)) if p.warehouse_name]
    projects = [{'warehouse': p.warehouse_name, 'name': p.disp or p.warehouse_name, 'phid': p.phid} for p in archive]
    eligible = (Record.key.not_like('discovery:%'), Record.key.not_like('discovery-observation:%'))
    if page_month or reconciliation:
        records = _report_records(s, eligible, page_month)
        sources = ProcMechManual.source_batches
        if page_month:
            sources = case((ProcMechManual.ym == page_month, sources), else_=None)
        manual = s.execute(select(ProcMechManual.warehouse_name, ProcMechManual.ym, ProcMechManual.updated_at,
                                  *(getattr(ProcMechManual, col) for col in repo.MECH_KEYS),
                                  sources.label('source_batches')))
    else:
        records = {r.key: r for r in s.scalars(select(Record).where(*eligible))}
        manual = s.scalars(select(ProcMechManual))
    manual_rows = {}
    for row in manual:
        manual_rows.setdefault(row.warehouse_name, []).append(row)
    return projects, records, manual_rows, {p.id: p.warehouse_name for p in archive}


def state(s, ym=''):
    projects, records, manual_rows, warehouses = workbench_inputs(s)
    manual = [r for rows in manual_rows.values() for r in rows]
    company_rental = load_company_rental_projection(s, warehouses=warehouses)
    cached_rows = {(r.warehouse_name, r.ym): r for r in manual}
    config = settings(s, records=records)
    details, histories, matters, snapshots = [], [], [], []
    for record in records.values():
        if record.key.startswith('details:'):
            details.append(detail_view(s, record.payload, record.revision, keywords=config['plate_keywords']))
        elif record.key.startswith('history:'):
            histories.append({**deepcopy(record.payload), 'revision': record.revision})
        elif record.key.startswith('matter:') and not (record.payload.get('migrated_to') or record.payload.get('withdrawn')):
            matters.append({**deepcopy(record.payload), 'revision': record.revision})
        elif record.key.startswith('i8:'):
            snapshots.append({**deepcopy(record.payload), 'revision': record.revision})
    scopes = dict.fromkeys(cached_rows)
    if normalize_ym(ym):
        scopes.update(dict.fromkeys((p['warehouse'], ym) for p in projects))
    scopes.update(dict.fromkeys((wh, month) for wh, values in company_rental.amounts.items() for month in values))
    amounts = [effective(s, wh, month, cached_rows=cached_rows, company_rental=company_rental)
               for wh, month in scopes]
    months = sorted({r['ym'] for r in [*details, *amounts]} | company_rental.opened_months)
    if normalize_ym(ym) and ym not in months:
        months.append(ym)
        months.sort()
    from app.mod07_setl import service as meetings
    openings = meetings.opening_months(s, [p['warehouse'] for p in projects], months)
    checks, bills = reconciliations(s, [p['warehouse'] for p in projects], records=records, manual_rows=manual_rows)
    return {'ok': True, 'settings': config, 'projects': projects, 'months': months,
            'ym': ym, 'details': details, 'effective': amounts, 'histories': histories,
            'company_rental_alerts': company_rental.month_alerts(ym),
            'reconciliations': checks, 'billDifferences': bills,
            'matters': matters, 'i8': snapshots,
            'history_bases': [history_basis(s, p['warehouse'], records=records, manual_rows=manual_rows) for p in projects],
            'summary': [{'warehouse': p['warehouse'], 'ym': month,
                         'start_year': int(openings[p['warehouse']][month][:4]) if openings[p['warehouse']][month] else None,
                         'start_month': int(openings[p['warehouse']][month][5:]) if openings[p['warehouse']][month] else None,
                         'cumulative': cumulative(s, p['warehouse'], month, records=records,
                                                  manual_rows=manual_rows, company_rental=company_rental)}
                        for p in projects for month in months]}


def page_state(s, ym):
    """Current-month UI state; full source/history contracts remain in state/snapshot.

    Read all saved month/adoption facts for cumulative reconciliation and optimistic
    initialization signatures, but construct only the projections the page consumes.
    """
    ym = normalize_ym(ym)
    if not ym:
        raise MustReportError('请选择有效报表月份')
    projects, records, manual_rows, warehouses = workbench_inputs(s, page_month=ym)
    company_rental = load_company_rental_projection(s, warehouses=warehouses)
    manual = [r for rows in manual_rows.values() for r in rows]
    config = settings(s, records=records)
    details, histories, matters, snapshots = [], [], [], []
    months = {row.ym for row in manual}
    months.update(month for values in company_rental.amounts.values() for month in values)
    months.update(company_rental.opened_months)
    months.add(ym)
    for record in records.values():
        payload = record.payload
        if record.key.startswith('details:'):
            months.add(payload['ym'])
            if payload['ym'] == ym:
                details.append(detail_view(s, payload, record.revision, keywords=config['plate_keywords'], page_only=True))
        elif record.key.startswith('history:'):
            monthly = payload.get('original_months', {}).get(ym, {})
            histories.append({'warehouse': payload['warehouse'], 'revision': record.revision,
                              'original_months': {ym: {'weekly': monthly.get('weekly')}}})
        elif record.key.startswith('matter:') and not (record.payload.get('migrated_to') or record.payload.get('withdrawn')):
            matters.append({**deepcopy(payload), 'revision': record.revision})
        elif record.key.startswith('i8:'):
            snapshots.append({**deepcopy(view.source_payload(payload)), 'revision': record.revision})
    amounts = [repo.mech_effective(row, row.warehouse_name, ym, compact=True, company_rental=company_rental)
               for row in manual if row.ym == ym]
    present = {row['warehouse'] for row in amounts}
    amounts.extend(repo.mech_effective(None, p['warehouse'], ym, compact=True, company_rental=company_rental)
                   for p in projects if p['warehouse'] not in present)
    from app.mod07_setl import service as meetings
    openings = meetings.opening_months(s, [p['warehouse'] for p in projects], [ym])
    checks, bills = reconciliations(s, [p['warehouse'] for p in projects], records=records,
                                   manual_rows=manual_rows, page_only=True)
    result = {'ok': True, 'settings': config, 'projects': projects, 'months': sorted(months),
              'ym': ym, 'details': details, 'effective': amounts, 'histories': histories,
              'company_rental_alerts': company_rental.month_alerts(ym),
              'reconciliations': checks, 'billDifferences': bills,
              'matters': matters, 'i8': snapshots,
              'history_bases': [history_basis(s, p['warehouse'], records=records, manual_rows=manual_rows) for p in projects],
              'summary': [{'warehouse': p['warehouse'], 'ym': ym,
                           'start_year': int(openings[p['warehouse']][ym][:4]) if openings[p['warehouse']][ym] else None,
                           'start_month': int(openings[p['warehouse']][ym][5:]) if openings[p['warehouse']][ym] else None,
                           'cumulative': cumulative(s, p['warehouse'], ym, records=records,
                                                    manual_rows=manual_rows, company_rental=company_rental)}
                          for p in projects]}
    result['company_rows'] = view.company_rows(result)
    return result


class NoticeLinks(NamedTuple):
    matches: list[MechanicalNoticeMatch]
    permanent: list[Record]


def inspect_notice_links(s, owners: dict[int, int]) -> NoticeLinks:
    projects = project_service.warehouse_index(s)
    warehouses = {wh: p.id for wh, p in projects.items() if p.id in owners.values()}
    for wh in sorted(warehouses):
        repo.lock_mech_month(s, 'reconciliation', wh)
    matches = [match for project_id, groups in _notice_matches(s, set(owners.values())).items()
               for match in groups if any(owners.get(i) == project_id for i in match.notice_ids)]
    target = Record.payload['notice_target']
    records = s.scalars(select(Record).where(
        Record.key.like('reconciling-item:%'), target['kind'].as_string() == 'notice',
        target['id'].as_integer().in_(owners.keys()),
    ).order_by(Record.key).with_for_update())
    permanent = []
    for row in records:
        data = row.payload
        if (data.get('relation') == 'notice' and data.get('kind') == 'permanent'
                and not data.get('withdrawn') and not data.get('migrated_to')
                and warehouses.get(data['warehouse']) == owners[data['notice_target']['id']]):
            permanent.append(row)
    return NoticeLinks(matches, permanent)


def cleanup_notice_links(s, links: NoticeLinks):
    for match in links.matches:
        s.delete(match)
    for row in links.permanent:
        row.payload = {**row.payload, 'withdrawn': True}
        row.revision += 1
        row.updated_at = datetime.now()
    s.flush()


def _notice_matches(s, project_ids):
    by_project = defaultdict(list)
    for match in s.scalars(select(MechanicalNoticeMatch).where(MechanicalNoticeMatch.project_id.in_(project_ids))
                           .order_by(MechanicalNoticeMatch.id)):
        by_project[match.project_id].append(match)
    return {project_id: sorted(matches, key=lambda m: (0, -m.id) if isinstance(m.selection, list) else (1, m.id))
            for project_id, matches in by_project.items()}


def _report_details(records):
    details = {}
    fields = ('id', 'device', 'spec', 'unit', 'qty', 'used', 'plan', 'rate', 'amount', 'date',
              'tax', 'vendor', 'team', 'plate', 'memo')
    for record in records:
        payload = record.payload
        if record.key.startswith('details:') and payload.get('rows'):
            rows = [{field: row[field] for field in fields if field in row} for row in payload['rows']]
            details.setdefault(payload['warehouse'], {}).setdefault(payload['ym'], {})[payload['category']] = rows
    return details


def current_notice_comparison(s, wh, project_id):
    matches = _notice_matches(s, [project_id]).get(project_id, ())
    rows = list(s.scalars(select(ProcMechManual).where(
        ProcMechManual.warehouse_name == wh, ProcMechManual.ym >= recon.NOTICE_START_MONTH)))
    documents = notices.mechanical_settlement_rows(s, project_ids=[project_id],
                                                   from_date=f'{recon.NOTICE_START_MONTH}-01')
    details = _report_details(s.scalars(select(Record).where(
        Record.key.startswith(key('details', wh)[:-1] + ',', autoescape=True))))
    entries = [item for item in reconciliation_items(s)[wh] if item['relation'] == 'notice']
    return recon.notice_comparison(wh, rows, documents, details.get(wh, {}), entries, recon.as_of_month(), matches)


def create_notice_match(s, payload):
    wh = warehouse(s, payload.get('warehouse'))
    project = project_service.warehouse_index(s)[wh]
    repo.lock_mech_month(s, 'reconciliation', wh)
    _, comparison = current_notice_comparison(s, wh, project.id)
    match = manual_selection(comparison, payload.get('report_keys'), payload.get('notice_ids'), payload.get('note', ''))
    match.project_id = project.id
    s.add(match)
    s.flush()
    return {'ok': True, 'group_id': str(match.id)}


def undo_notice_match(s, warehouse_name, group_id):
    wh = warehouse(s, warehouse_name)
    project = project_service.warehouse_index(s)[wh]
    repo.lock_mech_month(s, 'reconciliation', wh)
    match = s.get(MechanicalNoticeMatch, group_id)
    if match is None or match.project_id != project.id:
        raise MustReportError('这组人工对平已不存在，请刷新后核对')
    s.delete(match)
    s.flush()
    return {'ok': True, 'group_id': str(group_id)}


def project_monthly(wh, history, rows, report, snapshot, details, cycle_map, diff):
    effective_rows = [{'ym': row.ym, 'values': {col: getattr(row, col) for col in recon.COLUMNS.values()},
                       'sources': (row.source_batches or {}).get('__detail_sources', {})} for row in rows]
    return recon.monthly_breakdown(wh, history, effective_rows, report, snapshot, details, cycle_map, diff)


def current_month_balances(s, wh, project_id):
    offsets = load_offsets(s, [project_id])[project_id]
    rows = list(s.scalars(select(ProcMechManual).where(ProcMechManual.warehouse_name == wh)))
    report = report_total(s, wh, manual_rows={wh: rows})
    history, _ = read(s, key('history', wh))
    snapshot, _ = read(s, key('i8', wh))
    breakdown = project_monthly(wh, history, rows, report, snapshot, {}, items.cycle_map(s), {})
    apply_month_offsets(breakdown['months'], reconciliation_items(s)[wh], offsets)
    return {row['ym']: row for row in breakdown['months']}


def check_quick_permanent(s, payload):
    if payload.get('id') or payload.get('kind') != 'permanent':
        raise MustReportError('快捷登记仅用于新增不再补平')
    wh = warehouse(s, payload.get('warehouse'))
    project_id = project_service.warehouse_index(s)[wh].id
    relation = payload.get('relation')
    origin = recon.month(payload.get('origin_month'), optional=True)
    repo.lock_mech_month(s, 'reconciliation', wh)
    if origin and relation in OFFSET_RELATIONS:
        current = current_month_balances(s, wh, project_id).get(origin, {}).get(f'{relation}_remaining')
    elif not origin and relation in OFFSET_RELATIONS:
        checks, _ = reconciliations(s, [wh])
        current = next(row['unexplained'] for row in checks if row['relation'] == relation)
    elif not origin and relation == 'notice':
        check, _ = current_notice_comparison(s, wh, project_id)
        current = check['unexplained']
    else:
        raise MustReportError('快捷登记的项目、月份或核对关系不正确')
    amount = money(payload.get('original_amount'), nullable=False, nonnegative=False)
    if current is None or Decimal(current) == 0 or Decimal(current) != Decimal(amount):
        raise MustReportError('剩余差额已变化，请刷新后核对')


def check_notice_permanent(s, payload):
    item_id = payload.get('id') or ''
    if not isinstance(item_id, str):
        raise MustReportError('挂项标识无效')
    old = None
    if item_id:
        record_type, record_key = items.item_record(item_id)
        original, _ = read(s, record_key)
        old = items.legacy_item(record_type, original)
    if 'notice_target' in payload:
        if item_id or payload.get('relation') != 'notice' or payload.get('kind') != 'permanent':
            raise MustReportError('只能为通知书核对的新不再补平记录指定明细')
        wh = warehouse(s, payload.get('warehouse'))
        repo.lock_mech_month(s, 'reconciliation', wh)
        project_id = project_service.warehouse_index(s)[wh].id
        _, comparison = current_notice_comparison(s, wh, project_id)
        selected = permanent_target(comparison, payload['notice_target'], recon.NOTICE_START_MONTH)
        amount = Decimal(money(payload.get('original_amount'), nullable=False, nonnegative=False))
        if selected is None or selected[2] == 0 or amount != selected[2]:
            raise MustReportError('该明细剩余金额已变化，请刷新后核对')
        target, origin, _ = selected
        return {**payload, 'notice_target': target, 'origin_month': origin}
    if not old or not old.get('notice_target'):
        return None
    if (payload.get('kind', 'permanent') != 'permanent'
            or payload.get('origin_month', old['origin_month']) != old['origin_month']):
        raise MustReportError('逐行不再补平的核对关系和发生月份由原明细确定')
    amount = Decimal(money(payload.get('original_amount', old['original_amount']), nullable=False, nonnegative=False))
    if amount != Decimal(old['original_amount']):
        wh = old['warehouse']
        repo.lock_mech_month(s, 'reconciliation', wh)
        project_id = project_service.warehouse_index(s)[wh].id
        _, comparison = current_notice_comparison(s, wh, project_id)
        selected = permanent_target(comparison, old['notice_target'], recon.NOTICE_START_MONTH)
        capacity = Decimal(comparison['applied_permanent'][item_id]) + (selected[2] if selected else 0)
        if amount * capacity <= 0 or abs(amount) > abs(capacity):
            raise MustReportError('差异金额的方向须与原明细一致，且不得超过可处理余额')
    return payload


def create_month_offset(s, payload):
    wh = warehouse(s, payload.get('warehouse'))
    relation = payload.get('relation')
    if relation not in OFFSET_RELATIONS:
        raise MustReportError('只有报表核对和 i8 内部核对可以跨月抵消')
    negative = recon.month(payload.get('negative_ym'))
    positive = recon.month(payload.get('positive_ym'))
    if negative == positive:
        raise MustReportError('请选择两个不同月份')
    note = payload.get('note')
    if note is not None and not isinstance(note, str):
        raise MustReportError('抵消备注须为文本')
    project_id = project_service.warehouse_index(s)[wh].id
    repo.lock_mech_month(s, 'reconciliation', wh)
    balances = current_month_balances(s, wh, project_id)
    field = f'{relation}_remaining'
    left, right = (balances.get(ym, {}).get(field) for ym in (negative, positive))
    limit = offset_limit(Decimal(left) if left is not None else None, Decimal(right) if right is not None else None)
    amount = limit if payload.get('amount') is None else Decimal(money(payload['amount'], nullable=False))
    if not 0 < amount <= limit or amount >= Decimal('1000000000000'):
        raise MustReportError('抵消金额须大于零且不超过两个月可抵消的余额，请刷新后核对')
    offset = MechanicalMonthOffset(project_id=project_id, relation=relation, negative_ym=negative,
                                   positive_ym=positive, amount=amount, note=(note or '').strip() or None)
    s.add(offset)
    s.flush()
    return {'ok': True, 'offset_id': str(offset.id), 'relation': relation, 'negative_ym': negative,
            'positive_ym': positive, 'amount': recon.currency(amount)}


def undo_month_offset(s, offset_id, warehouse_name=None):
    offset = s.get(MechanicalMonthOffset, offset_id)
    if offset is None:
        raise MustReportError('这笔跨月抵消已不存在，请刷新后核对')
    projects = project_service.warehouse_index(s)
    wh = next((name for name, project in projects.items() if project.id == offset.project_id), None)
    if not wh or (warehouse_name is not None and wh != warehouse_name):
        raise MustReportError('这笔跨月抵消不属于当前项目')
    repo.lock_mech_month(s, 'reconciliation', wh)
    offset = s.get(MechanicalMonthOffset, offset_id, populate_existing=True)
    if offset is None:
        raise MustReportError('这笔跨月抵消已不存在，请刷新后核对')
    s.delete(offset)
    s.flush()
    return {'ok': True, 'offset_id': str(offset_id)}


def reconciliation_state(s, as_of=''):
    as_of = recon.as_of_month(as_of)
    projects, records, manual_rows, by_project = workbench_inputs(s, reconciliation=True)
    config = settings(s, records=records)
    project_index = {p['warehouse']: p for p in projects}
    warehouses = [wh for wh in config['shown_projects'] if wh in project_index]
    config['shown_projects'] = warehouses
    projects = [project_index[wh] for wh in warehouses]
    shown = set(warehouses)
    by_project = {project_id: wh for project_id, wh in by_project.items() if wh in shown}
    grouped = items.grouped_items(records, as_of)
    cycle_map = items.cycle_map(s, records=records)
    relations, bills = reconciliations(s, warehouses, records=records, manual_rows=manual_rows,
                                       grouped=grouped, cycle_map=cycle_map, page_only=True)
    notices_by_warehouse = defaultdict(list)
    project_ids = {wh: project_id for project_id, wh in by_project.items()}
    manual_matches = _notice_matches(s, list(by_project)) if by_project else {}
    offsets = load_offsets(s, list(by_project)) if by_project else {}
    if by_project:
        for notice in notices.mechanical_settlement_rows(
            s, project_ids=list(by_project), from_date=f'{recon.NOTICE_START_MONTH}-01'
        ):
            notices_by_warehouse[by_project[notice.ownership_id]].append(notice)
    details = _report_details(records.values())
    monthly, diffs, notice_applied = {}, {}, {}
    for p in projects:
        wh = p['warehouse']
        checks = [r for r in relations if r['warehouse'] == wh]
        history, _ = read(s, key('history', wh), records=records)
        snapshot, _ = read(s, key('i8', wh), records=records)
        diff, rev = read(s, key('i8-diff', wh), records=records)
        if rev:
            diffs[wh] = diff
        breakdown = monthly[wh] = project_monthly(wh, history, manual_rows.get(wh, []), checks[0]['left'], snapshot,
                                                  details.get(wh, {}), cycle_map, diff)
        breakdown['month_offsets'] = apply_month_offsets(breakdown['months'], grouped.get(wh, []),
                                                        offsets.get(project_ids[wh], ()))
        breakdown['outside_months'] = {
            row['relation']: recon.difference(row['unexplained'], sum(
                (Decimal(month.get(f"{row['relation']}_remaining") or '0.00') for month in breakdown['months']),
                Decimal(0)))
            for row in checks
        }
        notice_items = [item for item in grouped.get(wh, []) if item['relation'] == 'notice']
        relation, monthly[wh]['notice'] = recon.notice_comparison(
            wh, manual_rows.get(wh, []), notices_by_warehouse[wh], details.get(wh, {}), notice_items, as_of,
            manual_matches.get(project_ids[wh], ()))
        notice_applied.update(monthly[wh]['notice'].pop('applied_permanent'))
        relations.append(relation)
        has_data = bool(history or snapshot or wh in details or any(
            getattr(r, col) is not None for r in manual_rows.get(wh, []) for col in repo.MECH_KEYS))
        unignored = any(b['warehouse'] == wh and not b['ignored'] for b in bills)
        tier, label = recon.urgency(checks, [i for i in grouped.get(wh, []) if i['relation'] != 'notice'],
                                   unignored, has_data)
        p.update(tier=tier, tier_label=label, has_data=has_data)
    return {'ok': True, 'as_of_month': as_of, 'settings': config, 'projects': projects,
            'shown': config['shown_projects'], 'warehouses': warehouses, 'relations': relations,
            'reconciling_items': [
                {**item, 'applied_amount': notice_applied[item['id']]} if item['id'] in notice_applied else item
                for wh in warehouses for item in grouped.get(wh, [])
            ],
            'billDifferences': bills, 'monthly': monthly,
            'history_bases': [history_basis(s, wh, records=records, manual_rows=manual_rows) for wh in warehouses],
            'i8_diffs': diffs, 'cycle_map': cycle_map}


def snapshot(s, ym, warehouses):
    result = page_state(s, ym)
    selected = set(warehouses)
    return {'ym': ym, **{field: [row for row in result[field] if row['warehouse'] in selected]
                         for field in ('projects', 'summary', 'details', 'effective')}}


def action(s, name, payload, operator=''):
    if name == 'settings':
        old = settings(s)
        shown = payload.get('shown_projects', old['shown_projects'])
        for wh in shown:
            warehouse(s, wh)
        keywords = payload.get('plate_keywords', old['plate_keywords'])
        if isinstance(keywords, str):
            keywords = keywords.splitlines()
        keywords = list(dict.fromkeys(str(v).strip() for v in keywords if str(v).strip()))
        value = {'shown_projects': list(dict.fromkeys(shown)), 'plate_keywords': keywords}
        revision = write(s, 'settings', value, payload.get('revision', -1))
        return {'ok': True, **value, 'revision': revision}
    if name == 'reconciling-item-clear':
        raise MustReportError('已停止新增销账')
    if name in ('reconciling-item-save', 'reconciling-item-unclear', 'reconciling-item-delete'):
        if name == 'reconciling-item-save':
            bound_payload = check_notice_permanent(s, payload)
            if bound_payload is not None:
                payload = bound_payload
            elif payload.get('quick') is True:
                check_quick_permanent(s, payload)
        return {'ok': True, **items.item_action(s, name, payload, operator)}
    handlers = {'i8-period-map': items.period_map_save, 'details-save': save_details, 'source-manual': source_manual,
                'empty-month-remove': empty_month_remove,
                'internal-save': internal_save, 'history-initialize': initialize_history, 'i8-preview': i8_preview,
                'i8-confirm': i8_confirm, 'ignore': ignore, 'document-ignore': document_ignore,
                'matter-save': matter_save}
    if name not in handlers:
        raise MustReportError('不支持的机械费操作')
    args = {'operator': operator} if name in ('details-save', 'source-manual', 'empty-month-remove', 'history-initialize') else {}
    return {'ok': True, **handlers[name](s, payload, **args)}
