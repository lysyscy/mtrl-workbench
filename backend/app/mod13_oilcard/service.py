"""油卡档案业务出口；项目身份只通过项目域服务取得。"""
from uuid import uuid4

from sqlalchemy import case, cast, func, or_, select, text, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, aliased

from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO, sum_money
from app.core.references import project_references as collect_references
from app.mod01_projects import service as projects
from .models import (OilAccount, OilAccountAssignment, OilCard, OilCardCustodyEvent, OilEntry, OilOpeningBalance,
    OilInvoice, OilInvoiceAllocation, OilInvoiceOriginal, OilFeeCustom, OilBigCustom)

CARD_STATUS_LABELS = {'active': '在用', 'reclaimed': '机关回收', 'archived': '已归档'}

def add_project_linkage(session: Session, project_id: int) -> None:
    from .linkage import add_project_linkage as add
    add(session, project_id)


def has_big_custom(session: Session, project_id: int) -> bool:
    return session.scalar(select(OilBigCustom.project_id).where(OilBigCustom.project_id == project_id).limit(1)) is not None


def _lock(session):
    # 档案量小，串行校验主副卡关系，避免交叉修改形成非法关联。
    session.execute(text('SELECT pg_advisory_xact_lock(453, 13)'))


def _get(session, model, key):
    row = session.get(model, key, with_for_update=True, populate_existing=True)
    if row is None:
        raise MustReportError('这条油卡档案已不存在，请重读核对。')
    return row


def _check_version(row, version):
    if row.version != version:
        raise DataConflictError('这条档案已被修改，请重读核对后再保存。')


def _active_parent(card):
    if card.status == 'archived':
        raise MustReportError('请先启用上级油卡，或改挂在用卡片。')


def _reject_children(children, label):
    if children:
        raise MustReportError(f'请先归档或改挂在用{label}：' + '、'.join(children))


def validate_archive_hierarchy(session):
    """Historical replay restores snapshots without calling save_*."""
    parent = aliased(OilCard)
    cards = list(session.scalars(select(OilCard).join(parent, OilCard.parent_card_id == parent.id)
        .where(OilCard.status != 'archived', parent.status == 'archived')))
    _reject_children([c.card_no or f'#{c.id}' for c in cards], '副卡')
    accounts = list(session.scalars(select(OilAccount.name).join(OilCard, OilAccount.card_id == OilCard.id)
        .where(OilAccount.status == 'active', OilCard.status != 'active')))
    _reject_children(accounts, '账户')


def _card_fields(session, values, row=None):
    card_no = values.get('card_no')
    if card_no is not None:
        card_no = card_no.strip() or None
    kind, parent_id = values['kind'], values['parent_card_id']
    holder = (values.get('holder') or '').strip()
    if kind != 'primary' and holder:
        raise MustReportError('持卡人仅在主卡维护。')
    status = values.get('status', row.status if row is not None else 'active')
    if kind == 'primary' and status == 'reclaimed':
        raise MustReportError('主卡常驻机关保管，不能设为机关回收。')
    if kind == 'primary' and parent_id is not None:
        raise MustReportError('主卡不能再选择所属主卡。')
    if parent_id is not None:
        parent = _get(session, OilCard, parent_id)
        if parent.kind != 'primary' or row is not None and parent.id == row.id:
            raise MustReportError('所属主卡请选择另一张主卡。')
        if status in ('active', 'reclaimed') or row is None or row.parent_card_id != parent_id:
            _active_parent(parent)
    if row is not None and status == 'archived' and row.kind == 'primary':
        children = session.scalars(select(OilCard).where(OilCard.parent_card_id == row.id, OilCard.status != 'archived'))
        _reject_children([child.card_no or f'#{child.id}' for child in children], '副卡')
    if row is not None and status in ('reclaimed', 'archived') and row.kind == 'secondary':
        children = session.scalars(select(OilAccount.name).where(OilAccount.card_id == row.id, OilAccount.status == 'active'))
        _reject_children(list(children), '账户')
    if row is not None and row.kind != kind:
        if session.scalar(select(OilCard.id).where(OilCard.parent_card_id == row.id).limit(1)):
            raise MustReportError('这张主卡仍有关联副卡，请先核对所属主卡。')
        if kind == 'primary' and session.scalar(select(OilAccount.id).where(OilAccount.card_id == row.id).limit(1)):
            raise MustReportError('这张副卡仍关联用卡账户，不能改成主卡。')
        if kind == 'primary' and any(session.scalar(select(model.id).where(model.card_id == row.id).limit(1))
                for model in (OilEntry, OilOpeningBalance, OilInvoiceAllocation)):
            raise MustReportError('这张副卡仍有历史账务，不能改成主卡。')
    if card_no is not None:
        duplicate = session.scalar(select(OilCard.id).where(OilCard.card_no == card_no))
        if duplicate is not None and (row is None or duplicate != row.id):
            raise MustReportError('完整卡号已建档，请选择已有卡片；尾号相同的不同卡可分别建档。')
    return {'card_no': card_no, 'kind': kind, 'parent_card_id': parent_id,
        'status': status, 'holder': holder, 'remark': values['remark']}


def _account_fields(session, values, row=None):
    name = values['name'].strip()
    if not name:
        raise MustReportError('请填写用卡账户名称。')
    project = projects.get_project(session, values['project_id'], for_update=True)
    if project is None or project.project_type == 'shell':
        raise MustReportError('请选择项目档案中的正式项目。')
    if values['card_id'] is not None:
        card = _get(session, OilCard, values['card_id'])
        if card.kind != 'secondary':
            raise MustReportError('用卡账户请选择副卡；主卡只维护管理信息。')
        if values['status'] == 'active' or row is None or row.card_id != card.id:
            _active_parent(card)
        if values['status'] == 'active' and card.parent_card_id is not None:
            _active_parent(_get(session, OilCard, card.parent_card_id))
    return {key: name if key == 'name' else values[key] for key in ('name', 'project_id', 'card_id', 'status', 'remark')}


def _assign(session, row, *, previous_card_id):
    session.add(OilAccountAssignment(account_id=row.id, project_id=row.project_id,
        card_id=row.card_id, previous_card_id=previous_card_id,
        change_kind='replacement' if previous_card_id is not None else 'assignment',
        changed_by=current_operator()))


def _record_custody(session, card_id, event_kind, *, account_id=None, project_id=None):
    session.add(OilCardCustodyEvent(card_id=card_id, event_kind=event_kind,
        account_id=account_id, project_id=project_id, changed_by=current_operator()))


def _last_card_order(session, fields):
    last = session.scalar(select(func.max(OilCard.display_order)).where(
        OilCard.kind == fields['kind'], OilCard.parent_card_id == fields['parent_card_id']))
    return (last or 0) + 1


def save_card(session, values, *, key=None, version='', custody_account_id=None, custody_project_id=None, record_custody=True):
    _lock(session)
    old_status = None
    if key is None:
        existing = session.scalar(select(OilCard).where(OilCard.request_id == values['request_id']))
        if existing is not None:
            return existing
        fields = _card_fields(session, values)
        row = OilCard(request_id=values['request_id'], display_order=_last_card_order(session, fields), **fields)
        session.add(row)
    else:
        row = _get(session, OilCard, key)
        _check_version(row, version)
        old_status = row.status
        fields = _card_fields(session, values, row)
        if all(getattr(row, k) == v for k, v in fields.items()):
            return row
        if (row.kind, row.parent_card_id) != (fields['kind'], fields['parent_card_id']):
            row.display_order = _last_card_order(session, fields)
        for field, value in fields.items():
            setattr(row, field, value)
    row.version, row.updated_by = str(uuid4()), current_operator()
    session.flush()
    if record_custody and row.kind == 'secondary':
        if old_status != 'reclaimed' and row.status == 'reclaimed':
            _record_custody(session, row.id, 'reclaimed', account_id=custody_account_id, project_id=custody_project_id)
        elif old_status == 'reclaimed' and row.status == 'active':
            _record_custody(session, row.id, 'dispatched', account_id=custody_account_id, project_id=custody_project_id)
    return row


def save_account(session, values, *, key=None, version=''):
    _lock(session)
    previous_card_id = None
    if key is None:
        existing = session.scalar(select(OilAccount).where(OilAccount.request_id == values['request_id']))
        if existing is not None:
            return existing
        last = session.scalar(select(func.max(OilAccount.display_order)))
        row = OilAccount(request_id=values['request_id'], display_order=(last or 0) + 1, **_account_fields(session, values))
        session.add(row)
        changed = True
    else:
        row = _get(session, OilAccount, key)
        _check_version(row, version)
        fields = _account_fields(session, values, row)
        if all(getattr(row, k) == v for k, v in fields.items()):
            return row
        old_card_id, new_card_id = row.card_id, fields['card_id']
        changed = (row.project_id, old_card_id) != (fields['project_id'], new_card_id)
        if old_card_id is not None and new_card_id is not None and old_card_id != new_card_id:
            previous_card_id = old_card_id
        for field, value in fields.items():
            setattr(row, field, value)
    row.version, row.updated_by = str(uuid4()), current_operator()
    session.flush()
    if changed:
        _assign(session, row, previous_card_id=previous_card_id)
    if row.status == 'active' and row.card_id is not None:
        card = _get(session, OilCard, row.card_id)
        if card.status == 'reclaimed':
            card.status = 'active'
            card.version = str(uuid4())
            card.updated_by = current_operator()
            session.flush()
            _record_custody(session, card.id, 'dispatched', account_id=row.id, project_id=row.project_id)
    return row


def archive_account(session, key, version, *, card_version=None, card_action=None):
    _lock(session)
    row = _get(session, OilAccount, key)
    _check_version(row, version)
    if row.status != 'active':
        raise DataConflictError('账户状态已变化，请重读核对。')
    card = None
    if card_version is not None:
        if row.card_id is None:
            raise DataConflictError('账户已无关联副卡，请重读核对。')
        card = _get(session, OilCard, row.card_id)
        _check_version(card, card_version)
        if card.kind != 'secondary' or card.status != 'active':
            raise DataConflictError('关联副卡已变化，请重读核对。')
        other_active = session.scalars(select(OilAccount.name).where(
            OilAccount.card_id == card.id, OilAccount.id != row.id, OilAccount.status == 'active'))
        _reject_children(list(other_active), '账户')
    fields = {'name': row.name, 'project_id': row.project_id, 'card_id': row.card_id,
        'status': 'archived', 'remark': row.remark}
    row = save_account(session, fields, key=key, version=version)
    if card is not None:
        action = card_action or 'archive'
        target_status = 'reclaimed' if action == 'reclaim' else 'archived'
        fields = {'card_no': card.card_no, 'kind': card.kind, 'parent_card_id': card.parent_card_id,
            'status': target_status, 'holder': card.holder, 'remark': card.remark}
        card = save_card(session, fields, key=card.id, version=card_version,
            custody_account_id=row.id, custody_project_id=row.project_id)
    return row, card


def card_data(row):
    return {key: getattr(row, key) for key in ('id', 'request_id', 'card_no', 'kind', 'status', 'parent_card_id', 'holder', 'remark', 'version')}


def account_data(row):
    return {key: getattr(row, key) for key in ('id', 'request_id', 'name', 'project_id', 'card_id', 'status', 'remark', 'version')}


def _ordered_archives(model):
    return select(model).order_by(model.display_order, model.id)


def _with_delete_status(data, reason):
    return {**data, 'deletable': reason is None, 'delete_block_reason': reason}


def archives(session):
    cards = session.execute(_ordered_archives(OilCard).add_columns(_card_delete_block_reason()))
    accounts = session.execute(_ordered_archives(OilAccount).add_columns(_account_delete_block_reason()))
    return {'cards': [_with_delete_status(card_data(row), reason) for row, reason in cards],
            'accounts': [_with_delete_status(account_data(row), reason) for row, reason in accounts]}


def reorder_archives(session, kind, parent_id, previous, order):
    _lock(session)
    model = OilAccount if kind == 'account' else OilCard
    query = select(model).order_by(model.display_order, model.id)
    if kind != 'account':
        query = query.where(OilCard.kind == kind, OilCard.parent_card_id == parent_id)
    rows = list(session.scalars(query))
    current = [row.id for row in rows]
    if sorted(order) != sorted(previous):
        raise MustReportError('排序只能移动同一组内的档案。')
    if current == order:
        return current
    if current != previous:
        raise DataConflictError('档案或顺序已变化，请重读后再拖动。')
    by_id = {row.id: row for row in rows}
    for position, key in enumerate(order):
        by_id[key].display_order = position
    return order


def _bookkeeping_references(field):
    return union_all(*(select(getattr(model, field)) for model in (OilEntry, OilOpeningBalance, OilInvoiceAllocation)))


def _account_delete_block_reason():
    account_id = OilAccountAssignment.account_id
    protected_history = select(account_id).group_by(account_id).having(or_(
        func.count() > 1, func.bool_or(OilAccountAssignment.change_kind != 'assignment')))
    return case((or_(OilAccount.id.in_(_bookkeeping_references('account_id')),
        OilAccount.id.in_(protected_history),
        OilAccount.id.in_(select(OilCardCustodyEvent.account_id))), '该账户有账务或用卡记录，请归档。'))


def _card_delete_block_reason():
    related = union_all(select(OilAccount.card_id), select(OilAccountAssignment.card_id),
        select(OilAccountAssignment.previous_card_id), select(OilCardCustodyEvent.card_id),
        _bookkeeping_references('card_id'))
    original_card_no = cast(OilInvoiceOriginal.recognized_json, JSONB)['card_no'].astext
    invoice_numbers = union_all(select(OilInvoice.card_no), select(original_card_no))
    return case(
        (OilCard.id.in_(select(OilCard.parent_card_id)), '请先逐张处理所属副卡。'),
        (OilCard.id.in_(related), '该卡有账务或关联记录，请归档。'),
        ((OilCard.card_no != '') & OilCard.card_no.in_(invoice_numbers), '该卡号已有开票记录，请归档。'))


def delete_account(session, key, version):
    _lock(session)
    row = _get(session, OilAccount, key)
    _check_version(row, version)
    reason = session.scalar(select(_account_delete_block_reason()).where(OilAccount.id == key))
    if reason is not None:
        raise MustReportError(reason)
    history = list(session.scalars(select(OilAccountAssignment).where(OilAccountAssignment.account_id == key)))
    for event in history:
        session.delete(event)
    session.flush()
    session.delete(row)


def delete_card(session, key, version):
    _lock(session)
    row = _get(session, OilCard, key)
    _check_version(row, version)
    reason = session.scalar(select(_card_delete_block_reason()).where(OilCard.id == key))
    if reason is not None:
        raise MustReportError(reason)
    session.delete(row)


def assignments(session, account_id):
    if session.get(OilAccount, account_id) is None:
        raise MustReportError('用卡账户已不存在，请重读核对。')
    return [assignment_data(row) for row in session.scalars(
                 select(OilAccountAssignment).where(OilAccountAssignment.account_id == account_id)
                 .order_by(OilAccountAssignment.id))]


def custody_data(row):
    return {**{key: getattr(row, key) for key in ('id', 'card_id', 'event_kind', 'account_id', 'project_id', 'changed_by')},
        'changed_at': row.changed_at.isoformat()}


def card_custody(session, card_id):
    if session.get(OilCard, card_id) is None:
        raise MustReportError('实体油卡已不存在，请重读核对。')
    return [custody_data(row) for row in session.scalars(
        select(OilCardCustodyEvent).where(OilCardCustodyEvent.card_id == card_id)
        .order_by(OilCardCustodyEvent.id))]


def total_export_snapshot(session):
    """全量台账的同一业务快照；域锁只持有到调用方读完并退出事务。"""
    from . import invoices, ledger

    _lock(session)
    accounts = {row.id: account_data(row) for row in session.scalars(_ordered_archives(OilAccount))}
    cards = {row.id: card_data(row) for row in session.scalars(_ordered_archives(OilCard))}
    project_names = {p.id: p.disp.strip() or '未设置展示名' for p in projects.all_projects(session)}

    def card_no(key):
        return (cards[key]['card_no'] or f'卡号待补 #{key}') if key is not None else '未关联卡片'

    def attribution(row):
        return {**row, 'project': project_names[row['project_id']],
            'account': accounts[row['account_id']]['name'], 'card': card_no(row['card_id'])}

    def account_status(key):
        return '在用' if accounts[key]['status'] == 'active' else '归档'

    reconciliation = ledger.reconciliation(session)
    reconciliation = {**reconciliation, 'rows': [{**attribution(row),
        'account_status': account_status(row['account_id']),
        'attribution': '当前归属' if row['current'] else '历史归属',
        'primary_card': card_no(row['primary_card_id']) if row['primary_card_id'] is not None else '未关联主卡',
        'primary_holder': cards[row['primary_card_id']]['holder'] if row['primary_card_id'] is not None else '',
        'account_remark': accounts[row['account_id']]['remark'],
        'primary_remark': cards[row['primary_card_id']]['remark'] if row['primary_card_id'] is not None else ''}
        for row in reconciliation['rows']]}
    reconciliation['recharge_amount'] = str(sum_money(row['recharge_amount'] for row in reconciliation['rows']))
    reconciliation['opening_amount'] = str(sum_money(row['opening_amount'] for row in reconciliation['rows']))
    invoice_snapshot = invoices.export_snapshot(session)
    allocation_rows = [{**attribution(allocation), 'invoice_id': invoice['id'],
        'invoice_no': invoice['invoice_no'], 'invoice_date': invoice['invoice_date'] or invoice['manual_date_text'],
        'manual_request_id': invoice['manual_request_id'],
        'status': invoice['status'], 'kind': invoice['kind'],
        'registered_amount': allocation['amount'] if invoice['status'] == 'registered' else str(ZERO)}
        for invoice in invoice_snapshot['rows'] for allocation in invoice['allocations']]
    opening_rows = [attribution({'id': row.id, 'source_key': row.source_key,
        'source_note': row.source_note, 'account_id': row.account_id, 'project_id': row.project_id,
        'card_id': row.card_id, 'original_date_text': row.original_date_text, 'cutoff_ym': row.cutoff_ym,
        'status': '已确认' if row.confirmed else '待确认', 'amount': str(row.amount),
        'booked_amount': str(row.amount if row.confirmed else ZERO), 'remark': row.remark})
        for row in session.scalars(select(OilOpeningBalance).order_by(OilOpeningBalance.id))]
    account_rows = [{**attribution({**row, 'account_id': row['id']}),
        'status_label': account_status(row['id'])} for row in accounts.values()]
    card_rows = [{**row, 'kind_label': '主卡' if row['kind'] == 'primary' else '副卡',
        'status_label': CARD_STATUS_LABELS[row['status']],
        'parent_card': card_no(row['parent_card_id']) if row['parent_card_id'] is not None else ''}
        for row in cards.values()]
    assignment_rows = [{**attribution(assignment_data(row)),
        'previous_card': card_no(row.previous_card_id) if row.previous_card_id is not None else '',
        'change_label': '换卡' if row.change_kind == 'replacement' else '关联变更'}
        for row in session.scalars(select(OilAccountAssignment).order_by(OilAccountAssignment.id))]
    # 两类自定义额各自保存原快照；大表截至值不能跨月份求和。
    custom_rows = [{'id': row.id, 'kind': label, 'project_id': row.project_id,
        'project': project_names[row.project_id], 'ym': row.ym,
        'amount': str(row.amount) if row.amount is not None else None, 'remark': row.remark}
        for model, label in ((OilFeeCustom, '特殊费用当月自定义额'), (OilBigCustom, '大表截至月额外快照'))
        for row in session.scalars(select(model).order_by(model.project_id, model.ym, model.id))]
    return {'reconciliation': reconciliation, 'ledger': ledger.export_snapshot(session),
        'invoices': invoice_snapshot, 'allocations': allocation_rows, 'openings': opening_rows,
        'accounts': account_rows, 'cards': card_rows, 'assignments': assignment_rows, 'customs': custom_rows}


def assignment_data(row):
    return {**{key: getattr(row, key) for key in ('id', 'account_id', 'project_id', 'card_id',
        'previous_card_id', 'change_kind', 'request_id', 'changed_by')}, 'changed_at': row.changed_at.isoformat()}


def project_references(session, project_id, warehouse_name, *, lock=False):
    return collect_references(session, ((OilAccount, '用卡账户'),
        (OilAccountAssignment, '油卡关联历史'), (OilCardCustodyEvent, '油卡回收发放记录'),
        (OilEntry, '油卡充值与调整'), (OilOpeningBalance, '油卡期初依据'),
        (OilInvoiceAllocation, '油卡发票分配'), (OilFeeCustom, '用油自定义额'),
        (OilBigCustom, '大表用油额外值')), project_id, warehouse_name, lock=lock)


def fee_facts(session, *, project_id, end_ym):
    from .reporting import fee_facts as read
    return read(session, project_id=project_id, end_ym=end_ym)


def big_oil_amounts(session, *, project_ids, ym):
    from .reporting import big_amounts
    return big_amounts(session, project_ids=project_ids, ym=ym)
