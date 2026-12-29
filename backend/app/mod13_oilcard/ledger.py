"""充值/调整/退款/转账与期初核对；归属快照不随档案关系改变。"""
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select

from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO, sum_money
from app.mod01_projects import service as projects
from .invoices import registered_allocations
from .models import OilAccount, OilCard, OilEntry, OilOpeningBalance
from .tx import check_version, get_locked, lock_domain, parse_amount, parse_date, resolve_attribution


def _fields(session, values, row=None):
    kind, amount = values['kind'], parse_amount(values['amount'])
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
    return {**resolve_attribution(session, values, row), 'kind': kind, 'amount': amount,
            'date_text': values['date_text'], 'entry_date': parse_date(values['date_text']), 'remark': values['remark']}


def save_entry(session, values, *, key=None, version=''):
    lock_domain(session)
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
            return _update_transfer_entry(session, current, values, version=version)
        row = get_locked(session, OilEntry, key)
        check_version(row, version)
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


def delete_entry(session, key, version):
    lock_domain(session)
    row = get_locked(session, OilEntry, key)
    check_version(row, version)
    _require_live(row)
    if session.scalar(select(OilEntry.id).where(
            OilEntry.related_entry_id == key, OilEntry.deleted.is_(False)).limit(1)):
        raise MustReportError('这笔充值已有退款，请先处理退款。')
    rows = (row,)
    if row.transfer_id:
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


def validate_pair(rows):
    pair = {row.kind: row for row in rows}
    if len(rows) != 2 or set(pair) != {'transfer_out', 'transfer_in'}:
        raise MustReportError('转账两端未能完整核对，请先重读，不重复登记。')
    outgoing, incoming = pair['transfer_out'], pair['transfer_in']
    if (not outgoing.transfer_id or outgoing.transfer_id != incoming.transfer_id or
            outgoing.version != incoming.version or outgoing.account_id == incoming.account_id or
            outgoing.date_text != incoming.date_text or outgoing.entry_date != incoming.entry_date or
            outgoing.deleted != incoming.deleted or outgoing.amount >= ZERO or incoming.amount <= ZERO
            or sum_money(row.amount for row in rows) != ZERO):
        raise MustReportError('转账两端的金额、日期或关联不一致，请先核对。')
    return outgoing, incoming


def validate_transfers(rows):
    groups = {}
    for row in rows:
        if row.transfer_id is not None:
            groups.setdefault(row.transfer_id, []).append(row)
    for pair in groups.values():
        validate_pair(pair)


def _pair(session, transfer_id):
    return validate_pair(list(session.scalars(select(OilEntry).where(
        OilEntry.transfer_id == transfer_id).order_by(OilEntry.id).with_for_update()
        .execution_options(populate_existing=True))))


def create_transfer(session, values):
    lock_domain(session)
    transfer_id = values['request_id']
    existing = list(session.scalars(select(OilEntry).where(OilEntry.transfer_id == transfer_id).order_by(OilEntry.id).with_for_update()))
    amount = parse_amount(values['amount'])
    if amount <= ZERO:
        raise MustReportError('转账请填写大于0的金额，系统会分别记转出和转入。')
    if existing:
        outgoing, incoming = validate_pair(existing)
        _require_live(outgoing)
        matches = (outgoing.project_id == values['out_project_id'] and outgoing.account_id == values['out_account_id'] and
            incoming.project_id == values['in_project_id'] and incoming.account_id == values['in_account_id'] and
            incoming.amount == amount and outgoing.date_text == values['date_text'] and
            outgoing.remark == values['out_remark'] and incoming.remark == values['in_remark'])
        if not matches:
            raise DataConflictError('这次转账请求已登记且内容不同，请重读核对，勿重复转账。')
        return outgoing, incoming
    if values['out_account_id'] == values['in_account_id']:
        raise MustReportError('转出和转入请选择不同用卡账户；同项目的不同账户可以转账。')
    assignments = {}
    # 先稳定取得两个账户，再插入两端；任一端无效均不产生账务。
    for side in sorted(('out', 'in'), key=lambda side: values[f'{side}_account_id']):
        assignments[side] = resolve_attribution(session, {'account_id': values[f'{side}_account_id'], 'project_id': values[f'{side}_project_id']})
    remarks = {side: values[f'{side}_remark'] for side in ('out', 'in')}
    return _create_pair(session, transfer_id, amount, values['date_text'], assignments, remarks)


def _create_pair(session, transfer_id, amount, date_text, assignments, remarks):
    """Insert both legs with one identity and version; callers hold the oilcard lock."""
    version = str(uuid4())
    rows = []
    for side, kind, signed in (('out', 'transfer_out', -amount), ('in', 'transfer_in', amount)):
        row = OilEntry(request_id=str(uuid5(UUID(transfer_id), kind)), transfer_id=transfer_id,
            kind=kind, amount=signed, date_text=date_text, entry_date=parse_date(date_text),
            remark=remarks[side], version=version, updated_by=current_operator(), **assignments[side])
        session.add(row)
        rows.append(row)
    session.flush()
    return validate_pair(rows)


def _update_transfer_entry(session, row, values, *, version):
    if values['kind'] != row.kind:
        raise MustReportError('转入和转出类型固定，不能通过普通类型选择更改。')
    assignment = resolve_attribution(session, values, row)
    outgoing, incoming = _pair(session, row.transfer_id)
    target = outgoing if row.kind == 'transfer_out' else incoming
    other = incoming if target is outgoing else outgoing
    check_version(target, version)
    if assignment['account_id'] == other.account_id:
        raise MustReportError('转入和转出不能改为同一用卡账户。')
    amount = parse_amount(values['amount'])
    if target.kind == 'transfer_out' and amount >= ZERO or target.kind == 'transfer_in' and amount <= ZERO:
        raise MustReportError('转出记录请保持负数，转入记录请保持正数；两端会一起更新。')
    amount = abs(amount)
    fields = {**assignment, 'remark': values['remark']}
    changed = any(getattr(target, field) != value for field, value in fields.items()) or target.date_text != values['date_text'] or incoming.amount != amount
    if not changed:
        return target
    for field, value in fields.items():
        setattr(target, field, value)
    new_version = str(uuid4())
    for current in (outgoing, incoming):
        current.date_text, current.entry_date = values['date_text'], parse_date(values['date_text'])
        current.amount = -amount if current.kind == 'transfer_out' else amount
        current.version, current.updated_by = new_version, current_operator()
    session.flush()
    validate_pair((outgoing, incoming))
    return target
