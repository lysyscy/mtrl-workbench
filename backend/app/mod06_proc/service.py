"""`MOD-06` 过程资料页的数据组装（筛选状态 → 表①② ／ 差异表）。

⚠️ **本层不写判定**：一切归集 / 合计 / 分段都调 `domain` 的出口。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.query import query_one

from app.mod06_proc import domain as D
from app.mod06_proc.company_rental import load_company_rental_projection
from app.mod06_proc.repository import load_batches


# ⭐ **包间出口**（`TAIL-195` 批 2c）：下面四个 `load_*` 是**跨包取数**的口 ——
#    计划 §2.3：「包间只经 `service` 调用，**不得跨包直查对方表**」⇒ 别的包（真例 = `report_export`
#    的 `export_proc`）要取这些行，**经本模块**取，⛔ 别去 `import app.mod06_proc.repository`。
#    守卫 = `backend/tests/test_layering.py` **规则 D**。
# ⚠️⚠️ **必须写成函数、且每次经 `repository` 模块取** —— ⛔ 别写成模块级别名（`load_inv_rows = R.load_inv_rows`）：
#    那会在导入时把函数对象**绑死**，测试里 `monkeypatch.setattr(mod06_proc.repository, "load_inv_rows", …)`
#    就**再也打不着**（2026-09-30 实测：12 条判据当场红，症状是 `session=None` 一路传到真的查询里）。
def inspect_notice_links(session: Session, owners: dict[int, int]):
    from app.mod06_proc import workbench

    return workbench.inspect_notice_links(session, owners)


def cleanup_notice_links(session: Session, links):
    from app.mod06_proc import workbench

    workbench.cleanup_notice_links(session, links)


def load_inv_rows(session, **kw):
    """⭐ 包间出口：库存单据行（`ACC-RPT-EXP-001` 表体的来源）。"""
    from app.mod06_proc import repository as R

    return R.load_inv_rows(session, **kw)


def load_mech(session, **kw):
    """包间出口：导入和手录共用的有效机械值。"""
    from app.mod06_proc import repository as R

    return R.load_mech(session, **kw)


def load_history(session, **kw):
    """⭐ 包间出口：历史段行。"""
    from app.mod06_proc import repository as R

    return R.load_history(session, **kw)


def load_cutoffs(session):
    """包间与页面共用：一次读取全部项目的材料截止月，保留repository可替换性。"""
    from app.mod06_proc import repository as R

    return R.load_cutoffs(session)


def _many(p: dict, name: str) -> list[str]:
    """同名多值参数 → 去空去重的 `list`（`flatten_query` 对多值给 `list`、单值给 `str`）。"""
    v = p.get(name, [])
    vals = list(v) if isinstance(v, (list, tuple)) else [v]
    out: list[str] = []
    for item in vals:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def parse_state(params: dict | None = None) -> dict:
    """筛选状态：**项目（单选 · 键 = 仓库名）＋ 表签 ＋ 导出展开区状态**。

    ⚠️ 筛选栏**不设只读年月框**（001-03）：核算月只作**表内列**。
    ⚠️ 导出展开区的「选过项目没有」由 `expopen` 令牌声明 —— 见 `D.export_selection` 的说明。
    """
    p = params or {}

    expset = query_one(p, "expset")
    exp_pjs = _many(p, "exppj")
    return {
        "warehouse": query_one(p, "pj"),
        "tab": D.tab_of(query_one(p, "tab")),
        "exp_open": query_one(p, "expopen") != "",
        "exp_set": expset,
        "exp_selected": exp_pjs,
        "exp_touched": query_one(p, "expopen") != "" or expset != "" or bool(exp_pjs),
    }


def projects_of(inv_rows: list[dict], history_rows: list[dict]) -> list[str]:
    """报表候选为库存、有效历史和机械值中已有数据的项目。"""
    out = {str(r.get("warehouse") or "") for r in inv_rows if r.get("warehouse")}
    out |= {str(r.get("warehouse") or "") for r in history_rows if r.get("warehouse")}
    return sorted(out)


def displays_by_key(s: Session) -> dict[str, str]:
    """**键（仓库名）→ 展示名**（§2.7.4）—— 唯一出口 = `mod01_projects.domain.build_candidates`
    （⛔ 不在这里另立一套"从档案里取展示名"）。

    ⭐ 用途：导出成品的**标题与文件名**一律用**展示名**（用户 2026-09-18 裁），
       且**页面清单预览**与**真实产物**必须同名（`ACC-RPT-EXP-001/001-01`）⇒ 两边共用本函数。
    """
    from app.mod01_projects import domain as PJ, service as PS

    return {c.key: c.display
            for c in PJ.build_candidates(PS.all_projects(s))}


def _by_warehouse(rows: list[dict]) -> dict[str, list[dict]]:
    """请求内分桶，保留原行序及仓库键的既有转换口径。"""
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(str(row.get("warehouse") or ""), []).append(row)
    return out


def _load_report_data(s: Session) -> dict:
    """一次读取有效来源与材料截止月；导入候选和机械导入截止不参与报表资格。

    报表装配只取机械 6 列原值（`domain.mech_by_month`），既不读 `sources` 也不读
    `effective_signature` ⇒ 这里要 `with_sources=False`，别让整包来源副本白做一遍。
    """
    inv, manual, history = load_inv_rows(s), load_mech(s, with_sources=False), load_history(s)
    company_rental = load_company_rental_projection(s)
    return {"inv": _by_warehouse(inv), "manual": _by_warehouse(manual), "history": _by_warehouse(history),
            "company_rental": company_rental, "cutoffs": load_cutoffs(s),
            "projects": sorted(set(projects_of(inv, history + manual)) | company_rental.amounts.keys())}


def _matrix_for(data: dict, warehouse: str) -> dict:
    """同一来源快照组装一个仓库的原始/调整矩阵与汇总，金额规则仍归domain。"""
    cutoff = data["cutoffs"].get(warehouse) or ""
    inv = data["inv"].get(warehouse, [])
    manual = data["manual"].get(warehouse, [])
    history = data["history"].get(warehouse, [])
    tables = D.build_matrix_pair(inv_rows=inv, manual_rows=manual, history_rows=history,
                                 warehouse=warehouse, cutoff_ym=cutoff, company_rental=data["company_rental"])
    diffs = D.diff_rows(inv, warehouse=warehouse)
    totals = {name: D.column_totals(rows) for name, rows in tables.items()}
    return {**tables, "cutoff_ym": cutoff, "diffs": diffs, "diff_totals": D.diff_totals(diffs),
            "totals": totals, "segments": {name: D.segments_from_totals(values) for name, values in totals.items()}}


def build_page_data(s: Session, state: dict | None = None) -> dict:
    st = dict(state or parse_state())
    data = _load_report_data(s)
    projects = data["projects"]
    warehouse = st["warehouse"] if st["warehouse"] in projects else (projects[0] if projects else "")
    matrix = _matrix_for(data, warehouse)
    raw, adjusted = matrix["raw"], matrix["adjusted"]
    diffs = matrix["diffs"]
    rows = adjusted if st["tab"] == D.TAB_ADJUSTED else raw
    table_name = "adjusted" if st["tab"] == D.TAB_ADJUSTED else "raw"
    return {
        "state": {**st, "warehouse": warehouse},
        "projects": projects,
        "warehouse": warehouse,
        "rows_raw": raw,
        "rows_adjusted": adjusted,
        "rows": raw if st["tab"] == D.TAB_RAW else (None if st["tab"] == D.TAB_DIFF else adjusted),
        "totals": matrix["totals"][table_name] if st["tab"] in (D.TAB_RAW, D.TAB_ADJUSTED) else {},
        "segments": matrix["segments"][table_name] if st["tab"] in (D.TAB_RAW, D.TAB_ADJUSTED) else (),
        "grand_total": D.grand_total(rows) if st["tab"] in (D.TAB_RAW, D.TAB_ADJUSTED) else None,
        "diffs": diffs,
        "diff_totals": matrix["diff_totals"],
        # 既有历史材料按截止月分段，只读展示
        "cutoff_ym": matrix["cutoff_ym"],
        "history_batches": load_batches(s),
        # 机械手录：**已手录的月份**（录入口要显示「录过哪几个月」，2026-09-17）
        "mech_months": sorted(D.mech_by_month(data["manual"].get(warehouse, []), warehouse=warehouse)),
        "can_edit_history": False,
        "export": _export_data(st, projects=projects, warehouse=warehouse,
                               displays=displays_by_key(s)),
    }


def build_matrices(s: Session, *, warehouses=None) -> dict:
    """壳与导出共用有效报表矩阵；可只组装所选仓库，候选仍为完整有数据项目。"""
    data = _load_report_data(s)
    projects = data["projects"]
    selected = projects if warehouses is None else [key for key in dict.fromkeys(warehouses) if key in projects]
    matrices = {warehouse: _matrix_for(data, warehouse) for warehouse in selected}
    return {"projects": projects, "matrices": matrices}


def _export_data(state: dict, *, projects: list[str], warehouse: str,
                 displays: dict[str, str] | None = None) -> dict:
    """导出展开区的状态 ＋ 清单（§7.1 · `ACC-RPT-EXP-001`）。

    - **默认选中本页当前项目**（001-02）—— 只认「展开区没被提交过」这一次；
    - 全选 / 清空（`expset`）优先于逐项勾选；
    - ⚠️ 只认**真候选**（URL 里塞进来的陌生项目一律丢弃 ⇒ 不导出不存在的东西）；
    - 年月取**北京时间当月**（§7.1「文件名含日期」）；
    - ⭐ **清单里的文件名用「展示名」**（用户 2026-09-18 裁）——与真实产物同名（001-01）；
      取不到展示名（该项目还没建档）时回落成键，真实导出那一步会**拒做并给中文原因**。
    """
    from app.core.timing import today_cn, ym_of

    disp = dict(displays or {})
    set_kind = str(state.get("exp_set") or "")
    if set_kind == "all":
        selected = list(projects)
    elif set_kind == "none":
        selected = []
    else:
        selected = D.export_selection(
            warehouse, state.get("exp_selected"), touched=bool(state.get("exp_touched"))
        )
    selected = [p for p in selected if p in projects]
    ym = ym_of(today_cn())
    return {
        **D.export_manifest([disp.get(p) or p for p in selected], tab=state.get("tab"), ym=ym),
        "projects": projects,
        "selected": selected,
        "open": bool(state.get("exp_open")),
    }


__all__ = ["inspect_notice_links", "cleanup_notice_links", "project_references", "parse_state", "build_page_data", "build_matrices", "projects_of", "displays_by_key"]


def project_references(session, project_id, warehouse, *, lock=False):
    """项目安全删除的只读关联明细；包括停用、撤销及恢复记录。"""
    from app.core.references import project_references as read
    from .models import ProcCompanyRentalHistory, ProcMechMatchRule, ProcMechManual, ProcMaterialManual, ProcHistoryBatch, ProcHistorySnapshot, ProcCutoff, ProcMechImportChange
    from .workbench_models import MechanicalMonthOffset, MechanicalNoticeMatch

    return read(session, (
        (ProcCompanyRentalHistory, '工程公司内租历史'),
        (ProcMechMatchRule, '机械匹配规则'),
        (ProcMechManual, '机械手录'),
        (ProcMaterialManual, '过程资料历史材料手录'),
        (ProcHistoryBatch, '过程资料历史批次'),
        (ProcHistorySnapshot, '过程资料历史快照'),
        (ProcCutoff, '过程资料截止月'),
        (ProcMechImportChange, '机械导入恢复记录'),
        (MechanicalNoticeMatch, '机械通知书对平'),
        (MechanicalMonthOffset, '机械跨月抵消'),
    ), project_id, warehouse, lock=lock)
