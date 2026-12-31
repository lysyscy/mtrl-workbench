"""项目档案 / 字段留痕 仓储（`MOD-01`）。

依据：§2.3.1（命名与修改约束）· §2.7.2（归档不变式）· §2.7.3（`ord`）· §9.3（留痕范围）· 决策 5（占位名）。
⚠️ 落库走 ORM；schema 变更唯一入口 = 迁移。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.errors import DataIntegrityError, MustReportError
from app.mod01_projects.domain import (
    StatusChange,
    apply_status_change,
    can_create_small,
    ordered,
    reorder,
)
from app.mod01_projects.models import (
    PLACEHOLDER_PREFIX,
    STATUS_ACTIVE,
    STATUS_ARCHIVED,
    TYPE_SHELL,
    TYPE_SMALL,
    Project,
    ProjectFieldLog,
    ProjectWarehouseAlias,
)


def list_projects(session: Session, *, status: str | None = None, keyword: str = "") -> list[Project]:
    """按筛选取档案；**默认只筛「在建」**（§2.7）。返回顺序 = 自定义排序（归档后置 > `ord` > 原序）。"""
    stmt = select(Project)
    if status in (STATUS_ACTIVE, STATUS_ARCHIVED):
        stmt = stmt.where(Project.status == status)
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        stmt = stmt.where(
            Project.name_full.like(like)
            | Project.warehouse_name.like(like)
            | Project.disp.like(like)
        )
    return ordered(list(session.execute(stmt).scalars().all()))


def all_projects(session: Session) -> list[Project]:
    return list(session.execute(select(Project)).scalars().all())


def display_index(session: Session, ids=None):
    stmt = select(Project.id, Project.disp, Project.warehouse_name, Project.name_full)
    if ids is not None:
        if not ids:
            return {}
        stmt = stmt.where(Project.id.in_(ids))
    return {row.id: row for row in session.execute(stmt)}


def warehouse_index(session: Session) -> dict[str, Project]:
    """仓库名→档案行；批量翻译仓库名/id共用，空仓库不入索引。"""
    return {str(p.warehouse_name): p for p in all_projects(session) if p.warehouse_name}


def list_warehouse_aliases(
    session: Session, *, project_id: int | None = None
) -> list[ProjectWarehouseAlias]:
    """附属仓库绑定列表（按 id 升序）。"""
    stmt = select(ProjectWarehouseAlias).order_by(ProjectWarehouseAlias.id)
    if project_id is not None:
        stmt = stmt.where(ProjectWarehouseAlias.project_id == project_id)
    return list(session.execute(stmt).scalars().all())


def aliases_by_project_id(session: Session) -> dict[int, list[str]]:
    """`project_id → [附属仓库名, ...]`（去重保序）。"""
    out: dict[int, list[str]] = {}
    for row in list_warehouse_aliases(session):
        wh = str(row.warehouse_name or "").strip()
        if not wh:
            continue
        bucket = out.setdefault(row.project_id, [])
        if wh not in bucket:
            bucket.append(wh)
    return out


def warehouse_alias_map(session: Session) -> dict[str, str]:
    """附属仓库名 → 所属主仓库名（全站合账归并的唯一真源出口）。"""
    get_bind = getattr(session, "get_bind", None)
    bind = get_bind() if callable(get_bind) else None
    if bind is not None and getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
        rows = session.execute(
            select(ProjectWarehouseAlias.warehouse_name, Project.warehouse_name)
            .join(Project, Project.id == ProjectWarehouseAlias.project_id)
            .where(Project.warehouse_name.is_not(None), Project.warehouse_name != "")
            .order_by(ProjectWarehouseAlias.id)
        ).all()
        return {str(alias_wh): str(primary_wh) for alias_wh, primary_wh in rows if alias_wh and primary_wh}
    aliases = list_warehouse_aliases(session)
    if not aliases:
        return {}
    primary_by_id = {
        p.id: str(p.warehouse_name)
        for p in all_projects(session)
        if p.warehouse_name
    }
    return {
        str(a.warehouse_name): primary_by_id[a.project_id]
        for a in aliases
        if a.warehouse_name and a.project_id in primary_by_id
    }


def occupied_warehouses(session: Session, *, projects: list[Project] | None = None) -> set[str]:
    """已占用的物理仓库名，含附属仓库，排除无仓库的壳。"""
    rows = all_projects(session) if projects is None else projects
    return {
        clean for p in rows if (clean := str(getattr(p, "warehouse_name", "") or "").strip())
    } | {clean for wh in warehouse_alias_map(session) if (clean := str(wh or "").strip())}


def warehouse_group(session: Session, primary_warehouse: str) -> tuple[str, ...]:
    """某主仓库名对应的完整物理仓库集合（主仓库在前，附属仓库按绑定序在后）。"""
    primary = str(primary_warehouse or "").strip()
    if not primary:
        return ()
    aliases = [wh for wh, target in warehouse_alias_map(session).items() if target == primary]
    return (primary, *aliases)


def _lock_warehouse_name(session: Session, warehouse_name: str) -> None:
    """对目标仓库名加事务级非阻塞咨询锁，防止跨表并发（project / project_warehouse_alias）突破全局唯一。"""
    wh = str(warehouse_name or "").strip()
    if not wh:
        return
    get_bind = getattr(session, "get_bind", None)
    if not callable(get_bind):
        return
    bind = get_bind()
    if bind is None or getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    acquired = session.execute(
        text("SELECT pg_try_advisory_xact_lock(401, hashtext(:wh))"),
        {"wh": wh},
    ).scalar()
    if not acquired:
        raise MustReportError(f"仓库「{wh}」正在被其他操作处理，请稍后刷新重试。")


def _claim_warehouse_name(
    session: Session,
    warehouse_name: str,
    *,
    action: Literal["alias", "create", "promote"],
    owner_project_id: int | None = None,
) -> tuple[str, list[ProjectWarehouseAlias]]:
    wh = str(warehouse_name or "").strip()
    _lock_warehouse_name(session, wh)
    projects = all_projects(session)
    for other in projects:
        if not wh or str(other.warehouse_name or "").strip() != wh:
            continue
        label = other.disp or other.warehouse_name or other.name_full or f"#{other.id}"
        if action == "alias":
            raise MustReportError(f"「{wh}」已是项目「{label}」的主仓库，不能绑定为附属仓库。")
        reason = "不能重复建档" if action == "create" else "不能用于扶正"
        raise MustReportError(f"仓库「{wh}」已是项目「{label}」的主仓库，{reason}。")

    aliases = list_warehouse_aliases(session)
    for row in aliases:
        if str(row.warehouse_name or "").strip() != wh:
            continue
        if action != "alias":
            reason = "不能单独建档" if action == "create" else "不能用于扶正"
            raise MustReportError(f"仓库「{wh}」已作为附属仓库绑定到其他项目，{reason}。")
        if row.project_id == owner_project_id:
            raise MustReportError(f"「{wh}」已绑定为该项目的附属仓库。")
        owner = next((p for p in projects if p.id == row.project_id), None)
        label = (owner.disp or owner.warehouse_name or owner.name_full) if owner else f"#{row.project_id}"
        raise MustReportError(f"「{wh}」已绑定到项目「{label}」，不能重复绑定。")
    return wh, aliases


def _trail_note(action: str, wh: str, clean_note: str, *, limit: int = 255) -> str:
    msg = f"{action}「{wh}」" + (f"：{clean_note}" if clean_note else "")
    return msg if len(msg) <= limit else msg[: limit - 1] + "…"


def bind_warehouse_alias(
    session: Session,
    project: Project,
    warehouse_name: str,
    *,
    note: str = "",
    changed_by: str = "",
) -> ProjectWarehouseAlias:
    """将物理仓库名绑定为项目的附属仓库，并写入字段留痕。"""
    if project.project_type == TYPE_SHELL or not project.warehouse_name:
        raise MustReportError("小微壳没有主仓库，不能绑定附属仓库。")
    if project.is_placeholder:
        raise MustReportError("占位项目还没有真实主仓库，请先扶正主仓库后再绑定附属仓库。")
    wh = str(warehouse_name or "").strip()
    if not wh:
        raise MustReportError("请填写要绑定的附属仓库名。")
    if len(wh) > 255:
        raise MustReportError("附属仓库名不能超过 255 个字符。")
    if wh.startswith(PLACEHOLDER_PREFIX):
        raise MustReportError(f"占位名（{PLACEHOLDER_PREFIX}N）不能作为附属仓库绑定。")
    clean_note = str(note or "").strip()
    if len(clean_note) > 255:
        raise MustReportError("备注不能超过 255 个字符。")
    if wh == str(project.warehouse_name):
        raise MustReportError(f"「{wh}」已是该项目的主仓库，无需重复绑定。")

    wh, existing_aliases = _claim_warehouse_name(
        session, wh, action="alias", owner_project_id=project.id
    )
    before = [str(row.warehouse_name) for row in existing_aliases if row.project_id == project.id]
    alias = ProjectWarehouseAlias(
        project_id=project.id,
        warehouse_name=wh,
        note=clean_note,
        created_by=changed_by or "",
        created_at=datetime.now(),
    )
    session.add(alias)
    session.flush()
    after = [*before, wh]
    log_field(
        session,
        project,
        field="warehouse_alias",
        old_value="、".join(before),
        new_value="、".join(after),
        changed_by=changed_by,
        note=_trail_note("绑定附属仓库", wh, clean_note),
    )
    session.flush()
    return alias


def unbind_warehouse_alias(
    session: Session,
    project: Project,
    warehouse_name: str,
    *,
    note: str = "",
    changed_by: str = "",
) -> None:
    """解绑项目的附属仓库（不改动任何源单据），并写入字段留痕。"""
    wh = str(warehouse_name or "").strip()
    if not wh:
        raise MustReportError("请指定要解绑的附属仓库名。")
    clean_note = str(note or "").strip()
    if len(clean_note) > 255:
        raise MustReportError("备注不能超过 255 个字符。")
    _lock_warehouse_name(session, wh)
    existing = list_warehouse_aliases(session, project_id=project.id)
    target = next((row for row in existing if str(row.warehouse_name or "") == wh), None)
    if target is None:
        raise MustReportError(f"附属仓库「{wh}」未绑定到该项目，请刷新后核对。")
    before = [str(row.warehouse_name) for row in existing]
    after = [name for name in before if name != wh]
    session.delete(target)
    session.flush()
    log_field(
        session,
        project,
        field="warehouse_alias",
        old_value="、".join(before),
        new_value="、".join(after),
        changed_by=changed_by,
        note=_trail_note("解绑附属仓库", wh, clean_note),
    )
    session.flush()


def export_phids(session: Session) -> str:
    """导出用的项目 id 串（i8 报表参数，技术栈 §9.8：`xmid` / `pc`）—— **保序去重**。

    ⭐ **唯一出口**：`MOD-07`（收发结存）/ `MOD-08`（库存单据）两条抓取链路共用这一份
    （此前两边各写一遍，且都漏了去重）。

    ⚠️ **必须去重**：`phid` 是 **i8 侧项目编号**，而**具体小微是壳下的仓、与壳共享同一个 `phid`**
    （`ACC-PRJ-AUTO-001/001-03` 建档就是这么建的）⇒ 不去重会把同一个项目**导出两遍**。
    真机实测（2026-09-17）：自动建了兰考那条小微后，13 条档案只剩 **12 个唯一 phid**。

    ⚠️ 空 ⇒ **报错不臆造**（没有项目就没法按项目导出）。
    """
    seen: list[str] = []
    for p in all_projects(session):
        phid = str(getattr(p, "phid", "") or "").strip()
        if phid and phid not in seen:
            seen.append(phid)
    if not seen:
        raise MustReportError(
            "本地项目档案里没有可用的信息化编号 ⇒ 无法按项目导出。"
            "请先「同步常用项目列表」建档。"
        )
    return ",".join(seen)


def export_warehouses(session: Session) -> set[str]:
    """与 `export_phids` 同一范围覆盖到的物理仓库名集合（含主仓库及其附属别名仓库）。"""
    aliases = warehouse_alias_map(session)
    covered: set[str] = set()
    for p in all_projects(session):
        phid = str(getattr(p, "phid", "") or "").strip()
        wh = str(getattr(p, "warehouse_name", "") or "").strip()
        if not phid or not wh:
            continue
        covered.add(wh)
        for alias_wh, primary_wh in aliases.items():
            if primary_wh == wh:
                covered.add(alias_wh)
    return covered


def get_project(session: Session, project_id: int, *, for_update: bool = False) -> Project | None:
    if for_update:
        return session.get(Project, project_id, with_for_update=True, populate_existing=True)
    return session.get(Project, project_id)


def next_placeholder_name(session: Session) -> str:
    """占位仓库名 `未建仓-序号`（**事务内取号**，决策 5 / 链路 A）。

    ⚠️ 唯一约束在仓库名上 ⇒ 取号后若撞名由数据库拦下（`DataIntegrityError`），不静默改写。
    """
    n = int(
        session.execute(
            select(func.count()).select_from(Project).where(
                Project.warehouse_name.like(f"{PLACEHOLDER_PREFIX}%")
            )
        ).scalar_one()
    )
    for i in range(n + 1, n + 1000):
        name = f"{PLACEHOLDER_PREFIX}{i:02d}"
        exists = session.execute(
            select(Project.id).where(Project.warehouse_name == name)
        ).scalar_one_or_none()
        if exists is None:
            return name
    raise DataIntegrityError("占位名取号失败（连续 1000 个都占用）")


def create_project(
    session: Session,
    *,
    project_type: str,
    name_full: str,
    warehouse_name: str | None = None,
    disp: str = "",
    phid: str = "",
    parent_shell_id: int | None = None,
    match_keywords: list[str] | None = None,
) -> Project:
    """建档（新档案行）。`warehouse_name` 为空 ⇒ 自动取占位名（**壳除外** —— 壳没有仓库）。"""
    if project_type == TYPE_SHELL and warehouse_name:
        raise MustReportError("小微壳没有仓库 —— 建档时不得给壳写仓库名（§2.2）")

    if project_type == TYPE_SMALL and parent_shell_id:
        shell = session.get(Project, parent_shell_id)
        if shell is None:
            raise MustReportError(f"所属壳不存在：id={parent_shell_id}")
        can_create_small(shell)   # 001-05：已归档的壳下不许新建小微

    if project_type != TYPE_SHELL and not warehouse_name:
        warehouse_name = next_placeholder_name(session)   # 占位行（full_name 仍写全名 —— 扶正的钥匙）
    if warehouse_name:
        warehouse_name, _ = _claim_warehouse_name(session, warehouse_name, action="create")

    project = Project(
        project_type=project_type,
        name_full=(name_full or "").strip(),
        warehouse_name=warehouse_name,
        disp=(disp or warehouse_name or ""),
        phid=phid or "",
        status=STATUS_ACTIVE,
        ord=_next_ord(session),
        parent_shell_id=parent_shell_id,
        match_keywords=list(match_keywords or []),
    )
    with session.begin_nested():
        session.add(project)
        session.flush()
        from app import project_lifecycle_registry as LIFECYCLE
        LIFECYCLE.run_after_create(session, project.id, project_type)
    return project


def _next_ord(session: Session) -> int:
    mx = session.execute(select(func.max(Project.ord))).scalar_one_or_none()
    return int(mx or 0) + 1


def log_field(
    session: Session,
    project: Project,
    *,
    field: str,
    old_value: str,
    new_value: str,
    changed_by: str,
    note: str = "",
) -> ProjectFieldLog:
    """写一条字段留痕（§9.3：**只有**项目全名 / 项目状态留痕）。"""
    entry = ProjectFieldLog(
        project_id=project.id,
        field=field,
        old_value=str(old_value or ""),
        new_value=str(new_value or ""),
        note=note,
        changed_by=changed_by or "",
        changed_at=datetime.now(),
    )
    session.add(entry)
    session.flush()
    return entry


def set_status(
    session: Session,
    project: Project,
    new_status: str,
    *,
    changed_by: str,
) -> StatusChange:
    """改项目状态（归档 / 取消归档），**带不变式判定与留痕**。

    - 拦截（壳下有在建小微）⇒ **抛 `MustReportError`**（状态不改、**不写留痕**），消息里列明未归档小微。
    - 反向对称：归档壳下最后一个在建小微 ⇒ 壳**自动跟着归档**，并给壳**单独留痕**。
    - ⚠️ 只写 `status`（`writes` 只含该字段）—— **不动任何业务数据**。
    """
    projects = all_projects(session)
    change = apply_status_change(project, new_status, projects)
    if not change.allowed:
        raise MustReportError(change.message)

    id_to_project = {p.id: p for p in projects}
    for w in change.writes:
        target = id_to_project.get(w["id"])
        if target is None:
            continue
        if target.status == w["value"]:
            continue
        old = target.status
        target.status = w["value"]
        log_field(
            session,
            target,
            field="status",
            old_value=old,
            new_value=w["value"],
            changed_by=changed_by,
            note="壳自动跟随归档（反向对称）" if (target.id != project.id and w["id"] == project.id) else "",
        )
    # follow_ups 里的壳单独留痕（若上面没覆盖到）
    for fu in change.follow_ups:
        if fu.get("id") in id_to_project:
            log_field(
                session,
                id_to_project[fu["id"]],
                field="status",
                old_value=STATUS_ACTIVE,
                new_value=STATUS_ARCHIVED,
                changed_by=changed_by,
                note=fu.get("reason", ""),
            )
    session.flush()
    return change


def rename_full(
    session: Session, project: Project, new_full: str, *, changed_by: str
) -> None:
    """改项目全名（**可人工改 + 留痕**，§2.3.1）。"""
    new_full = (new_full or "").strip()
    if new_full == project.name_full:
        return
    old = project.name_full
    project.name_full = new_full
    log_field(
        session, project, field="name_full", old_value=old, new_value=new_full, changed_by=changed_by
    )
    session.flush()


def promote_placeholder(
    session: Session, project: Project, real_warehouse_name: str
) -> None:
    """**系统专用**：占位行扶正 —— 占位名（`未建仓-N`）→ 真实仓库名（§2.4.2 链路 B）。

    ⛔ **人工改名一律拒绝**（§2.3.1「仓库名不允许人工修改」/`ACC-PRJ-NAME-001/001-06`）：
       本函数**只认占位名**；拿到真实名的行 ⇒ 抛 `MustReportError`（**不静默改**）。
    ⚠️ 按 §9.3（留痕范围 = **项目全名 / 项目状态**）**不留痕** —— 扶正结果由调用方在
       **抓取回执 / 告警**里显式列出（§2.4.2 监测点「被打破时必须能察觉」）。
    ⚠️ 展示名若是沿用占位名的（建档时 `disp` 缺省取仓库名）⇒ **一并跟着换**，
       否则屏幕上会一直挂着「未建仓-1」（`ACC-PRJ-NAME-001/001-08`：展示名默认取仓库名）。
    """
    old = str(project.warehouse_name or "")
    if not old.startswith(PLACEHOLDER_PREFIX):
        raise MustReportError(
            f"只有占位行（{PLACEHOLDER_PREFIX}N）才能被系统扶正；"
            f"该行仓库名 = {old or '（空）'} ⇒ 人工不得修改仓库名（§2.3.1）"
        )
    real = (real_warehouse_name or "").strip()
    if not real:
        raise MustReportError("扶正目标仓库名为空 ⇒ 拒绝（不把真实名清成空）")
    real, _ = _claim_warehouse_name(session, real, action="promote")
    from app import project_lifecycle_registry as LIFECYCLE
    LIFECYCLE.run_before_promote(session, project.id, real)
    if str(project.disp or "") == old:
        project.disp = real
    project.warehouse_name = real
    session.flush()


def set_disp(session: Session, project: Project, disp: str) -> None:
    """改展示名（**可改、不留痕**，§9.3）。"""
    project.disp = (disp or "").strip()
    session.flush()


def set_keywords(session: Session, project: Project, keywords: list[str]) -> None:
    """设置小微识别关键词（可多个、允许重复；**不留痕**）。"""
    seen: list[str] = []
    for k in keywords or []:
        k = (k or "").strip()
        if k and k not in seen:
            seen.append(k)
    project.match_keywords = seen
    session.flush()


def set_ord(
    session: Session,
    *,
    project_id: int,
    to_position: int | None = None,
    direction: str | None = None,
) -> list[tuple[int, int]]:
    """自定义排序（§2.7.3）→ 全表重编号 1..N；**不留痕**。"""
    projects = all_projects(session)
    assignments = reorder(projects, project_id=project_id, to_position=to_position, direction=direction)
    id_to_project = {p.id: p for p in projects}
    for pid, value in assignments:
        if pid in id_to_project:
            id_to_project[pid].ord = value
    session.flush()
    return assignments


def list_recent_logs(
    session: Session, *, limit: int = 20
) -> list[tuple[ProjectFieldLog, str]]:
    """**全站**最近的字段留痕（新 → 旧），带项目标签。

    项目标签口径 = **展示名 → 仓库名 → 项目全名**（与 `pjDisp` 一致：屏幕上认哪个名字就用哪个）。
    """
    rows = session.execute(
        select(ProjectFieldLog, Project)
        .join(Project, Project.id == ProjectFieldLog.project_id)
        .order_by(ProjectFieldLog.id.desc())
        .limit(max(1, int(limit)))
    ).all()
    return [(log, str(p.disp or p.warehouse_name or p.name_full or "")) for log, p in rows]
