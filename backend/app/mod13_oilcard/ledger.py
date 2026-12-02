"""充值/调整/退款与期初核对；归属快照不随档案关系改变。"""
from datetime import date
from decimal import Decimal
import re
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO, amount_text, sum_money, to_money
from app.mod01_projects import service as projects
from .models import OilAccount, OilCard, OilEntry, OilOpeningBalance
from .service import _check_version, _get, _lock


def _amount(raw):
    try:
        result = to_money(amount_text(raw))
        if abs(result) >= Decimal('10000000000000000'):
            raise ValueError()
        return result
    except (ValueError, ArithmeticError) as exc:
        raise MustReportError('请填写有效金额，最多16位整数和两位小数。') from exc


def _date(raw):
    # 原文保持；无法明确识别的日期/文字/空白都不摊入某个核算月。
    try:
        return date.fromisoformat(raw) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw) else None
    except ValueError:
        return None


def _attribution(session, values, row=None):
    if row is not None and (row.project_id, row.account_id) == (values['project_id'], values['account_id']):
        return {'project_id': row.project_id, 'account_id': row.account_id, 'card_id': row.card_id}
    account = _get(session, OilAccount, values['account_id'])
    if account.project_id != values['project_id']:
        raise MustReportError('项目与用卡账户不对应，请重新选择账户后一起保存。')
    return {'project_id': account.project_id, 'account_id': account.id, 'card_id': account.card_id}


def _fields(session, values, row=None):
    kind, amount = values['kind'], _amount(values['amount'])
    if row is not None and row.kind == 'refund':
        if kind != 'refund' or (row.project_id, row.account_id) != (values['project_id'], values['account_id']):
            raise MustReportError('退款保留原充值的归属与关联，请只更正日期、金额或备注。')
    elif kind not in ('recharge', 'adjustment'):
        raise MustReportError('普通记录请选择充值或调整；退款、转账请使用对应操作。')
    if kind == 'recharge' and amount <= ZERO:
        raise MustReportError('充值金额必须大于0；增减调账请选择调整。')
    if kind == 'refund' and amount >= ZERO:
        raise MustReportError('退款记录显示冲减金额，请填写负数。')
    if row is not None and row.kind == 'recharge' and kind != row.kind and session.scalar(
            select(OilEntry.id).where(OilEntry.related_entry_id == row.id, OilEntry.deleted.is_(False)).limit(1)):
        raise MustReportError('这笔充值已有退款关联，不能改为其他类型。')
    return {**_attribution(session, values, row), 'kind': kind, 'amount': amount,
            'date_text': values['date_text'], 'entry_date': _date(values['date_text']), 'remark': values['remark']}


def save_entry(session, values, *, key=None, version=''):
    _lock(session)
    if key is None:
        existing = session.scalar(select(OilEntry).where(OilEntry.request_id == values['request_id']))
        if existing is not None:
            _require_live(existing)
            fields = _fields(session, values, existing)
            if any(getattr(existing, k) != v for k, v in fields.items()):
                raise DataConflictError('这次充值请求已登记且内容不同，请重读核对，勿重复入账。')
            return existing
        row = OilEntry(request_id=values['request_id'], **_fields(session, values))
        session.add(row)
    else:
        current = session.get(OilEntry, key, populate_existing=True)
        if current is not None:
            _require_live(current)
        if current is not None and current.transfer_id is not None:
            from .transfers import update_entry
            return update_entry(session, current, values, version=version)
        row = _get(session, OilEntry, key)
        _check_version(row, version)
        fields = _fields(session, values, row)
        if all(getattr(row, k) == v for k, v in fields.items()):
            return row
        for field, value in fields.items():
            setattr(row, field, value)
    row.version, row.updated_by = str(uuid4()), current_operator()
    session.flush()
    return row


def _require_live(row):
    if row.deleted:
        raise MustReportError('这条账务已删除，请重读核对。')


def validate_live_refunds(session):
    original = aliased(OilEntry)
    invalid = session.scalar(select(OilEntry.id).join(original, OilEntry.related_entry_id == original.id)
        .where(OilEntry.kind == 'refund', OilEntry.deleted.is_(False),
            (original.deleted.is_(True)) | (original.kind != 'recharge')).limit(1))
    if invalid is not None:
        raise DataConflictError('原充值存在有效退款，当前无法撤销或重做，请先核对退款。')


def delete_entry(session, key, version):
    _lock(session)
    row = _get(session, OilEntry, key)
    _check_version(row, version)
    _require_live(row)
    if session.scalar(select(OilEntry.id).where(
            OilEntry.related_entry_id == key, OilEntry.deleted.is_(False)).limit(1)):
        raise MustReportError('这笔充值已有退款，请先处理退款。')
    rows = (row,)
    if row.transfer_id:
        from .transfers import _pair
        rows = _pair(session, row.transfer_id)
    new_version = str(uuid4())
    for item in rows:
        item.deleted, item.version, item.updated_by = True, new_version, current_operator()
    session.flush()
    return [item.id for item in rows]


def entry_data(row):
    return {**{key: getattr(row, key) for key in ('id', 'request_id', 'kind', 'account_id', 'project_id',
        'card_id', 'date_text', 'remark', 'related_entry_id', 'transfer_id', 'version')}, 'amount': str(row.amount),
        'entry_date': row.entry_date.isoformat() if row.entry_date else None}


def _saved_rows(session):
    rows = list(session.scalars(select(OilEntry).where(OilEntry.deleted.is_(False)).order_by(OilEntry.id)))
    from .transfers import validate_transfers
    validate_transfers(rows)
    return rows


def entries(session):
    rows = _saved_rows(session)
    return {'entries': [entry_data(row) for row in rows], 'total_amount': str(sum_money(row.amount for row in rows))}


def confirmed_openings(session):
    rows = list(session.scalars(select(OilOpeningBalance).where(OilOpeningBalance.confirmed.is_(True))
        .order_by(OilOpeningBalance.cutoff_ym, OilOpeningBalance.id)))
    return {'rows': [{'id': row.id, 'project_id': row.project_id, 'account_id': row.account_id,
        'date_text': row.original_date_text, 'cutoff_ym': row.cutoff_ym, 'amount': str(row.amount),
        'remark': row.remark, 'source_note': row.source_note} for row in rows],
        'total_amount': str(sum_money(row.amount for row in rows))}


def export_snapshot(session):
    """全量已保存充值台账；不接受页面筛选，也不把期初当明细重复导出。"""
    data = entries(session)
    project_names = {p.id: p.disp.strip() or '未设置展示名' for p in projects.all_projects(session)}
    accounts = {a.id: a.name for a in session.scalars(select(OilAccount))}
    cards = {c.id: c.card_no or f'卡号待补 #{c.id}' for c in session.scalars(select(OilCard))}
    kinds = {'recharge': '充值', 'adjustment': '调整', 'refund': '退款', 'transfer_out': '转出', 'transfer_in': '转入'}
    return {'total_amount': data['total_amount'], 'rows': [{**row,
        'project': project_names[row['project_id']], 'account': accounts[row['account_id']],
        'card': cards[row['card_id']] if row['card_id'] is not None else '未关联卡片',
        'kind_label': kinds[row['kind']]} for row in data['entries']]}


def reconciliation(session):
    accounts = list(session.scalars(select(OilAccount).order_by(OilAccount.id)))
    cards = {card.id: card for card in session.scalars(select(OilCard))}
    groups = {}
    def group(account_id, project_id, card_id):
        key = (account_id, project_id, card_id)
        if key not in groups:
            groups[key] = {'account_id': account_id, 'project_id': project_id, 'card_id': card_id,
                          'recharge': [], 'opening': [], 'invoiced': []}
        return groups[key]
    for account in accounts:
        group(account.id, account.project_id, account.card_id)
    for entry in _saved_rows(session):
        group(entry.account_id, entry.project_id, entry.card_id)['recharge'].append(entry.amount)
    for opening in session.scalars(select(OilOpeningBalance).where(OilOpeningBalance.confirmed.is_(True))):
        group(opening.account_id, opening.project_id, opening.card_id)['opening'].append(opening.amount)
    from .invoices import registered_allocations
    for allocation in registered_allocations(session):
        group(allocation.account_id, allocation.project_id, allocation.card_id)['invoiced'].append(allocation.amount)
    current = {a.id: (a.project_id, a.card_id) for a in accounts}
    rows = []
    for item in groups.values():
        card = cards.get(item['card_id'])
        recharge, opening = sum_money(item.pop('recharge')), sum_money(item.pop('opening'))
        invoiced = sum_money(item.pop('invoiced'))
        total = sum_money((recharge, opening))
        rows.append({**item, 'primary_card_id': card.parent_card_id if card else None,
            'current': current.get(item['account_id']) == (item['project_id'], item['card_id']),
            'recharge_amount': str(recharge), 'opening_amount': str(opening), 'total_amount': str(total),
            'invoiced_amount': str(invoiced), 'difference_amount': str(total - invoiced)})
    return {'rows': rows, 'total_amount': str(sum_money(row['total_amount'] for row in rows)),
            'invoiced_amount': str(sum_money(row['invoiced_amount'] for row in rows)),
            'difference_amount': str(sum_money(row['difference_amount'] for row in rows))}
