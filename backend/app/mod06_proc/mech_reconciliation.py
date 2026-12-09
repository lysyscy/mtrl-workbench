"""机械费核对的归月、累计分解、采用差异和挂项读模型。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from openpyxl.utils import get_column_letter

from app.core.errors import MustReportError
from app.core.money import ZERO, to_money
from app.mod06_proc.notice_matching import match_notices
from app.mod06_proc.workbench_view import source_row

CUTOFF = '2025-11'
NOTICE_START_MONTH = '2025-12'
SUPPLIER_HINT_THRESHOLD = Decimal('10.00')
RELATIONS = ('report', 'internal', 'notice')
KINDS = ('usage', 'project', 'team')
COLUMNS = {'zero': 'mech_2', 'monthly': 'mech_3', 'internal': 'mech_1'}
VERIFIED_CYCLES = {
    '3700000000000360': '2025-12',
    **{f'370000000000{417 + month:04}': f'2026-{month:02}' for month in range(1, 12)},
}
UNMAPPED = 'unmapped'
MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])')
BEIJING = timezone(timedelta(hours=8))


def month(value, *, optional=False):
    if optional and value in (None, ''):
        return ''
    if not isinstance(value, str) or not MONTH.fullmatch(value) or value.startswith('0000'):
        raise MustReportError('月份须为有效的 YYYY-MM')
    return value


def as_of_month(value=''):
    return month(value) if value else datetime.now(BEIJING).strftime('%Y-%m')


def currency(value):
    return None if value is None else format(to_money(value), '.2f')


def total(values):
    values = list(values)
    if any(value is None for value in values):
        return None
    return currency(sum(map(Decimal, values), ZERO))


def difference(left, right):
    return None if left is None or right is None else currency(Decimal(left) - Decimal(right))


def source_totals(sources):
    totals = {}
    for kind in KINDS:
        field = 'approval' if kind == 'team' else 'amount'
        applicable = [row.get(field) for row in sources.get(kind, [])
                      if not (row.get(field) is None and row.get('status') == 0 and row.get('workflow') == 0)]
        totals[kind] = total(applicable)
    return totals


def bill_month(wh, kind, row, overrides):
    cycle = str(row.get('periodKey') or '')
    manual = (overrides.get('bills', {}).get(f"{wh}:{kind}:{row['id']}") or
              overrides.get('cycle_keys', {}).get(cycle))
    if manual:
        return manual
    verified = VERIFIED_CYCLES.get(cycle)
    name = str(row.get('periodName') or '').strip()
    match = re.fullmatch(r'([0-9]{4})(?:-([0-9]{2})|年([0-9]{1,2})月|([0-9]{2}))', name)
    if match:
        ym = f'{match[1]}-{int(match[2] or match[3] or match[4]):02d}'
        if not MONTH.fullmatch(ym) or ym.startswith('0000') or (verified and ym != verified):
            return UNMAPPED
        return ym
    if verified and re.fullmatch(r'(?:0?[1-9]|1[0-2])月?', name):
        if int(name.rstrip('月')) != int(verified[-2:]):
            return UNMAPPED
    return verified or UNMAPPED


def bill_view(wh, kind, row, overrides):
    ym = bill_month(wh, kind, row, overrides)
    title = str(row.get('title') or '')
    other_months = [m for m in re.findall(r'(?<!\d)(0?[1-9]|1[0-2])\s*月', title)
                    if ym != UNMAPPED and int(m) != int(ym[-2:])]
    return {**source_row(row), 'title': title, 'month': ym,
            **{k: row[k] for k in ('billDate', 'approvedAt') if k in row},
            'cross_month_hint': ('标题提及' + '、'.join(dict.fromkeys(other_months)) + f'月，单据归属 {ym}'
                                 if other_months else '')}


def adoption_diff(wh, old, new, overrides):
    changes = {'added': [], 'changed': [], 'removed': []}
    affected = set()
    for kind in KINDS:
        before, after = ({r['id']: r for r in snap.get('sources', {}).get(kind, [])} for snap in (old, new))
        for doc_id in sorted(before.keys() | after.keys()):
            first, last = before.get(doc_id), after.get(doc_id)
            if first == last:
                continue
            row = after[doc_id] if doc_id in after else before[doc_id]
            ym = bill_month(wh, kind, row, overrides)
            entry = {'kind': kind, 'id': doc_id, 'bill': row.get('bill', ''), 'title': row.get('title', ''),
                     'month': ym}
            affected.add(ym)
            if first is None or last is None:
                bucket = 'added' if first is None else 'removed'
                changes[bucket].append({**entry, 'amount': row.get('amount'), 'approval': row.get('approval')})
            else:
                previous = bill_month(wh, kind, first, overrides)
                affected.add(previous)
                changes['changed'].append({**entry, 'before_month': previous, 'before_amount': first.get('amount'),
                                          'after_amount': last.get('amount'), 'before_approval': first.get('approval'),
                                          'after_approval': last.get('approval')})
    return {**changes, 'previous_fetched_at': old.get('fetched_at'), 'affected_months': sorted(affected)}


def annual_values(history, effective, category, *, through=None):
    """沿用原年度表的档案列、快照参考值、有效值及显式清空优先级。"""
    source = next((r for r in history.get('annual_rows', []) if r.get('category') == category), {})
    cells = source.get('cells', {})
    values = {}
    if cells:
        year = str(source.get('source', {}).get('year') or str(history.get('base_month') or '')[:4])
        if not re.fullmatch(r'[0-9]{4}', year):
            raise MustReportError('年度历史缺少年份依据，请补齐来源年份')
        for m in range(1, 13):
            values[f'{int(year)-1}-{m:02d}'] = cells.get(get_column_letter(3 + m))
            values[f'{year}-{m:02d}'] = cells.get(get_column_letter(15 + m))
        # 外部约束: 原公司报表 AH:BC 的档案月份不连续，2024-03 无对应列。
        archive = [f'2023-{m:02d}' for m in range(2, 13)] + [f'2024-{m:02d}' for m in (1, 2, *range(4, 13))]
        for col, ym in enumerate(archive, 34):
            value = cells.get(get_column_letter(col))
            if value is not None:
                values[ym] = value
    column = COLUMNS[category]
    reference_at = history.get('reference_at', {})
    reference_date = through or max([history.get('base_month') or '', *reference_at, *(r['ym'] for r in effective)])
    references = reference_at.get(reference_date, history.get('reference_months', {}))
    for reference in (references, history.get('original_months', {})):
        for ym, fields in reference.items():
            if values.get(ym) is None and fields.get(column) is not None:
                values[ym] = fields[column]
    for row in effective:
        value = row['values'].get(column)
        basis = row.get('sources', {}).get(column, {}).get('basis', {})
        if value is not None or ('amount' in basis and basis['amount'] is None):
            values[row['ym']] = value
    return {ym: to_money(value) for ym, value in values.items()
            if value not in (None, '') and (through is None or ym <= through)}


def empty_bills():
    return {kind: [] for kind in KINDS}


def monthly_breakdown(wh, history, effective, full_report, snapshot, details, overrides, last_diff):
    values = {cat: annual_values(history, effective, cat) for cat in COLUMNS}
    by_month = defaultdict(empty_bills)
    for kind in KINDS:
        for row in snapshot.get('sources', {}).get(kind, []):
            bill = bill_view(wh, kind, row, overrides)
            by_month[bill['month']][kind].append(bill)
    unmapped = by_month.pop(UNMAPPED, empty_bills())
    report_months = set().union(*(v.keys() for v in values.values()))
    documented_kinds = snapshot.get('sources', {})
    adopted = snapshot.get('totals', {})
    missing_kinds = [k for k in KINDS if k not in documented_kinds and adopted.get(k) is None]
    reconstructed = ZERO
    old_total = ZERO
    historical, months = [], []
    historical_bills = empty_bills()
    affected = set(last_diff.get('affected_months', [])) - {UNMAPPED}
    for ym in sorted(report_months | by_month.keys() | details.keys() | affected, reverse=True):
        parts = {cat: currency(by_ym.get(ym)) for cat, by_ym in values.items()}
        amount = sum((Decimal(v) for v in parts.values() if v is not None), ZERO)
        reconstructed += amount
        bills = by_month[ym]
        if ym <= CUTOFF:
            historical.append({'ym': ym, **parts, 'total': currency(amount)})
            old_total += amount
            for kind in KINDS:
                historical_bills[kind].extend(bills[kind])
            continue
        totals = {**source_totals(bills), **dict.fromkeys(missing_kinds)}
        settlement = total([totals['project'], totals['team']])
        report_details = {cat: details.get(ym, {}).get(cat, []) for cat in ('zero', 'monthly')}
        report = {**parts, 'total': currency(amount) if full_report is not None or ym in report_months else None,
                  'detail_counts': {cat: len(rows) for cat, rows in report_details.items()}}
        report_diff = difference(totals['usage'], report['total'])
        internal_diff = difference(settlement, totals['usage'])
        months.append({'ym': ym, 'report': report, 'i8': {**totals, 'settlement_plus_approval': settlement},
                       'report_diff': report_diff, 'internal_diff': internal_diff,
                       'has_diff': report_diff not in (None, '0.00'),
                       'has_internal_diff': internal_diff not in (None, '0.00'),
                       'has_recent_change': ym in affected,
                       'bills': bills, 'report_details': report_details})
    opening = difference(full_report, reconstructed)
    pre_report = total([opening, old_total])
    pre_usage = source_totals(historical_bills)['usage']
    hist = {'cutoff_month': CUTOFF, 'opening_remainder': opening, 'report_total': pre_report,
            'i6': currency(history.get('i6')), 'months': historical,
            'diff': difference(total([currency(history.get('i6')), pre_usage]), pre_report)}
    if any(historical_bills.values()):
        hist.update(bills=historical_bills, i8_usage=pre_usage)
    unknown = {**source_totals(unmapped), **dict.fromkeys(missing_kinds)}
    # 外部约束: 旧快照可能只保留采用累计。未附单据的余额也须在未归月区有据可查。
    undetailed = {}
    for kind, documented in source_totals(documented_kinds).items():
        residual = difference(adopted.get(kind), documented)
        if residual not in (None, '0.00'):
            undetailed[kind] = residual
            unknown[kind] = total([unknown[kind], residual])
    return {'i6_history': hist, 'months': months, 'unmapped_bills': {
        **unmapped, 'usage_total': unknown['usage'], 'undetailed_totals': undetailed,
        'settlement_plus_approval_total': total([unknown['project'], unknown['team']])}}


def item_state(item, as_of):
    kind = item['kind']
    origin = item.get('origin_month', '')
    age = 0
    if origin:
        age = max(0, (int(as_of[:4]) - int(origin[:4])) * 12 + int(as_of[-2:]) - int(origin[-2:]))
    remaining = item['original_amount']
    if kind == 'timing':
        cleared = sum((Decimal(c['amount']) for c in item['clearings'] if not c.get('undone_at')), ZERO)
        remaining = difference(remaining, cleared)
        status = 'cleared' if Decimal(remaining) == 0 else 'open'
    elif kind == 'clue':
        status = 'completed' if item['completed'] else 'open'
    else:
        status = 'permanent'
    return {**item, 'remaining_amount': remaining, 'status': status, 'aging_months': age,
            'overdue': kind == 'timing' and status == 'open' and bool(item['expected_month'])
            and as_of > item['expected_month']}


def account(raw, items):
    open_items = [item for item in items if item['kind'] == 'timing' and item['status'] == 'open']
    timing = sum((Decimal(item['remaining_amount']) for item in open_items), ZERO)
    permanent = sum((Decimal(item['original_amount']) for item in items if item['kind'] == 'permanent'), ZERO)
    review = False
    if raw is not None and open_items:
        amount = Decimal(raw)
        review = amount == 0 or abs(amount) < abs(timing) or amount * timing < 0
    return {'open_timing_total': currency(timing), 'permanent_total': currency(permanent),
            'unexplained': difference(raw, timing + permanent), 'needs_clearing_review': review}


def notice_detail_amounts(rows):
    amounts = defaultdict(lambda: ZERO)
    for row in rows:
        if row.get('amount') is not None:
            amounts[str(row.get('vendor') or '').strip()] += Decimal(row['amount'])
    return amounts


def supplier_discrepancies(ym, report_amounts, notice_amounts):
    reports = defaultdict(lambda: ZERO)
    supplier_names = {}
    for supplier, amount in report_amounts.items():
        name = supplier.casefold()
        reports[name] += amount
        supplier_names.setdefault(name, supplier)
    matched = defaultdict(lambda: ZERO)
    ambiguous = set()
    for payee, amount in notice_amounts.items():
        if payee in reports:
            matched[payee] += amount
        elif payee:
            candidates = [name for name in reports if payee in name or name in payee]
            if len(candidates) == 1:
                matched[candidates[0]] += amount
            else:
                ambiguous.update(candidates)
    hints = []
    for name in sorted(matched.keys() - ambiguous):
        report = to_money(reports[name])
        diff = matched[name] - report
        if abs(diff) > SUPPLIER_HINT_THRESHOLD:
            hints.append({'ym': ym, 'supplier': supplier_names[name], 'report_amount': currency(report),
                          'notice_amount': currency(matched[name]), 'diff': currency(diff)})
    return hints


def notice_comparison(warehouse, rows, notices, details, items, as_of, manual_matches=()):
    year, current = map(int, as_of.split('-'))
    cutoff_year, cutoff_month = divmod(year * 12 + current - 3, 12)
    due_cutoff = f'{cutoff_year:04d}-{cutoff_month + 1:02d}'
    included, excluded = [], []
    notice_amounts = defaultdict(lambda: defaultdict(lambda: ZERO))
    right = ZERO
    for notice in notices:
        settled = to_money(notice.stat_settle)
        entry = {'id': notice.id, 'doc_no': notice.bill_no, 'doc_date': notice.doc_date,
                 'title': str((notice.fields or {}).get('BillName') or ''), 'payee': notice.payee,
                 'stat_settle': currency(settled)}
        if notice.excluded:
            excluded.append({**entry, 'amount_approved': currency(notice.amount_approved),
                             'exclude_reason': notice.exclude_reason})
        else:
            included.append({**entry, 'approve_status': notice.approve_status})
            right += settled
            notice_amounts[notice.doc_date[:7]][notice.payee.strip().casefold()] += settled

    report_months, hints = [], []
    due = grace = ZERO
    for row in sorted(rows, key=lambda row: row.ym, reverse=True):
        ym = row.ym
        zero, monthly = row.mech_2, row.mech_3
        if ym < NOTICE_START_MONTH or (zero is None and monthly is None):
            continue
        in_grace = ym > due_cutoff
        amount = (zero or ZERO) + (monthly or ZERO)
        if in_grace:
            grace += amount
        else:
            due += amount
        by_category = details.get(ym, {})
        detail_rows = []
        supplier_amounts = defaultdict(lambda: ZERO)
        complete = True
        for category, summary in (('zero', zero), ('monthly', monthly)):
            suppliers = notice_detail_amounts(by_category.get(category, []))
            detail_rows.extend({'category': category, 'supplier': name, 'amount': currency(value)}
                               for name, value in sorted(suppliers.items()))
            if to_money(sum(suppliers.values(), ZERO)) != (summary or ZERO) or suppliers.get('', ZERO):
                complete = False
            for name, value in suppliers.items():
                if name:
                    supplier_amounts[name] += value
        if complete and supplier_amounts:
            hints.extend(supplier_discrepancies(ym, supplier_amounts, notice_amounts.get(ym, {})))
        report_months.append({'ym': ym, 'total': currency(amount), 'in_grace': in_grace, 'details': detail_rows})

    left = due + grace
    raw = difference(right, left)
    bound = [item for item in items if item['kind'] == 'permanent' and item.get('notice_target')]
    partition = match_notices(report_months, included, manual_matches, bound)
    applied = partition.pop('applied_permanent')
    due_adjustment = partition.pop('due_adjustment')
    amounts = account(raw, [{**item, 'original_amount': applied[item['id']]} if item['id'] in applied else item
                            for item in items])
    permanent = Decimal(amounts['permanent_total'])
    pending = difference(raw, permanent)
    unbound_permanent = permanent - sum(map(Decimal, applied.values()), ZERO)
    overdue = max(ZERO, due - right + min(ZERO, unbound_permanent) + due_adjustment)
    unexplained = Decimal(amounts['unexplained'])
    over_invoiced = unexplained > ZERO
    clues = sum(item['kind'] == 'clue' and item['status'] == 'open' for item in items)
    if overdue > ZERO:
        tier = 1
    elif over_invoiced or (unexplained != ZERO and grace == ZERO) or hints or clues:
        tier = 2
    elif unexplained < ZERO:
        tier = 3
    else:
        tier = 4
    relation = {'warehouse': warehouse, 'relation': 'notice', 'left': currency(left), 'right': currency(right),
                'raw': raw, 'pending': pending, **amounts, 'clue_count': clues,
                'due_cutoff': due_cutoff, 'due_report_total': currency(due), 'grace_report_total': currency(grace),
                'overdue_amount': currency(overdue), 'over_invoiced': over_invoiced,
                'notice_tier': tier, 'ignored': '0.00', 'revision': 0, 'i8_revision': 0, 'fetched_at': None,
                'scope': None, 'recorded_total': None, 'recorded_months': [], 'unknown_documents': [],
                'i8_usage': None, 'missing_reasons': [], 'i8_checked_at': None, 'i8_source_status': None, 'i6': None}
    return relation, {**partition, 'applied_permanent': applied,
                      'excluded_notices': excluded, 'supplier_hints': hints}


def urgency(relations, items, unignored_bills, has_data):
    if any(r['unexplained'] not in (None, '0.00') or r['needs_clearing_review'] for r in relations):
        return 1, 'unexplained'
    if (any(i['overdue'] or (i['kind'] == 'clue' and i['status'] == 'open') for i in items)
            or unignored_bills or (has_data and any(r['raw'] is None for r in relations))):
        return 2, 'attention'
    if any(i['kind'] == 'timing' and i['status'] == 'open' for i in items):
        return 3, 'tracking'
    return 4, 'settled'
