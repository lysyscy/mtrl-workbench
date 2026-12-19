"""Partition the current report amounts and notice settlements without changing their totals."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from hashlib import sha256
from itertools import combinations
import json
import re

from app.core.errors import MustReportError
from app.core.money import ZERO
from app.mod06_proc.workbench_models import MechanicalNoticeMatch

EVIDENCE = {
    'manual': '人工确认已对平',
    'same_month_total': '同月整月相等',
    'title_month_total': '标题月份整月相等',
    'next_month_total': '次月开票整月相等',
    'multi_month_total': '多月合并相等',
    'auto_partial': '标题月份部分冲抵',
    'supplier_detail': '同供应商明细相等',
}
AMBIGUOUS_OFFSET = '部分抵消时，合计金额较大的一边只能选一项，以明确剩余金额归属'
TITLE_MONTH = re.compile(r'(?<![0-9])(?:(?P<year>[0-9]{4}|[0-9]{2})\s*年\s*)?(?P<month>[0-9]{1,2})\s*月')
TITLE_RANGE = re.compile(
    r'[0-9]{1,2}\s*(?:月份?)?\s*[-－–—~～、/／至到和及,，&]\s*'
    r'(?:(?:[0-9]{4}|[0-9]{2})\s*年\s*)?[0-9]{1,2}\s*月'
)
YEAR_MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])')
PARENTHESES = str.maketrans('（）', '()')


def title_month(title: str, report_months: set[str], through: str, doc_date: str = '') -> str | None:
    mentions = list(TITLE_MONTH.finditer(title))
    if len(mentions) != 1 or TITLE_RANGE.search(title) or not report_months:
        return None
    year, month = mentions[0].group('year', 'month')
    return _resolve_month(year, month, report_months, through, doc_date)


def _resolve_month(year, month, report_months, through, doc_date):
    if not 1 <= int(month) <= 12:
        return None
    suffix = f'-{int(month):02d}'
    if year:
        resolved = (f'20{year}' if len(year) == 2 else year) + suffix
        return resolved if resolved in report_months else None
    candidates = [m for m in report_months if m.endswith(suffix)]
    if len(candidates) > 1 and YEAR_MONTH.fullmatch(doc_date[:7]):
        doc_month = doc_date[:7]
        target_year = int(doc_month[:4]) - (suffix > doc_month[4:])
        target = f'{target_year:04d}{suffix}'
        return target if target in report_months else None
    start = min(report_months)
    first_year = int(start[:4]) + (suffix < start[4:])
    last_year = int(through[:4]) - (suffix > through[4:])
    resolved = f'{first_year:04d}{suffix}'
    return resolved if first_year == last_year and resolved in report_months else None


RANGE_SEPARATORS = frozenset('-－–—~～至到')
MONTH_GAP = re.compile(r'[\s份\-－–—~～至到、/／和及,，&]*')
DATE_SUFFIX = re.compile(r'\s*(?:[0-9]{1,2}\s*)?[日号]')
MONTH_TOKEN = re.compile(
    r'(?<![0-9])(?:(?P<year>[0-9]{4}|[0-9]{2})\s*年\s*)?(?P<month>[0-9]{1,2})\s*'
    r'(?:月份?|(?=(?:[-－–—~～、/／至到和及,，&]\s*[0-9]{1,2}\s*)+月))'
)


def title_month_set(title: str, report_months: set[str], through: str, doc_date: str = '') -> frozenset[str]:
    tokens = list(MONTH_TOKEN.finditer(title))
    if len(tokens) < 2 or not report_months:
        return frozenset()
    resolved = set()
    year = None
    previous = None
    previous_month = ''
    for token in tokens:
        if DATE_SUFFIX.match(title, token.end()):
            return frozenset()
        gap = title[previous.end():token.start()] if previous else ''
        if not MONTH_GAP.fullmatch(gap):
            return frozenset()
        if previous and not token['year'] and int(token['month']) < int(previous['month']):
            return frozenset()
        year = token['year'] or year
        month = _resolve_month(year, token['month'], report_months, through, doc_date)
        if not month:
            return frozenset()
        if previous and gap.strip() in RANGE_SEPARATORS:
            start = int(previous['month'])
            end = int(token['month'])
            if start >= end or previous_month[:4] != month[:4]:
                return frozenset()
            resolved.update(f'{month[:4]}-{m:02d}' for m in range(start, end))
        resolved.add(month)
        previous, previous_month = token, month
    return frozenset(resolved) if len(resolved) >= 2 and resolved <= report_months else frozenset()


def supplier_key(name: str) -> str:
    return ''.join(name.split()).translate(PARENTHESES)


def report_item(row, kind, key, label, amount, supplier=None):
    return {
        'item_key': key, 'month': row['ym'], 'kind': kind, 'label': label, 'supplier': supplier,
        'amount': format(amount, '.2f'), 'is_grace_period': row['in_grace'],
        'status_tag': '宽限内' if row['in_grace'] else '已超期',
        'details': row['details'] if kind == 'month_total' else [],
    }


def report_slices(row):
    month = row['ym']
    suppliers = defaultdict(lambda: ZERO)
    names = {}
    for detail in row['details']:
        name = supplier_key(detail['supplier'])
        if name:
            suppliers[name] += Decimal(detail['amount'])
            names.setdefault(name, detail['supplier'])
    slices = {
        f'supplier:{month}:{name}': report_item(row, 'supplier_detail', f'supplier:{month}:{name}',
                                                names[name], amount, names[name])
        for name, amount in suppliers.items() if amount > ZERO
    }
    remainder = Decimal(row['total']) - sum_amounts(slices.values(), 'amount')
    if remainder:
        key = f'remainder:{month}'
        slices[key] = report_item(row, 'month_remainder', key, '报表剩余金额', remainder)
    return slices


def sum_amounts(rows, field):
    return sum((Decimal(row[field]) for row in rows), ZERO)


def group_view(kind, reports, notices, amount, manual: MechanicalNoticeMatch | None):
    identity = json.dumps(([item['item_key'] for item in reports], [n['id'] for n in notices]),
                          ensure_ascii=False, separators=(',', ':'))
    group_id = str(manual.id) if manual else f'{kind}:{sha256(identity.encode()).hexdigest()[:24]}'
    partial = bool(manual and isinstance(manual.selection, dict) and manual.selection['partial'])
    return {'group_id': group_id, 'match_type': kind, 'partial': partial or kind == 'auto_partial',
            'evidence_label': '人工部分抵消' if partial else EVIDENCE[kind],
            'amount': format(amount, '.2f'), 'report_items': reports, 'notices': notices,
            'note': manual.note if manual else None, 'can_undo': manual is not None}


class NoticePartition:
    def __init__(self, months, notices):
        self.slices = {}
        for row in months:
            slices = report_slices(row)
            if Decimal(row['total']) != ZERO or slices:
                self.slices[row['ym']] = slices
        self.whole = {row['ym']: report_item(row, 'month_total', f"month:{row['ym']}", '整月外租报表', Decimal(row['total']))
                      for row in months if row['ym'] in self.slices}
        for row in (*self.whole.values(), *(item for slices in self.slices.values() for item in slices.values())):
            row['remaining_amount'] = row['amount']
        self.notices = {row['id']: {**row, 'remaining_amount': row['stat_settle']} for row in notices}
        self.groups = []

    def untouched(self):
        return [n for n in self.notices.values() if n['remaining_amount'] == n['stat_settle']]

    def remaining_reports(self, months):
        return [item for m in months for item in
                ([self.whole[m]] if m in self.whole else self.slices.get(m, {}).values())]

    def consume_report(self, item, amount):
        month, key = item['month'], item['item_key']
        remaining = Decimal(item['remaining_amount']) - amount
        if item['kind'] == 'month_total':
            self.slices[month].clear()
            rows, key = self.whole, month
        else:
            self.whole.pop(month, None)
            rows = self.slices[month]
        self.update_remaining(rows, key, item, remaining)

    @staticmethod
    def update_remaining(rows, key, item, remaining):
        if remaining:
            rows[key] = {**item, 'remaining_amount': format(remaining, '.2f')}
        else:
            del rows[key]

    def consume_notice(self, item, amount):
        self.update_remaining(self.notices, item['id'], item, Decimal(item['remaining_amount']) - amount)

    def record_group(self, kind, reports, notices, manual=None):
        for item, amount in reports:
            self.consume_report(item, amount)
        for item, amount in notices:
            self.consume_notice(item, amount)
        self.groups.append(group_view(
            kind, [{**item, 'amount': format(amount, '.2f')} for item, amount in reports],
            [{**item, 'stat_settle': format(amount, '.2f')} for item, amount in notices],
            sum((amount for _, amount in reports), ZERO), manual))

    def fold(self, kind, reports, notices, manual=None):
        if not reports or not notices:
            return False
        if manual is None:
            if any(row['stat_settle'] != row['remaining_amount'] for row in notices):
                return False
            if kind != 'title_month_total' and any(row['amount'] != row['remaining_amount'] for row in reports):
                return False
        amount = sum_amounts(reports, 'remaining_amount')
        if (manual is None and amount <= ZERO) or amount != sum_amounts(notices, 'remaining_amount'):
            return False
        self.record_group(kind, [(row, Decimal(row['remaining_amount'])) for row in reports],
                          [(row, Decimal(row['remaining_amount'])) for row in notices], manual)
        return True

    def report(self, key):
        prefix, _, suffix = key.partition(':')
        month = suffix.partition(':')[0]
        if prefix == 'month' and key == f'month:{month}':
            return self.whole.get(month)
        return self.slices.get(month, {}).get(key)

    def fold_manual(self, match: MechanicalNoticeMatch):
        reports = []
        whole_months, split_months = set(), set()
        for key in match.report_keys:
            item = self.report(key)
            if item is None:
                return False
            months = whole_months if item['kind'] == 'month_total' else split_months
            months.add(item['month'])
            reports.append(item)
        ids = match.notice_ids
        if (whole_months & split_months or len(set(match.report_keys)) != len(reports)
                or len(set(ids)) != len(ids) or any(i not in self.notices for i in ids)):
            return False
        notices = [self.notices[i] for i in ids]
        if isinstance(match.selection, list):
            return self.fold('manual', reports, notices, match)
        report_debits = [(row, Decimal(match.selection['reports'][row['item_key']])) for row in reports]
        notice_debits = [(row, Decimal(match.selection['notices'][str(row['id'])])) for row in notices]
        for row, amount in (*report_debits, *notice_debits):
            available = Decimal(row['remaining_amount'])
            if amount != available and (amount * available <= ZERO or abs(amount) > abs(available)):
                return False
        self.record_group('manual', report_debits, notice_debits, match)
        return True

    def apply_permanent(self, item):
        target = item['notice_target']
        is_report = target['kind'] == 'report'
        row = self.report(target['item_key']) if is_report else self.notices.get(target['id'])
        if row is None:
            return ZERO, False
        remaining = Decimal(row['remaining_amount'])
        requested = Decimal(item['original_amount']) * (-1 if is_report else 1)
        if remaining * requested <= ZERO:
            return ZERO, False
        applied = min(remaining, requested) if remaining > ZERO else max(remaining, requested)
        if is_report:
            self.consume_report(row, applied)
            return -applied, not row['is_grace_period']
        self.consume_notice(row, applied)
        return applied, True


def _unique_subset(rows, target):
    if len(rows) > 12:
        return []
    amounts = [Decimal(row['remaining_amount']) for row in rows]
    found = []
    for size in range(1, len(rows) + 1):
        for subset in combinations(range(len(rows)), size):
            if sum((amounts[i] for i in subset), ZERO) == target:
                if found:
                    return []
                found = [rows[i] for i in subset]
    return found


def _month_groups(month_sets):
    groups = []
    for months in month_sets:
        if not months:
            continue
        merged = set(months)
        for group in groups.copy():
            if group & merged:
                merged.update(group)
                groups.remove(group)
        groups.append(merged)
    return groups


SUPPLIER_SUFFIX = re.compile(
    r'(?:(?:工程机械|机械设备|机械)?租赁|吊装工程|工程)?(?:有限责任公司|有限公司|公司)$'
    r'|(?:工程机械|机械设备|机械)?租赁部$|(?:吊装)?服务部$'
)


def _looks_like_supplier_typo(a, b):
    left, right = SUPPLIER_SUFFIX.sub('', a), SUPPLIER_SUFFIX.sub('', b)
    return min(len(left), len(right)) >= 2 and (
        sorted(left) == sorted(right) or SequenceMatcher(None, left, right).ratio() >= 0.6)


def _suggestions(reports, notices, effective):
    by_report = defaultdict(list)
    by_notice = defaultdict(list)
    for row in reports:
        amount = Decimal(row['remaining_amount'])
        if row['kind'] == 'supplier_detail' and amount > ZERO:
            by_report[row['month'], amount].append(row)
    for notice in notices:
        amount = Decimal(notice['remaining_amount'])
        if amount > ZERO:
            by_notice[effective[notice['id']], amount].append(notice)
    suggestions = []
    for (month, amount), rows in by_report.items():
        matches = by_notice.get((month, amount), [])
        if len(rows) != 1 or len(matches) != 1:
            continue
        report, notice = rows[0], matches[0]
        a, b = supplier_key(report['supplier'] or ''), supplier_key(notice['payee'] or '')
        if a and b and a != b and _looks_like_supplier_typo(a, b):
            suggestions.append({
                'suggestion_id': f"typo:{report['item_key']}:{notice['id']}",
                'reason': '同月金额相等，供应商名称疑似笔误', 'month': month, 'amount': format(amount, '.2f'),
                'report_keys': [report['item_key']], 'notice_ids': [notice['id']],
                'report_supplier': report['supplier'], 'notice_payee': notice['payee'],
            })
    return suggestions


def match_notices(months, notices, manual_matches=(), permanent_items=()):
    partition = NoticePartition(months, notices)
    report_months = {row['ym'] for row in months}
    dated_months = (n['doc_date'][:7] for n in notices)
    through = max((*report_months, *(m for m in dated_months if YEAR_MONTH.fullmatch(m))), default='')
    title_months, multi, effective = {}, {}, {}
    for n in notices:
        key = n['id']
        args = (n['title'], report_months, through, n['doc_date'])
        title_months[key] = title_month(*args)
        multi[key] = frozenset() if title_months[key] else title_month_set(*args)
        effective[key] = None if multi[key] else title_months[key] or n['doc_date'][:7]
    stale = []
    for match in manual_matches:
        if not partition.fold_manual(match):
            stale.append({'group_id': str(match.id), 'note': match.note,
                          'report_keys': match.report_keys, 'notice_ids': match.notice_ids,
                          'partial': isinstance(match.selection, dict) and match.selection['partial']})

    applied = {}
    due_adjustment = ZERO
    for item in sorted(permanent_items, key=lambda row: row['id']):
        amount, affects_due = partition.apply_permanent(item)
        applied[item['id']] = format(amount, '.2f')
        if affects_due:
            due_adjustment += amount

    for kind, notice_month in (
        ('same_month_total', lambda notice: notice['doc_date'][:7]),
        ('title_month_total', lambda notice: title_months[notice['id']]),
    ):
        by_month = defaultdict(list)
        for notice in partition.notices.values():
            if notice['remaining_amount'] != notice['stat_settle']:
                continue
            by_month[notice_month(notice)].append(notice)
        for month, report in list(partition.whole.items()):
            partition.fold(kind, [report], by_month.get(month, []))

    for month in sorted(partition.whole):
        report = partition.whole[month]
        target = Decimal(report['remaining_amount'])
        if target <= ZERO or report['remaining_amount'] != report['amount']:
            continue
        year, number = map(int, month.split('-'))
        following = f'{year + (number == 12):04d}-{number % 12 + 1:02d}'
        available = partition.untouched()
        anchors = [n for n in available if title_months[n['id']] == month]
        undated = [n for n in available if not title_months[n['id']] and effective[n['id']] in (month, following)]
        if not undated:
            continue
        if not partition.fold('next_month_total', [report], anchors + undated):
            subset = _unique_subset(undated, target - sum_amounts(anchors, 'remaining_amount'))
            if subset:
                partition.fold('next_month_total', [report], anchors + subset)

    for month, slices in partition.slices.items():
        by_supplier = defaultdict(list)
        for notice in partition.untouched():
            if effective[notice['id']] == month:
                by_supplier[supplier_key(notice['payee'])].append(notice)
        for key, report in list(slices.items()):
            if report['kind'] == 'supplier_detail':
                partition.fold('supplier_detail', [report], by_supplier.get(key.split(':', 2)[2], []))

    reports_by_supplier = defaultdict(list)
    notices_by_supplier = defaultdict(list)
    for slices in partition.slices.values():
        for key, report in slices.items():
            if report['kind'] == 'supplier_detail' and report['remaining_amount'] == report['amount']:
                reports_by_supplier[key.split(':', 2)[2]].append(report)
    for notice in partition.notices.values():
        if notice['remaining_amount'] == notice['stat_settle']:
            notices_by_supplier[supplier_key(notice['payee'])].append(notice)
    for name, reports in reports_by_supplier.items():
        partition.fold('supplier_detail', reports, notices_by_supplier.get(name, []))

    for group in _month_groups(multi[n['id']] for n in partition.untouched()):
        reports = partition.remaining_reports(sorted(group))
        matching = [n for n in partition.untouched() if title_months[n['id']] in group
                    or (multi[n['id']] and multi[n['id']] <= group)]
        partition.fold('multi_month_total', reports, matching)

    for month, report in list(partition.whole.items()):
        if Decimal(report['remaining_amount']) <= ZERO:
            continue
        available = partition.untouched()
        if any(month in multi[n['id']] for n in available):
            continue
        matching = [n for n in available if title_months[n['id']] == month]
        if any(Decimal(n['remaining_amount']) <= ZERO for n in matching):
            continue
        amount = sum_amounts(matching, 'remaining_amount')
        if ZERO < amount < Decimal(report['remaining_amount']):
            partition.record_group('auto_partial', [(report, amount)],
                                   [(n, Decimal(n['remaining_amount'])) for n in matching])

    reports = partition.remaining_reports(partition.slices)
    remaining = list(partition.notices.values())
    return {
        'matched_groups': partition.groups, 'unmatched_reports': reports,
        'unmatched_notices': remaining, 'stale_manual_matches': stale,
        'suggested_matches': _suggestions(reports, remaining, effective),
        'applied_permanent': applied, 'due_adjustment': due_adjustment,
    }


def manual_selection(data, report_keys, notice_ids, note):
    if (not isinstance(report_keys, list) or not report_keys
            or any(not isinstance(key, str) for key in report_keys)
            or not isinstance(notice_ids, list) or not notice_ids
            or any(type(i) is not int or i <= 0 for i in notice_ids)):
        raise MustReportError('请选择要确认对平的报表和通知书')
    reports = {row['item_key']: row for row in data['unmatched_reports']}
    notices = {row['id']: row for row in data['unmatched_notices']}
    if (len(set(report_keys)) != len(report_keys) or len(set(notice_ids)) != len(notice_ids)
            or not reports.keys() >= set(report_keys) or not notices.keys() >= set(notice_ids)):
        raise MustReportError('所选报表或通知书已变化，请重新核对后选择')
    report_amounts = {key: Decimal(reports[key]['remaining_amount']) for key in sorted(report_keys)}
    notice_amounts = {str(i): Decimal(notices[i]['remaining_amount']) for i in sorted(notice_ids)}
    left, right = sum(report_amounts.values(), ZERO), sum(notice_amounts.values(), ZERO)
    if left <= ZERO or right <= ZERO:
        raise MustReportError('两边所选记录的剩余金额合计都须大于零')
    partial = left != right
    if partial:
        larger = report_amounts if left > right else notice_amounts
        if len(larger) != 1:
            raise MustReportError(AMBIGUOUS_OFFSET)
        larger[next(iter(larger))] = min(left, right)
    if not isinstance(note, str) or len(note.strip()) > 200 or '\0' in note:
        raise MustReportError('备注最多 200 字，请检查输入')
    return MechanicalNoticeMatch(selection={
        'reports': {key: format(amount, '.2f') for key, amount in report_amounts.items()},
        'notices': {key: format(amount, '.2f') for key, amount in notice_amounts.items()},
        'partial': partial,
    }, notice_ids=sorted(notice_ids), note=note.strip())


def permanent_target(data, target, start_month):
    if isinstance(target, dict) and target.get('kind') == 'report' and isinstance(target.get('item_key'), str):
        key = target['item_key']
        row = next((row for row in data['unmatched_reports'] if row['item_key'] == key), None)
        if row:
            return {'kind': 'report', 'item_key': key}, row['month'], -Decimal(row['remaining_amount'])
    if isinstance(target, dict) and target.get('kind') == 'notice' and type(target.get('id')) is int:
        key = target['id']
        row = next((row for row in data['unmatched_notices'] if row['id'] == key), None)
        if row:
            try:
                canonical = date.fromisoformat(row['doc_date']).isoformat()
                origin = canonical[:7] if canonical == row['doc_date'] else ''
            except ValueError:
                origin = ''
            return {'kind': 'notice', 'id': key}, origin if origin >= start_month else '', Decimal(row['remaining_amount'])
    return None
