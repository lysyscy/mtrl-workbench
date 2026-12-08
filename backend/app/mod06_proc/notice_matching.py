"""Partition the current report amounts and notice settlements without changing their totals."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from app.core.errors import MustReportError
from app.core.money import ZERO
from app.mod06_proc.workbench_models import MechanicalNoticeMatch

EVIDENCE = {
    'manual': '人工确认已对平',
    'same_month_total': '同月整月相等',
    'title_month_total': '标题月份整月相等',
    'supplier_detail': '同供应商明细相等',
}
TITLE_MONTH = re.compile(r'(?<![0-9])(?:(?P<year>[0-9]{4}|[0-9]{2})\s*年\s*)?(?P<month>[0-9]{1,2})\s*月')
TITLE_RANGE = re.compile(
    r'[0-9]{1,2}\s*(?:月份?)?\s*[-－–—~～、/／至到和及,，&]\s*'
    r'(?:(?:[0-9]{4}|[0-9]{2})\s*年\s*)?[0-9]{1,2}\s*月'
)
YEAR_MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])')
PARENTHESES = str.maketrans('（）', '()')


def title_month(title: str, report_months: set[str], through: str) -> str | None:
    mentions = list(TITLE_MONTH.finditer(title))
    if len(mentions) != 1 or TITLE_RANGE.search(title) or not report_months:
        return None
    year, month = mentions[0].group('year', 'month')
    if not 1 <= int(month) <= 12:
        return None
    suffix = f'-{int(month):02d}'
    if year:
        resolved = (f'20{year}' if len(year) == 2 else year) + suffix
        return resolved if resolved in report_months else None
    start = min(report_months)
    first_year = int(start[:4]) + (suffix < start[4:])
    last_year = int(through[:4]) - (suffix > through[4:])
    resolved = f'{first_year:04d}{suffix}'
    return resolved if first_year == last_year and resolved in report_months else None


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
    return {'group_id': group_id, 'match_type': kind, 'evidence_label': EVIDENCE[kind],
            'amount': format(amount, '.2f'), 'report_items': reports, 'notices': notices,
            'note': manual.note if manual else None, 'can_undo': manual is not None}


class NoticePartition:
    def __init__(self, months, notices):
        self.whole = {row['ym']: report_item(row, 'month_total', f"month:{row['ym']}", '整月外租报表', Decimal(row['total']))
                      for row in months}
        self.slices = {row['ym']: report_slices(row) for row in months}
        self.notices = {row['id']: row for row in notices}
        self.groups = []

    def fold(self, kind, reports, notices, manual=None):
        if not reports or not notices:
            return False
        amount = sum_amounts(reports, 'amount')
        if (manual is None and amount <= ZERO) or amount != sum_amounts(notices, 'stat_settle'):
            return False
        for item in reports:
            month, key = item['month'], item['item_key']
            self.whole.pop(month, None)
            if item['kind'] == 'month_total':
                self.slices[month].clear()
            else:
                del self.slices[month][key]
        for notice in notices:
            del self.notices[notice['id']]
        self.groups.append(group_view(kind, reports, notices, amount, manual))
        return True

    def fold_manual(self, match: MechanicalNoticeMatch):
        reports = []
        whole_months, split_months = set(), set()
        for key in match.report_keys:
            prefix, _, suffix = key.partition(':')
            month = suffix.partition(':')[0]
            if prefix == 'month':
                item = self.whole.get(month) if key == f'month:{month}' else None
                whole_months.add(month)
            else:
                item = self.slices.get(month, {}).get(key)
                split_months.add(month)
            if item is None:
                return False
            reports.append(item)
        ids = match.notice_ids
        if (whole_months & split_months or len(set(match.report_keys)) != len(reports)
                or len(set(ids)) != len(ids) or any(i not in self.notices for i in ids)):
            return False
        return self.fold('manual', reports, [self.notices[i] for i in ids], match)


def match_notices(months, notices, manual_matches=()):
    partition = NoticePartition(months, notices)
    report_months = set(partition.whole)
    dated_months = (n['doc_date'][:7] for n in notices)
    through = max((*report_months, *(m for m in dated_months if YEAR_MONTH.fullmatch(m))), default='')
    title_months = {n['id']: title_month(n['title'], report_months, through) for n in notices}
    stale = []
    for match in manual_matches:
        if not partition.fold_manual(match):
            stale.append({'group_id': str(match.id), 'note': match.note,
                          'report_keys': match.report_keys, 'notice_ids': match.notice_ids})

    for kind, notice_month in (
        ('same_month_total', lambda notice: notice['doc_date'][:7]),
        ('title_month_total', lambda notice: title_months[notice['id']]),
    ):
        by_month = defaultdict(list)
        for notice in partition.notices.values():
            by_month[notice_month(notice)].append(notice)
        for month, report in list(partition.whole.items()):
            partition.fold(kind, [report], by_month.get(month, []))

    for month, slices in partition.slices.items():
        by_supplier = defaultdict(list)
        for notice in partition.notices.values():
            if month in (notice['doc_date'][:7], title_months[notice['id']]):
                by_supplier[supplier_key(notice['payee'])].append(notice)
        for key, report in list(slices.items()):
            if report['kind'] == 'supplier_detail':
                partition.fold('supplier_detail', [report], by_supplier.get(key.split(':', 2)[2], []))

    reports_by_supplier = defaultdict(list)
    notices_by_supplier = defaultdict(list)
    for slices in partition.slices.values():
        for key, report in slices.items():
            if report['kind'] == 'supplier_detail':
                reports_by_supplier[key.split(':', 2)[2]].append(report)
    for notice in partition.notices.values():
        notices_by_supplier[supplier_key(notice['payee'])].append(notice)
    for name, reports in reports_by_supplier.items():
        partition.fold('supplier_detail', reports, notices_by_supplier.get(name, []))

    return {'matched_groups': partition.groups, 'unmatched_reports': [
        item for month, slices in partition.slices.items()
        for item in ([partition.whole[month]] if month in partition.whole else slices.values())
    ], 'unmatched_notices': list(partition.notices.values()), 'stale_manual_matches': stale}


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
    if sum_amounts((reports[key] for key in report_keys), 'amount') != sum_amounts(
            (notices[i] for i in notice_ids), 'stat_settle'):
        raise MustReportError('所选报表与通知书的金额须一致')
    if not isinstance(note, str) or len(note.strip()) > 200 or '\0' in note:
        raise MustReportError('备注最多 200 字，请检查输入')
    return MechanicalNoticeMatch(report_keys=sorted(report_keys), notice_ids=sorted(notice_ids), note=note.strip())
