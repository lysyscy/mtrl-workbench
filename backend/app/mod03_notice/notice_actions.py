"""`MOD-03` 付款通知书的**行级动作 · 域内核**（能力 2 / 3 ＋ 统计手改）—— 纯函数与**唯一出口**。

依据：
- 《说明书》§4.2.2（剔除与恢复：**按勾选行**生效 · **只恢复人工剔除** · 混档必须**分开回报**）
- §4.2.3 / §4.2.4（分类**只有三类**，没有"其他"；**手改后重抓不被覆盖**）
- §4.5.3（统计金额手改：**唯一出口** ＋ 超上限拦截 ＋ 留痕）
- §9.8.2-5（一切写操作**按 id 定位**，禁止用名字反查）

⚠️ 本模块只做**判定与字段组装**；落库在 `repository`、动作入口在 `notice_api_router`。
⚠️ 「恢复剔除」**复用 `classify.restore_excluded`**（同一出口，不另写一套判定）。

⚠️ **2026-09-21（`T5` 拆分：614 行 ⇒ ≤400）**：另两块**整体搬出本件**（⛔ 别再搬回来）——
  · 能力 4 · **手动新增行 / 编辑 / 删除** ⇒ `mod03_notice/notice_manual_actions.py`（§4.2.6）；
  · **批量付款**（默认值 / 金额解析 / 提交出口）⇒ `mod03_notice/notice_pay_actions.py`（§4.4.2 / §4.4.4）。
  本件此后只管**分类 · 剔除 · 统计手改**；三件都从同一个 `repository` 落库，判定各归各家。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.errors import MustReportError
from app.mod03_notice.classify import (  # noqa: F401  ← 「恢复剔除」直接复用，不重写
    RestoreReport,
    apply_manual_exclude,
    restore_excluded,
)
from app.mod03_notice.domain import StatTrace
from app.mod03_notice.models import EXCLUDE_BY_MANUAL, EXCLUDE_BY_RULE, EXCLUDE_NONE
from app.core.payment_contracts import CATEGORIES, CATEGORY_MATERIAL


# ============================================================ 恢复剔除时回填归属（2026-10-08）

@dataclass
class RefillReport:
    """恢复剔除时**回填归属**的结果（§2.5.1 链路 C）。"""

    filled: list[int] = field(default_factory=list)      # 回填成功的行
    kept: list[int] = field(default_factory=list)       # 本来就有归属（人工指定过 ⇒ 不覆盖）
    unresolved: list[int] = field(default_factory=list)  # 判不出归属（保持空，如实显示「未建档」）

    @property
    def message(self) -> str:
        parts = []
        if self.filled:
            parts.append(f"已补全 {len(self.filled)} 条付款项目")
        if self.warning:
            parts.append(self.warning)
        return "；".join(parts)

    @property
    def warning(self) -> str:
        return (f"{len(self.unresolved)} 条付款项目未匹配，请到项目档案核对项目和关键词后重试"
                if self.unresolved else "")


class MechanicalCleanupRequired(Exception):
    def __init__(self, summary, counts):
        self.summary = summary
        self.response = {
            'ok': False, 'code': 'confirm_mechanical_cleanup', 'detail': counts,
            'message': f'继续将同步撤销{summary}。关联的报表和仍在核对范围内的通知书将重新参与匹配，未对平的余额会回到未匹配区。是否继续？',
        }


def detach_mechanical_notices(session, rows, confirmed: bool) -> str:
    from app import payment_enrichment_registry as payments

    owners = {row.id: row.ownership_id for row in rows
              if row.category == 'mechanical' and row.ownership_id and not row.excluded}
    if not owners:
        return ''
    counts = payments.mechanical_notice_cleanup(session, owners, confirmed)
    if not any(counts.values()):
        return ''
    summary = f"机械费人工对平或抵消 {counts['matches']} 组、通知书侧「不再补平」{counts['permanent']} 项"
    if not confirmed:
        raise MechanicalCleanupRequired(summary, counts)
    return f'，已同步撤销{summary}'


def refill_ownership(session, ids) -> RefillReport:
    """**非阻断回填空归属**：恢复剔除、导入剔除单与历史回填共用。

    ⚠️ **为什么需要**：抓取时**规则剔除的行故意不带归属**（`classify.rows_needing_ownership`
       的注释写明：拿它们跑「整批归属校验」会把整批误拦）。
       2026-10-10 用户裁定：不参与阻断校验，仍尝试匹配已有档案；判不出的留空。
       ⇒ 一旦用户把这些行**恢复剔除**，它们就以"没有归属"的状态回到日常列表 ——
       页面上「付款项目」显示**未建档**（`ownOf` 取不到档案行 ⇒ 项目键为空），
       并且**只要用户选了任何项目筛选，按计划勾选就会把它们全挡掉**（用户 2026-10-08 实测报障）。

    ⚠️ **判定复用归属链路的唯一出口** `mod01_projects.domain.resolve_ownership`
       （⛔ 不在本层另写一份"全名怎么匹配"）。**它按归一化后的全名比对**，所以
       「档案全名末尾带 i8 编号、单据全名不带」这种常见差异**能正确命中**。
    ⚠️ **已经指定过归属的行绝不覆盖**（人工判断优先，与 `merge.PROTECTED` 同一原则）。
    ⚠️ 判不出的**保持空**并如实报数 —— 不硬塞一个，也不为此让整次恢复失败。
    """
    from app.mod01_projects import service as P1S
    from app.mod01_projects.domain import resolve_ownership
    from app.mod03_notice import repository as repo

    want = {int(x) for x in (ids or ())}
    report = RefillReport()
    if not want:
        return report
    rows = repo.get_notices_by_ids(session, sorted(want))
    if not rows:
        return report
    projects = P1S.all_projects(session)
    for row in rows:
        if int(row.id) not in want:
            continue
        if row.ownership_id:
            report.kept.append(int(row.id))
            continue
        d = resolve_ownership(
            name_full=str(row.project_name or ""),
            doc_name=str((row.fields or {}).get("BillName") or ""),
            projects=projects,
        )
        if d.settled and d.target_id:
            row.ownership_id = int(d.target_id)
            report.filled.append(int(row.id))
        else:
            report.unresolved.append(int(row.id))
    if report.filled:
        session.flush()
    return report


# 分类的中文名（**唯一出口**；页面不再各写一份 colmap）
CATEGORY_NAMES: dict[str, str] = {
    "material": "辅材",
    "mechanical": "机械",
    "jc": "集采",
}

# §4.2.3：**只有三类**、没有"其他"
CATEGORY_CHOICES: tuple[str, ...] = CATEGORIES


def jc_supplier_problem(row) -> str | None:
    """「**集采实际供应商**」能否写（§6.6.3 · `DEV-P-04`）⇒ `None` = 可写。

    ⚠️ **只有「集采」分类的通知书**能填 —— 该字段是「按供应商统计欠款」与
       **集采台账付款引用的候选收窄**两件事的**关联锚点**；别的分类填了没有意义。
    ⛔ 判定**只许有这一处**（这个出口 + API 端点调它）：前端不许再自行判定后"假装成功"。
    """
    from app.mod03_notice.list_view import CATEGORY_JC

    if row is None:
        return "找不到该付款通知书"
    if str(getattr(row, "category", "") or "") != CATEGORY_JC:
        return "仅「集采」分类的记录可填集采实际供应商"
    return None


def category_name(value: str) -> str:
    return CATEGORY_NAMES.get(str(value or "").strip(), str(value or "").strip() or "—")


# ============================================================ 能力 2 · 批量改分类（§4.2.4）

# 手改分类**不设留痕**（§9.3 明确"不留痕"），但**重抓不被覆盖**由 `merge.PROTECTED` 保证 ——
# 本模块**不另开"已手改"状态位**（同一事实两处存 ⇒ 副本必然静默过期）。


@dataclass
class CategoryChange:
    """批量改分类的结果（三类分别报，便于逐条核对）。"""

    category: str = ""
    changed: list[int] = field(default_factory=list)
    unchanged: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)

    @property
    def message(self) -> str:
        label = category_name(self.category)
        return f"已将 {len(self.changed)} 条改为「{label}」"

    @property
    def warning(self) -> str:
        return f"{len(self.missing)} 条记录未找到，请重新读取后核对" if self.missing else ""


def change_category(rows: list[dict], picked, category: str) -> CategoryChange:
    """**批量改分类**（§4.2.4）—— 只能改成辅材 / 机械 / 集采三类。

    ⚠️ 与「批量剔除」同款：**必须先勾选**（批量 = 对勾选集操作，不是"对整表操作"）。
    ⚠️ 手改后的分类**不被再次抓取覆盖**（`merge.PROTECTED` 落库侧保证）。
    """
    cat = str(category or "").strip()
    if cat not in CATEGORY_CHOICES:
        allowed = " / ".join(category_name(c) for c in CATEGORY_CHOICES)
        raise MustReportError(f"分类只能是「{allowed}」三类，没有「其他」类（§4.2.3）")

    want = {int(x) for x in (picked or ())}
    if not want:
        raise MustReportError("批量改分类必须先勾选要改的行（§4.2.4）")

    result = CategoryChange(category=cat)
    seen: set[int] = set()
    for row in rows or ():
        rid = int(row.get("id") or 0)
        if rid not in want:
            continue
        seen.add(rid)
        if str(row.get("category") or "").strip() == cat:
            result.unchanged.append(rid)
        else:
            result.changed.append(rid)
    result.missing = sorted(want - seen)
    return result


# ============================================================ 能力 3 · 批量剔除 / 恢复剔除（§4.2.2）


@dataclass
class ExcludeReport:
    """**人工批量剔除**的结果（来源 = `manual`，只有这一类能被「恢复剔除」放开）。"""

    marked: list[int] = field(default_factory=list)
    already: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)

    @property
    def message(self) -> str:
        return f"已剔除 {len(self.marked)} 条"

    @property
    def warning(self) -> str:
        return f"{len(self.missing)} 条记录未找到，请重新读取后核对" if self.missing else ""


def manual_exclude(rows: list[dict], picked) -> ExcludeReport:
    """**人工批量剔除**（§4.2.2 现行能力）—— 写 `exclude_source = manual`。

    ⚠️ 「恢复剔除」**只放开这一类**；规则命中的剔除不因人工操作而放开。
    """
    picked_ids = {int(x) for x in (picked or ())}
    ids = apply_manual_exclude(rows, picked_ids)   # ← 复用：含"必须先勾选"的拦截
    want = set(ids)
    report = ExcludeReport()
    seen: set[int] = set()
    for row in rows or ():
        rid = int(row.get("id") or 0)
        if rid not in want:
            continue
        seen.add(rid)
        if bool(row.get("excluded")):
            report.already.append(rid)
        else:
            report.marked.append(rid)
    report.missing = sorted(picked_ids - seen)
    return report


# ======================================================== 统计金额手改（§4.5.3）


def apply_stat_change(
    session,
    notice_id: int,
    *,
    field: str,
    value: object,
    changed_by: str,
) -> tuple[StatTrace | None, str]:
    """**统计金额手改**（§4.5.3）的**唯一出口** —— PRG（`POST /m03/notices/stat`）与 JSON API
    （`POST /api/m03/actions/stat`）**共用这一份**：⛔ 不许两份判定、不许两份文案。

    分三层，各有各的主人（本函数只做"接线"）：
      · **判定**：`domain.adjust_stat` —— 四种拒绝（非法金额 / 非旁路字段 / **超上限** / 值没变）；
      · **落库 + 留痕**：`repository.adjust_notice_stat`（留痕 = 壳判「黄底」的唯一事实来源）；
      · **欠款重算**：`mod05_flow.service.build_debt_live`，与欠款页共用当前余额。

    返回 `(trace, message)`：
      · `trace is None` ⇒ **值没变、什么都没做**（§4.2.7：不做无意义的重算，也不产生空留痕）；
      · `message` 给出改前改后金额、改动人和欠款重算结果。
    """
    from app.mod03_notice import repository as repo
    from app import payment_enrichment_registry as flow_service

    notice = repo.get_notice(session, int(notice_id))
    if notice is None:
        raise MustReportError(f"通知书 {notice_id} 不存在")

    trace = repo.adjust_notice_stat(
        session, notice, field=field, value=value, changed_by=changed_by
    )
    if trace is None:
        return None, (
            f"「{notice_id}」的该格没有变化 —— **什么都没做**"
            "（§4.2.7：不做无意义的重算、不留空痕）"
        )

    debt = flow_service.build_debt_live(session)
    parts = " · ".join(f"{d['label']} {d['amount']}" for d in debt["by_category"])
    return trace, (
        f"{trace.label}已由 {trace.before} 改为 {trace.after}（改动人 {trace.changed_by}、已留痕）；"
        f"欠款已实时重算：{parts} · 合计 {debt['total']}"
    )


__all__ = [
    "CATEGORY_NAMES", "CATEGORY_CHOICES", "category_name", "jc_supplier_problem",
    "CategoryChange", "change_category",
    "ExcludeReport", "manual_exclude",
    "RestoreReport", "restore_excluded",                       # 复用 classify（同一出口）
    "apply_stat_change",
    "EXCLUDE_BY_MANUAL", "EXCLUDE_BY_RULE", "EXCLUDE_NONE", "CATEGORY_MATERIAL",
]
