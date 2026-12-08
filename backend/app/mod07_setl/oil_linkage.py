"""大表用油接续身份；保留旧完整金额，不推定额外值或备注。"""
import json

from sqlalchemy import delete, select

from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import to_money
from app.core.references import PROJECT_CREATION_REVIEW, is_project_creation_review
from app.mod01_projects import service as projects
from app.mod09_fee import service as fees
from app.mod13_oilcard import service as oilcards
from .models import AnalysisBigManual, BigOilBinding


def add_initial_binding(session, project_id, *, source_note, enabled_by):
    if status(session, project_id=project_id)['can_enable']:
        session.add(BigOilBinding(project_id=project_id, reviewed_json=PROJECT_CREATION_REVIEW,
            source_note=source_note, enabled_by=enabled_by))


def historical_binding():
    return ~is_project_creation_review(BigOilBinding.reviewed_json)


def remove_initial_binding(session, project_id):
    session.execute(delete(BigOilBinding).where(
        BigOilBinding.project_id == project_id, is_project_creation_review(BigOilBinding.reviewed_json)))


def protect_warehouse_oil(session, project_id, warehouse):
    if warehouse not in _warehouses_with_oil(session, [warehouse]):
        return
    projects.get_project(session, project_id, for_update=True)
    historical = session.scalar(select(historical_binding()).where(BigOilBinding.project_id == project_id))
    if historical is None:
        return
    if historical or oilcards.has_big_custom(session, project_id):
        raise MustReportError('目标仓库有旧大表用油金额，且占位档案已有接续依据或额外金额，请先核对两边用油再扶正。')
    remove_initial_binding(session, project_id)


def _project(session, project_id):
    project = projects.get_project(session, project_id)
    if project is None or project.project_type == 'shell' or not project.warehouse_name:
        raise MustReportError('大表用油请选择有仓库身份的正式项目。')
    return project


def _old_rows(session, project, *, lock=False):
    stmt = select(AnalysisBigManual).where(AnalysisBigManual.warehouse_name == project.warehouse_name).order_by(AnalysisBigManual.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return list(session.scalars(stmt))


def review(session, *, project_id):
    project = _project(session, project_id)
    return [{'id': row.id, 'ym': row.ym, 'warehouse': row.warehouse_name, 'project_id': row.project_id,
        'oil': str(to_money(row.oil)) if row.oil is not None else None}
        for row in _old_rows(session, project)]


def _warehouses_with_oil(session, warehouses):
    return set(session.execute(select(AnalysisBigManual.warehouse_name).distinct().where(
        AnalysisBigManual.warehouse_name.in_(warehouses), AnalysisBigManual.oil.is_not(None))).scalars())


def statuses(session, projects_by_id, fee_states):
    bound = set(session.scalars(select(BigOilBinding.project_id).where(
        BigOilBinding.project_id.in_(projects_by_id))))
    candidates = {pid: project.warehouse_name for pid, project in projects_by_id.items()
                  if pid not in bound and fee_states[pid]['enabled'] and project
                  and project.project_type != 'shell' and project.warehouse_name}
    occupied = _warehouses_with_oil(session, candidates.values()) if candidates else set()
    return {pid: {'enabled': pid in bound, 'can_enable': pid in candidates and candidates[pid] not in occupied}
            for pid in projects_by_id}


def status(session, *, project_id):
    binding = session.execute(select(BigOilBinding).where(BigOilBinding.project_id == project_id)).scalar_one_or_none()
    if binding:
        return {'enabled': True, 'can_enable': False}
    fee_ready = fees.oil_linkage_status(session, project_id=project_id)['enabled']
    project = projects.get_project(session, project_id)
    valid = project is not None and project.project_type != 'shell' and bool(project.warehouse_name)
    can_enable = fee_ready and valid and not _warehouses_with_oil(session, [project.warehouse_name])
    return {'enabled': False, 'can_enable': bool(can_enable)}


def bind(session, *, project_id, reviewed_rows, converted_customs, source_note):
    projects.get_project(session, project_id, for_update=True)
    project = _project(session, project_id)
    if not str(source_note).strip() or not fees.oil_linkage_status(session, project_id=project_id)['enabled']:
        raise MustReportError('请先完成特殊费用用油接续，并提供大表已核对依据。')
    if status(session, project_id=project_id)['enabled']:
        raise MustReportError('此项目大表用油联动已启用，请核对已有接续依据。')
    _old_rows(session, project, lock=True)
    current = review(session, project_id=project_id)
    if current != reviewed_rows:
        raise DataConflictError('旧大表用油依据已变化，请重新核对接续清单。')
    if any(row['project_id'] not in (None, project_id) for row in current):
        raise MustReportError('旧大表仓库与项目归属不一致，请先核对。')
    old_months = [row['ym'] for row in current if row['oil'] is not None]
    if sorted(row.get('ym', '') for row in converted_customs) != sorted(old_months):
        raise MustReportError('请逐月提供已核对的大表额外值及独立备注，不能直接沿用旧完整总额。')
    session.add(BigOilBinding(project_id=project_id, reviewed_json=json.dumps(
        {'rows': current, 'converted_customs': converted_customs}, ensure_ascii=False, sort_keys=True),
        source_note=source_note, enabled_by=current_operator()))
    session.flush()
    return status(session, project_id=project_id)


def apply_rows(session, rows, *, ym):
    bindings = set(session.execute(select(BigOilBinding.project_id)).scalars())
    by_warehouse = projects.warehouse_index(session)
    ids = {by_warehouse[r['warehouse']].id for r in rows if r['warehouse'] in by_warehouse} & bindings
    amounts = oilcards.big_oil_amounts(session, project_ids=ids, ym=ym) if ids else {}
    for row in rows:
        project = by_warehouse.get(row['warehouse'])
        row['oil_linked'] = bool(project and project.id in bindings)
        if row['oil_linked']:
            value = amounts[project.id]
            row['manual']['oil'] = {'value': value, 'from': ''}
            row['carry_n'] = sum(bool(cell['from']) for cell in row['manual'].values())
