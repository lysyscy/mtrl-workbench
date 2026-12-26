"""特殊费用的年度数据、导出取数和费用项维护。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session
from app.mod09_fee.models import FeeItem, FeeManualItem

from app.core.errors import MustReportError

from app.mod01_projects import domain as PJ, service as PS
from app.mod01_projects.models import Project
from app.mod09_fee import domain as D
from app.mod09_fee import repository as R
from app.mod09_fee import oil_linkage as O


def candidates(s: Session) -> list[PJ.Candidate]:
    """项目候选 —— **唯一出口** = `mod01_projects.domain.build_candidates`（§2.7.4：键 = 仓库名 · 显示 = 展示名）。"""
    rows = PS.all_projects(s)
    return PJ.build_candidates(PJ.ordered(list(rows)))


def _resolve(s: Session, state: dict) -> tuple[list, str, Project | None]:
    cands = candidates(s)
    keys = [c.key for c in cands]
    requested = state.get("project")
    project = requested if isinstance(requested, str) and requested in keys else (keys[0] if keys else "")
    return cands, project, R.project_by_key(s, project)


def build_export_data(s: Session, *, end_ym: str, project: str) -> dict:
    """逐月台账的费用矩阵；指定项目精确取数，不回退其他项目。"""
    if not D.parse_ym(end_ym):
        raise MustReportError('请选择有效的台账截止月')
    key = str(project or '').strip()
    pj = R.project_by_key(s, key)
    if pj is None:
        raise MustReportError('导出费用的项目不在档案里，请重新选择')
    items, inv = R.year_facts(s, year=end_ym[:4], project_id=pj.id, warehouse=key)
    items = O.effective_items(s, project_id=pj.id, end_ym=end_ym, items=items)
    return {'ym': end_ym, 'project': key,
            **D.export_rows(end_ym=end_ym, project_key=key, items=items, inv_rows=inv)}


def build_year_data(s: Session, *, year: str, project: str) -> dict:
    if len(year) != 4 or not year.isascii() or not year.isdigit() or not 1 <= int(year) <= 9999:
        raise ValueError("年份请写成 YYYY")
    cands, key, pj = _resolve(s, {"project": project})
    items, inv = R.year_facts(s, year=year, project_id=pj.id if pj else None, warehouse=key)
    if pj:
        items = O.effective_items(s, project_id=pj.id, end_ym=f'{year}-12', items=items)
    indexes: dict[str, int] = {}
    records = []
    for item in items:
        ym = item["ym"]
        if not item.get('manual', True) or not ym.startswith(f"{year}-") or not D.parse_ym(ym):
            continue
        index = indexes.get(ym, 0)
        records.append({"ym": ym, "id": item["id"], "index": index,
                        "item": item["name"], "amount": item["amount"]})
        indexes[ym] = index + 1
    result = D.annual_rows(year=year, project_key=key, items=items, inv_rows=inv)
    binding = O.status(s, project_id=pj.id) if pj else {'enabled': False, 'fee_item_id': None}
    definitions = [] if pj is None else list(s.execute(select(FeeItem).where(FeeItem.project_id == pj.id, FeeItem.deleted.is_(False)).order_by(FeeItem.id)).scalars())
    by_name = {row['business_key']: row for row in result["rows"]}
    for item in definitions:
        if binding['enabled'] and item.id == binding['fee_item_id']:
            continue
        identity = f'fee:{item.id}'
        if identity not in by_name:
            row = {"item": item.name, 'business_key': identity, "manual": True, "prior": None, "months": [None] * 12, "periods": [], "total": D.ZERO}
            result["rows"].append(row)
            by_name[identity] = row
        by_name[identity]["item_id"] = item.id
    if binding['enabled'] and O.OIL_KEY not in by_name:
        result['rows'].append({'item': O.OIL_NAME, 'business_key': O.OIL_KEY, 'manual': False,
            'prior': None, 'months': [None] * 12, 'periods': [], 'total': D.ZERO})
    return {"year": year, "project": key,
            "project_display": next((c.display for c in cands if c.key == key), key),
            "records": records, "auto_name": D.AUTO_NAME, "can_edit": pj is not None, **result}


def _flash(kind: str, message: str) -> dict:
    return {"kind": kind, "message": message}


__all__ = ["build_export_data", "build_year_data", "create_item", "item_action",
           "project_by_key", "project_references"]


def project_by_key(session, key):
    """⭐ 包间出口：按 key 取项目档案行（取不到 ⇒ `None`）。"""
    return R.project_by_key(session, key)


def create_item(s: Session, *, project_key: str, name: str) -> dict:
    pj = R.project_by_key(s, project_key)
    if pj is not None:
        pj = PS.get_project(s, pj.id, for_update=True)
    name = name.strip()
    if pj is None or not name or name in (D.AUTO_NAME, O.OIL_NAME) or len(name) > 128:
        return _flash("err", "请选择项目并填写有效的费用项名称")
    if s.execute(select(FeeItem.id).where(FeeItem.project_id == pj.id, FeeItem.name == name, FeeItem.deleted.is_(False))).scalar_one_or_none() is not None:
        return _flash("err", "费用项名称已存在")
    item = FeeItem(project_id=pj.id, name=name)
    s.add(item)
    s.flush()
    return {**_flash("ok", "已增加费用项"), "row_id": item.id}


def item_action(s: Session, *, project_key: str, item_id: int, action: str, value: str = "", ym: str = "") -> dict:
    pj = R.project_by_key(s, project_key)
    if pj is not None:
        pj = PS.get_project(s, pj.id, for_update=True)
    item = s.execute(select(FeeItem).where(FeeItem.id == item_id).with_for_update()).scalar_one_or_none()
    if pj is None or item is None or item.deleted or item.project_id != pj.id:
        return _flash("err", "费用项已不存在或不属于当前项目")
    if O.is_bound(s, item.id):
        return _flash('err', O.READONLY_MESSAGE)
    if action == "rename":
        name = value.strip()
        if not name or name in (D.AUTO_NAME, O.OIL_NAME) or len(name) > 128:
            return _flash("err", "请填写有效的费用项名称")
        other = s.execute(select(FeeItem.id).where(FeeItem.project_id == pj.id, FeeItem.name == name, FeeItem.id != item.id, FeeItem.deleted.is_(False))).scalar_one_or_none()
        if other is not None:
            return _flash("err", "费用项名称已存在")
        item.name = name
        s.flush()
        return _flash("ok", "费用项名称已修改")
    if action == "amount":
        if not D.parse_ym(ym):
            return _flash("err", "请选择有效的核算月份")
        if not value.strip():
            row = s.execute(select(FeeManualItem).where(FeeManualItem.fee_item_id == item.id, FeeManualItem.ym == ym)).scalar_one_or_none()
            if row is not None:
                s.delete(row)
                s.flush()
            return _flash("ok", "月度金额已清空")
        problem = D.amount_problem(value)
        if problem:
            return _flash("err", problem)
        row = s.execute(select(FeeManualItem).where(FeeManualItem.fee_item_id == item.id, FeeManualItem.ym == ym)).scalar_one_or_none()
        if row is None:
            row = FeeManualItem(fee_item_id=item.id, project_id=pj.id, item_name=item.name, ym=ym, amount=D.parse_amount(value))
            s.add(row)
        else:
            row.amount = D.parse_amount(value)
        s.flush()
        return {**_flash("ok", "月度金额已保存"), "row_id": row.id}
    if action == "delete":
        item.deleted = True
        s.flush()
        return _flash("ok", "费用项及其月度记录已删除")
    return _flash("err", "不支持的操作")


def project_references(session, project_id, warehouse, *, lock=False):
    """项目安全删除的只读关联明细；包括停用、撤销及恢复记录。"""
    from app.core.references import project_references as read
    from .models import FeeItem, FeeManualItem, FeeOilBinding, LegacyFeeManualItem

    return read(session, ((FeeItem, '特殊费用项'), (FeeManualItem, '特殊费用'),
        (FeeOilBinding, '用油接续依据'), (LegacyFeeManualItem, '特殊费用原始记录')),
        project_id, warehouse, lock=lock, filters={FeeOilBinding: O.historical_binding()})


def add_initial_oil_binding(session, project_id, *, source_note, enabled_by):
    O.add_initial_binding(session, project_id, source_note=source_note, enabled_by=enabled_by)


def remove_initial_oil_binding(session, project_id):
    O.remove_initial_binding(session, project_id)


def oil_linkage_statuses(session, project_ids):
    from .oil_linkage import statuses
    return statuses(session, project_ids)


def oil_linkage_status(session, *, project_id):
    return O.status(session, project_id=project_id)


def bind_oil_linkage(session, **values):
    """旧费用证据的绑定步骤；完整启用由油卡接续编排持有。"""
    return O.bind(session, **values)
