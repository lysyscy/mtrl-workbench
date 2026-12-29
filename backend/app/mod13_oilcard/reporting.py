"""用油报表的项目/月事实；期初不摊为发生额，开票不冲减充值。"""
from calendar import monthrange
from datetime import date
import re
from uuid import uuid4

from sqlalchemy import func, select, tuple_

from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO, sum_money
from app.mod01_projects import service as projects
from .models import OilEntry, OilFeeCustom, OilBigCustom, OilOpeningBalance
from .tx import lock_domain, parse_amount


def month_bounds(ym):
    if not isinstance(ym, str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', ym) or ym[:4] == '0000':
        raise MustReportError('请选择有效的核算月份。')
    year, month = map(int, ym.split('-'))
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def fee_facts(session, *, project_id, end_ym):
    """截至月的独立月度事实；所有费用页面/导出共用，不汇入期初。"""
    _, end = month_bounds(end_ym)
    amounts = {}
    for row in session.scalars(select(OilEntry).where(OilEntry.project_id == project_id,
            OilEntry.entry_date <= end, OilEntry.deleted.is_(False)).order_by(OilEntry.id)):
        ym = row.entry_date.strftime('%Y-%m')
        amounts.setdefault(ym, []).append(row.amount)
    customs = {row.ym: row for row in session.scalars(select(OilFeeCustom).where(
        OilFeeCustom.project_id == project_id, OilFeeCustom.ym <= end_ym))}
    return [{'ym': ym, 'recharge': sum_money(amounts.get(ym, [])),
        'custom': customs[ym].amount if ym in customs else None,
        'remark': customs[ym].remark if ym in customs else '',
        'amount': sum_money([*amounts.get(ym, []), customs[ym].amount or ZERO] if ym in customs else amounts[ym])}
        for ym in sorted(amounts.keys() | customs.keys())]


def fee_custom_data(row):
    return {'project_id': row.project_id, 'ym': row.ym,
        'custom_amount': str(row.amount) if row.amount is not None else None,
        'remark': row.remark, 'version': row.version}


def _fee_month(project_id, ym, recharge, row, state):
    return {**(fee_custom_data(row) if row else {'project_id': project_id, 'ym': ym,
        'custom_amount': None, 'remark': '', 'version': None}),
        'enabled': state['enabled'], 'can_enable': state['can_enable'], 'recharge_amount': str(recharge),
        'fee_amount': str(sum_money([recharge, (row.amount or ZERO) if row else ZERO]))}


def save_fee_custom(session, *, project_id, ym, amount, remark, version):
    month_bounds(ym)
    lock_domain(session)
    project = projects.get_project(session, project_id, for_update=True)
    if project is None or project.project_type == 'shell':
        raise MustReportError('请选择项目档案中的正式项目。')
    from app.mod09_fee import service as fees
    if not fees.oil_linkage_status(session, project_id=project_id)['enabled']:
        raise MustReportError('此项目用油尚未接续核对，自定义额暂不能保存。')
    row = session.scalar(select(OilFeeCustom).where(OilFeeCustom.project_id == project_id,
        OilFeeCustom.ym == ym).with_for_update().execution_options(populate_existing=True))
    if (row.version if row else None) != version:
        raise DataConflictError('这个项目的当月自定义额已变化，请重读核对后处理保留输入。')
    value = parse_amount(amount) if amount is not None and amount.strip() else None
    if row is not None and (row.amount, row.remark) == (value, remark):
        return row
    if row is None:
        row = OilFeeCustom(project_id=project_id, ym=ym)
        session.add(row)
    row.amount, row.remark = value, remark
    row.version, row.updated_by = str(uuid4()), current_operator()
    session.flush()
    return row


def _monthly_amounts(session, project_ids, ym):
    start, end = month_bounds(ym)
    entries = {pid: (total, monthly or ZERO) for pid, total, monthly in session.execute(
        select(OilEntry.project_id, func.sum(OilEntry.amount),
               func.sum(OilEntry.amount).filter(OilEntry.entry_date >= start))
        .where(OilEntry.project_id.in_(project_ids), OilEntry.entry_date <= end, OilEntry.deleted.is_(False))
        .group_by(OilEntry.project_id))}
    openings = dict(session.execute(select(OilOpeningBalance.project_id, func.sum(OilOpeningBalance.amount))
        .where(OilOpeningBalance.project_id.in_(project_ids), OilOpeningBalance.confirmed.is_(True),
               OilOpeningBalance.cutoff_ym <= ym).group_by(OilOpeningBalance.project_id)).all())
    customs = dict(session.execute(select(OilFeeCustom.project_id, func.sum(OilFeeCustom.amount))
        .where(OilFeeCustom.project_id.in_(project_ids), OilFeeCustom.ym <= ym)
        .group_by(OilFeeCustom.project_id)).all())
    latest = select(OilBigCustom.project_id, func.max(OilBigCustom.ym)).where(
        OilBigCustom.project_id.in_(project_ids), OilBigCustom.ym <= ym).group_by(OilBigCustom.project_id)
    sources = {row.project_id: row for row in session.scalars(select(OilBigCustom).where(
        tuple_(OilBigCustom.project_id, OilBigCustom.ym).in_(latest)))}
    return {pid: (sum_money([entries.get(pid, (ZERO, ZERO))[0], openings.get(pid, ZERO)]),
                  customs.get(pid) or ZERO, sources.get(pid), entries.get(pid, (ZERO, ZERO))[1])
            for pid in project_ids}


def _big_source(session, *, project_id, ym):
    return session.scalar(select(OilBigCustom).where(OilBigCustom.project_id == project_id,
        OilBigCustom.ym <= ym).order_by(OilBigCustom.ym.desc()).limit(1))


def _big_month(ym, recharge, custom, source, state):
    own = source if source is not None and source.ym == ym else None
    return {**state,
        'recharge_amount': str(recharge), 'fee_custom_amount': str(custom),
        'own_amount': str(own.amount) if own else None, 'version': own.version if own else None,
        'extra_amount': str(source.amount) if source else None, 'remark': source.remark if source else '',
        'source_ym': source.ym if source else None, 'source_version': source.version if source else None,
        'amount': str(sum_money([recharge, custom, source.amount if source else ZERO]))}


def big_amounts(session, *, project_ids, ym):
    return {pid: sum_money([recharge, custom, source.amount if source else ZERO])
            for pid, (recharge, custom, source, _) in _monthly_amounts(session, project_ids, ym).items()}


def big_amount(session, *, project_id, ym):
    return big_amounts(session, project_ids=[project_id], ym=ym)[project_id]


def fee_month(session, *, project_id, ym):
    from app.mod09_fee import service as fees
    start, end = month_bounds(ym)
    recharge = session.scalar(select(func.sum(OilEntry.amount)).where(OilEntry.project_id == project_id,
        OilEntry.entry_date.between(start, end), OilEntry.deleted.is_(False))) or ZERO
    row = session.scalar(select(OilFeeCustom).where(OilFeeCustom.project_id == project_id, OilFeeCustom.ym == ym))
    return _fee_month(project_id, ym, recharge, row, fees.oil_linkage_status(session, project_id=project_id))


def linkage_rows(session, projects_by_id, ym):
    from app.mod07_setl import service as big
    from app.mod09_fee import service as fees

    amounts = _monthly_amounts(session, projects_by_id, ym)
    current = {row.project_id: row for row in session.scalars(select(OilFeeCustom).where(
        OilFeeCustom.project_id.in_(projects_by_id), OilFeeCustom.ym == ym))}
    fee_states = fees.oil_linkage_statuses(session, projects_by_id)
    big_states = big.big_oil_statuses(session, projects_by_id, fee_states)
    rows = []
    for pid, (recharge, custom, source, monthly) in amounts.items():
        fee = _fee_month(pid, ym, monthly, current.get(pid), fee_states[pid])
        rows.append({**fee, 'big': _big_month(ym, recharge, custom, source, big_states[pid])})
    return rows


def linkage_month(session, *, project_id, ym):
    return linkage_rows(session, {project_id: projects.get_project(session, project_id)}, ym)[0]


def big_month(session, *, project_id, ym):
    from app.mod07_setl import service as big
    recharge, custom, source, _ = _monthly_amounts(session, [project_id], ym)[project_id]
    return _big_month(ym, recharge, custom, source, big.big_oil_status(session, project_id=project_id))


def save_big_custom(session, *, project_id, ym, amount, remark, version, source_ym, source_version):
    month_bounds(ym)
    lock_domain(session)
    project = projects.get_project(session, project_id, for_update=True)
    from app.mod07_setl import service as big
    if project is None or not big.big_oil_status(session, project_id=project_id)['enabled']:
        raise MustReportError('此项目大表用油尚未接续核对，额外值暂不能保存。')
    own = session.scalar(select(OilBigCustom).where(OilBigCustom.project_id == project_id,
        OilBigCustom.ym == ym).with_for_update().execution_options(populate_existing=True))
    source = _big_source(session, project_id=project_id, ym=ym)
    if (own.version if own else None) != version or (source.ym if source else None, source.version if source else None) != (source_ym, source_version):
        raise DataConflictError('这个项目的大表额外值或沿用来源已变化，请重读核对后处理保留输入。')
    if amount is None or not amount.strip():
        if own is not None:
            session.delete(own)
            session.flush()
        return
    value = parse_amount(amount)
    if own is not None and (own.amount, own.remark) == (value, remark):
        return
    if own is None:
        own = OilBigCustom(project_id=project_id, ym=ym)
        session.add(own)
    own.amount, own.remark, own.version, own.updated_by = value, remark, str(uuid4()), current_operator()
    session.flush()


def stage_big_custom(session, *, project_id, ym, amount, remark):
    """首次接续只接收明确核对的额外值；不从旧总额或通用备注推导。"""
    if amount is None or not amount.strip():
        raise MustReportError('大表旧值接续必须明确额外金额，允许填0。')
    current = big_month(session, project_id=project_id, ym=ym)
    if current['version'] is not None:
        raise MustReportError('此月份已有大表额外值，请先核对，不能覆盖接续。')
    save_big_custom(session, project_id=project_id, ym=ym, amount=amount, remark=remark,
        version=None, source_ym=current['source_ym'], source_version=current['source_version'])
