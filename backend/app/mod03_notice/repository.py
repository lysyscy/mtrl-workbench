"""付款通知书仓储（切片 1 最小）。

依据：
- 工程坑 1.2-5：schema 经迁移；**落库走 ORM**，不手建表。
- 幂等：取数按 `ph_id` upsert（再次导入合并，§9.5）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Row, any_, case, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.db import any_ids
from app.core.errors import MustReportError
from app.core.money import to_money
from app.mod03_notice.domain import StatTrace, adjust_stat
from app.mod03_notice.models import EXCLUDE_BY_MANUAL, EXCLUDE_BY_RULE, NoticeStatLog, PaymentNotice


def get_notice(session: Session, notice_id: int, **kw) -> PaymentNotice | None:
    """当前会话取通知书；锁定重读参数原样交给ORM，保持付款事务。"""
    return session.get(PaymentNotice, notice_id, **kw)


#: 运行记录 `detail` 里的「**这是付款通知书抓取**」标记 —— 读侧靠它认"最近一次"（⛔ 不靠 `target` 猜）
FETCH_MARK = "notice_fetch"

#: 找"最近一次付款通知书抓取"时**最多回看**多少条运行记录（技术台账，量很小；够用即可）
LOOKBACK = 50


def fetch_detail(**extra) -> dict:
    """付款通知书抓取**每条运行记录**的 `detail`（**写侧唯一出口**）：一律带标记 ＋ 本次的附加字段。

    ⚠️ **三种结局都必须写**（i8 取数失败 / 归属未走完 / 抓取成功）—— 漏掉任何一条，
       "最近一次"就指不住，读侧会掉回**更早**的记录 ⇒ 那正是 `TAIL-41`：
       **抓取成功之后仍摆着上一次的未命中清单**，用户对着已解决的清单白干。
    """
    return {FETCH_MARK: True, **extra}


def latest_unresolved(session: Session) -> list[dict]:
    """**最近一次付款通知书抓取**带的**未命中清单**（`TAIL-29`-② 弹窗的数据源）。

    ⚠️⚠️ **只认最近一次**（`TAIL-41` 修复 · 2026-09-18）：原先**回溯 20 条** `run_type=fetch`、
       取最新一条 `reason=ownership_unsettled` 的 —— 那条记录会**长期留着** ⇒ 抓取**成功之后**
       仍可能把它当"当前待办"（用户白干一场，还可能往档案里塞错行）。
       现在只认「**最近一条带 `notice_fetch` 标记的记录**」：它**不是**未走完 ⇒ **没有清单**
        （部分成功仍返回本次忽略清单；不回溯更早的记录）。
    ⚠️ 清单里存的是**当时的判定** ⇒ 调用方必须按**当前档案现算**（`domain.still_unsettled`）。
    ⛔ 这里**不涉及任何暂存**（用户裁定 `B`：补完词**再抓一次**，不在库里留半成品）。
    """
    from app.mod02_i8 import service as records
    recs = records.recent_records(session, run_type="fetch", limit=LOOKBACK)
    # ⚠️ 离线桩（`tests.m09_helpers.M09Session`）**不处理 `order_by`** ⇒ 再显式按 id 倒序一次
    #    （真库本来就有序 ⇒ 语义不变，只是让断言与真机走同一条路）。
    for r in sorted(recs, key=lambda x: getattr(x, "id", 0) or 0, reverse=True):
        detail = getattr(r, "detail", None) or {}
        if not isinstance(detail, dict) or not detail.get(FETCH_MARK):
            continue                       # 不是付款通知书抓取的记录（材料侧 / 手工抓取）⇒ 跳过
        if detail.get("reason") != "ownership_unsettled":
            return []                      # ⭐ 最近一次**已走完** ⇒ 没有清单（⛔ 不回溯更早的）
        return list(detail.get("unresolved") or [])
    return []


def get_notice_by_ph_id(session: Session, ph_id: str) -> PaymentNotice | None:
    """按 i8 主键找现有行 —— **再次导入合并（§4.2.7）的入口**。"""
    return session.execute(
        select(PaymentNotice).where(PaymentNotice.ph_id == str(ph_id))
    ).scalar_one_or_none()


def lock_fetched_notices(session: Session, ph_ids: list[str]) -> dict[str, PaymentNotice]:
    if not ph_ids:
        return {}
    # The same source batch may be submitted by two accounts.
    session.connection().exec_driver_sql("SELECT pg_advisory_xact_lock(%s, %s)", (403, 0))
    session.flush()
    stmt = (select(PaymentNotice).where(PaymentNotice.ph_id == any_(literal(ph_ids)))
            .order_by(PaymentNotice.id).with_for_update(key_share=True).execution_options(populate_existing=True))
    return {n.ph_id: n for n in session.scalars(stmt)}


def notice_as_dict(notice: PaymentNotice) -> dict:
    """ORM 行 → 普通字典（供 `merge.plan_merge()` 这类**纯函数**使用）。"""
    return {c.name: getattr(notice, c.name) for c in notice.__table__.columns}


def list_stat_traces(session: Session, notice_id: int) -> list[StatTrace]:
    """读该通知书的**统计手改留痕** —— §4.2.7 的「判据 = 留痕」就靠这个事实来源。

    ⚠️ 不留任何"是否手改"的开关位：留痕本就是既有事实，另开状态位等于同一件事存两份（副本必然过期）。
    """
    rows = session.execute(
        select(NoticeStatLog)
        .where(NoticeStatLog.notice_id == int(notice_id))
        .order_by(NoticeStatLog.changed_at, NoticeStatLog.id)
    ).scalars().all()
    return [
        StatTrace(
            notice_id=r.notice_id, field=r.field, before=r.before_amount, after=r.after_amount,
            changed_by=r.changed_by, changed_at=r.changed_at, note=r.note,
        )
        for r in rows
    ]


def add_stat_trace(session: Session, trace: StatTrace) -> NoticeStatLog:
    """写一条统计手改留痕（能力 11「统计金额可手动调整」的落库侧）。"""
    row = NoticeStatLog(
        notice_id=int(trace.notice_id), field=trace.field, before_amount=trace.before,
        after_amount=trace.after, changed_by=trace.changed_by, changed_at=trace.changed_at,
        note=trace.note,
    )
    session.add(row)
    session.flush()
    return row


def stat_trace_index(session: Session) -> dict[int, list[StatTrace]]:
    """**一次查完**全部统计手改留痕，按通知书分组（`notice_id -> [StatTrace]`）。

    ⚠️ 供列表页判「这两格有没有被手改过」（R8 的"已改"态）—— **不得逐行查**（那是 N+1，工程底线一票否决）。
    """
    rows = session.execute(
        select(NoticeStatLog).order_by(NoticeStatLog.changed_at, NoticeStatLog.id)
    ).scalars().all()
    return _trace_index(rows)


def stat_trace_index_of(session: Session, notice_ids: list[int]) -> dict[int, list[StatTrace]]:
    """**指定 id** 的统计手改留痕索引（`TAIL-471` 按对象核对用）。

    与 `stat_trace_index` **同一个投影、同一个行序**，只是把范围收窄到这几张通知书
    ⇒ 仍是**一次**查询（⛔ 不改成逐对象查 = N+1）。
    `notice_ids=[]` ⇒ `{}`（空选 = 空，不查库）。
    """
    ids = [int(i) for i in notice_ids]
    if not ids:
        return {}
    rows = session.execute(
        select(NoticeStatLog).where(NoticeStatLog.notice_id == any_ids(ids))
        .order_by(NoticeStatLog.changed_at, NoticeStatLog.id)
    ).scalars().all()
    return _trace_index(rows)


def _trace_index(rows) -> dict[int, list[StatTrace]]:
    out: dict[int, list[StatTrace]] = {}
    for r in rows:
        out.setdefault(int(r.notice_id), []).append(
            StatTrace(
                notice_id=r.notice_id, field=r.field, before=r.before_amount, after=r.after_amount,
                changed_by=r.changed_by, changed_at=r.changed_at, note=r.note,
            )
        )
    return out


def adjust_notice_stat(
    session: Session,
    notice: PaymentNotice,
    *,
    field: str,
    value: object,
    changed_by: str,
    note: str = "",
) -> StatTrace | None:
    """**统计金额手改**（§4.5.3）—— 判定走 `domain.adjust_stat`，本层只落"值 + 留痕"这两件事。

    返回 `None` 表示**值没变、什么都没做**（§4.2.7：不做无意义的重算，也不产生空留痕）。
    四种拒绝（非法金额 / 非旁路字段 / 超上限 / 值没变）里前三种由 `adjust_stat` **显式抛出**。
    """
    notice_id = int(notice.id)
    locked = get_notice(session, notice_id, with_for_update={"key_share": True}, populate_existing=True)
    if locked is None:
        raise MustReportError(f"通知书 {notice_id} 不存在")
    trace = adjust_stat(
        notice_id=notice_id,
        field=field,
        value=value,
        approved=locked.amount_approved,
        before=getattr(locked, field),
        changed_by=changed_by,
        note=note,
    )
    if trace is None:
        return None
    setattr(locked, field, trace.after)
    add_stat_trace(session, trace)
    session.flush()
    return trace


def get_notices_by_ids(session: Session, ids: list[int], *, for_update: bool = False,
                       lock_keys: bool = False) -> list[PaymentNotice]:
    if not ids:
        return []
    stmt = select(PaymentNotice).where(PaymentNotice.id == any_ids(ids))
    if for_update:
        # 整批按稳定主键先锁后读；NO KEY UPDATE与统计重算一致，兼容流水外键的KEY SHARE。
        stmt = stmt.order_by(PaymentNotice.id).with_for_update(key_share=not lock_keys).execution_options(populate_existing=True)
    return list(session.execute(stmt).scalars().all())


# ---------------------------------------------------------------- 行级动作（能力 2 / 3 / 4）

# 手动行**编辑**时允许改动的列（§4.2.6「一切信息都可以手动修改」；归属 / 分类 / 金额都可改）
MANUAL_EDITABLE_FIELDS: tuple[str, ...] = (
    "bill_no", "doc_date", "project_name", "biz_type", "payee",
    "category", "amount_approved", "stat_settle", "stat_paid", "ownership_id", "fields",
    # ⚠️ 2026-10-08 补：审批状态。§4.2.6「手动行**一切信息**都可手动修改」⇒ 它该能改；
    #    不在白名单里 ⇒ `update_manual_notice` 会**静默跳过**（实测：选了「未批」保存后仍是「已批」）。
    #    ⛔ 不含 `approve_status` 的后果与它当初压根没这个字段一样：改了不生效、界面不说原因。
    "approve_status",
)


def notices_as_dicts(session: Session, *, ids: list[int] | None = None) -> list[dict]:
    """行 → 普通字典列表（供 `notice_actions` 这类**纯函数**使用）。"""
    rows = get_notices_by_ids(session, ids) if ids else notice_rows(session)
    return [notice_as_dict(r) for r in rows]


def apply_category(session: Session, ids: list[int], category: str) -> int:
    """把勾选行的分类改为指定值 —— 返回**实际改动**的行数（原值相同的不计）。

    ⚠️ 手改分类**不留痕**（§9.3 ❌ 清单），且**不被再次抓取覆盖**（`merge.PROTECTED`，§4.2.4）。
    ⚠️ 写操作**按 id 定位**（§9.8.2-5）：即便取数层多给了行，也只动 `ids` 集合内的。
    """
    want = {int(i) for i in ids or []}
    if not want:
        return 0
    changed = 0
    for row in get_notices_by_ids(session, ids):
        if int(row.id) not in want:
            continue
        if str(row.category or "").strip() != category:
            row.category = category
            changed += 1
    session.flush()
    return changed


def set_excluded(session: Session, ids: list[int], *, excluded: bool, source: str) -> int:
    """写剔除标记（人工批量剔除 / 恢复）—— 返回实际改动的行数。

    ⚠️ 撤销剔除时 `source` 用 `EXCLUDE_NONE`（**只放开人工剔除**的判定在 `classify.restore_excluded`）。
    """
    want = {int(i) for i in ids or []}
    if not want:
        return 0
    changed = 0
    for row in get_notices_by_ids(session, list(want)):
        if int(row.id) not in want:
            continue
        if bool(row.excluded) != bool(excluded) or str(row.exclude_source or "") != str(source or ""):
            row.excluded = bool(excluded)
            row.exclude_source = str(source or "")
            changed += 1
    session.flush()
    return changed


def create_manual_notice(session: Session, values: dict) -> PaymentNotice:
    """落一条**手动新增**付款通知书行（字段由 `notice_manual_actions.manual_row_payload` 组装）。"""
    row = PaymentNotice(**values)
    session.add(row)
    session.flush()
    return row


def update_manual_notice(session: Session, notice: PaymentNotice, values: dict) -> list[str]:
    """改一条手动行（§4.2.6：编辑入口与新增**共用同一套**）—— 返回被改动的列名。"""
    touched: list[str] = []
    for key, value in (values or {}).items():
        if key not in MANUAL_EDITABLE_FIELDS or not hasattr(notice, key):
            continue
        if getattr(notice, key) != value:
            setattr(notice, key, value)
            touched.append(key)
    session.flush()
    return touched


def delete_notice(session: Session, notice: PaymentNotice) -> int:
    """删除一条**手动行** —— 只删该行（调用方须先过 `notice_manual_actions.assert_manual_editable`）。

    ⚠️ i8 抓取回来的行**永不删**（§4.2.7 明确"不提供删除付款通知书按钮"）；
       本函数只服务手动行（人工补录的数据，删除 = 撤回自己的录入，欠款随取数实时重算）。
    """
    session.delete(notice)
    return 1


NOTICE_LIST_LIMIT = 5000


def _notice_list_window(stmt, limit: int):
    return stmt.order_by(PaymentNotice.doc_date.desc(), PaymentNotice.id.desc()).limit(limit)


def selected_display_ids(session: Session, ids: set[int]) -> list[int]:
    """Keep selected IDs inside the list's date/ID window, including archived rows."""
    if not ids:
        return []
    window = _notice_list_window(select(PaymentNotice.id), NOTICE_LIST_LIMIT)
    return [row.id for row in session.execute(window) if row.id in ids]


def notice_todo_rows(session: Session) -> list[Row]:
    stmt = select(PaymentNotice.id, PaymentNotice.ownership_id, PaymentNotice.category,
                  PaymentNotice.i8_revoked, PaymentNotice.excluded, PaymentNotice.amount_approved)
    return list(session.execute(_notice_list_window(stmt, NOTICE_LIST_LIMIT)))


def _bill_name_fields():
    fields = PaymentNotice.fields
    return func.jsonb_build_object('BillName', fields['BillName'], type_=JSONB).label('fields')


def flow_notice_rows(session: Session, ids: list[int]):
    n = PaymentNotice
    stmt = select(n.id, n.bill_no, n.doc_date, _bill_name_fields(), n.payee, n.amount_approved, n.category)
    return session.execute(stmt.where(n.id == any_ids(ids))).all() if ids else []


def notice_display_rows(session: Session, *, limit: int = NOTICE_LIST_LIMIT, compact: bool = False) -> list[Row]:
    """列表装配的只读投影；JSON 原件仍由原解码器处理，包括历史转义值。"""
    n = PaymentNotice
    stmt = select(n.id, n.doc_date, n.bill_no, _bill_name_fields() if compact else n.fields, n.project_name, n.category,
                  n.biz_type, n.payee, n.input_by, n.amount_approved, n.stat_settle, n.stat_paid,
                  n.approve_status, n.excluded, n.exclude_source, n.i8_revoked, n.is_manual,
                  n.ownership_id, n.jc_supplier, n.planned_pay_method, n.missing_in_i8)
    return list(session.execute(_notice_list_window(stmt, limit)))


def reconcile_missing_notices(
    session: Session,
    *,
    returned_ph_ids: set[str],
    start_date: str | None,
    end_date: str | None,
) -> list[dict]:
    """核对本次完整抓取范围内在上游消失的付款通知书：仅打标、绝不物理删除；重抓再出现自动消标。"""
    if returned_ph_ids:
        reappeared = session.scalars(
            select(PaymentNotice).where(
                PaymentNotice.ph_id == any_(literal(sorted(returned_ph_ids))),
                PaymentNotice.missing_in_i8.is_(True),
            )
        ).all()
        for row in reappeared:
            if str(row.ph_id or "").strip() in returned_ph_ids:
                row.missing_in_i8 = False

    if not returned_ph_ids:
        session.flush()
        return []

    stmt = select(PaymentNotice).where(
        PaymentNotice.is_manual.is_(False),
        PaymentNotice.excluded.is_(False),
        PaymentNotice.i8_revoked.is_(False),
        PaymentNotice.ph_id != "",
    )
    if start_date and end_date:
        stmt = stmt.where(PaymentNotice.doc_date >= start_date, PaymentNotice.doc_date <= end_date)
    stmt = stmt.order_by(PaymentNotice.doc_date, PaymentNotice.id)

    missing_items: list[dict] = []
    for row in session.scalars(stmt).all():
        ph_id = str(row.ph_id or "").strip()
        if (
            not ph_id
            or ph_id.startswith("MANUAL-")
            or bool(getattr(row, "is_manual", False))
            or bool(getattr(row, "excluded", False))
            or bool(getattr(row, "i8_revoked", False))
        ):
            continue
        if start_date and end_date and not (start_date <= str(row.doc_date or "") <= end_date):
            continue
        if ph_id in returned_ph_ids:
            if row.missing_in_i8:
                row.missing_in_i8 = False
            continue
        row.missing_in_i8 = True
        missing_items.append({
            "notice_id": int(row.id),
            "bill_no": str(row.bill_no or ""),
            "doc_date": str(row.doc_date or ""),
            "bill_name": str((row.fields or {}).get("BillName") or ""),
            "project_name": str(row.project_name or ""),
            "payee": str(row.payee or ""),
            "amount_approved": format(to_money(row.amount_approved), ".2f"),
        })
    session.flush()
    return missing_items


def notice_rows(session: Session, *, limit: int = NOTICE_LIST_LIMIT) -> list[PaymentNotice]:
    """展示范围内的完整通知书实体（剔除/撤单行也返回），供需要原始字段的调用方。

    ⚠️ 剔除与撤单行的「默认隐藏」是**筛选层**的事（`list_view.filter_rows`），不是取数层 ——
       取数层必须给全，否则计数与「分类 = 剔除」视图都算不出来。
    """
    return list(session.execute(_notice_list_window(select(PaymentNotice), limit)).scalars().all())


def upsert_notice(session: Session, *, ph_id: str, **fields) -> PaymentNotice:
    """按 `ph_id` 幂等 upsert。再次导入只覆盖自动字段（切片 1 无手动行，整行可覆盖）。"""
    existing = get_notice_by_ph_id(session, ph_id)
    if existing is None:
        existing = PaymentNotice(ph_id=ph_id)
        session.add(existing)
    for key, value in fields.items():
        if hasattr(existing, key):
            setattr(existing, key, value)
    existing.fetched_at = datetime.now()
    session.flush()
    return existing


def restore_stat_paid_auto(session: Session, notice: PaymentNotice, *, changed_by: str, total) -> None:
    """追加恢复事件，保留全部人工留痕；金额由付款域的唯一重算出口写入。"""
    from datetime import datetime
    from app.mod03_notice.domain import F_STAT_PAID_AUTO
    add_stat_trace(session, StatTrace(
        notice_id=notice.id, field=F_STAT_PAID_AUTO,
        before=notice.stat_paid, after=total,
        changed_by=changed_by, changed_at=datetime.now(),
        note="撤销付款时恢复按有效流水自动算",
    ))


def all_notice_rows(session: Session) -> list[PaymentNotice]:
    """完整通知书事实输入，含剔除/撤单，按id升序，不受列表上限影响。"""
    return list(session.execute(select(PaymentNotice).order_by(PaymentNotice.id.asc())).scalars().all())


def debt_notice_rows(session: Session, *, project_id: int | None = None) -> list[Row]:
    """欠款事实窄投影；项目台账仅读指定归属，其余读者保留全量顺序。"""
    stmt = select(
        PaymentNotice.id, PaymentNotice.doc_date, PaymentNotice.category,
        PaymentNotice.stat_settle, PaymentNotice.stat_paid,
        PaymentNotice.excluded, PaymentNotice.ownership_id, PaymentNotice.payee,
    ).order_by(PaymentNotice.id.asc())
    if project_id is not None:
        stmt = stmt.where(PaymentNotice.ownership_id == project_id)
    return list(session.execute(stmt))


def mechanical_settlement_rows(session: Session, *, project_ids: list[int], from_date: str) -> list[Row]:
    n = PaymentNotice
    stmt = select(
        n.id, n.bill_no, n.doc_date, n.ownership_id, n.payee, n.stat_settle, n.approve_status,
        _bill_name_fields(), n.excluded, n.amount_approved,
        case(
            (n.i8_revoked, 'i8 已撤单'),
            (n.exclude_source == EXCLUDE_BY_MANUAL, '人工批量剔除'),
            (n.exclude_source == EXCLUDE_BY_RULE, '规则命中'),
            else_='已剔除（来源未标记）',
        ).label('exclude_reason'),
    ).where(
        n.ownership_id.in_(project_ids), n.category == 'mechanical', n.doc_date >= from_date,
    ).order_by(n.doc_date, n.id)
    return list(session.execute(stmt))


def stat_paid_of_many(session: Session, ids: list[int]) -> dict[int, Decimal | None]:
    """批量统计付款事实，窄投影保持原SQL读值，不复用会话中的旧ORM属性。"""
    if not ids:
        return {}
    stmt = select(PaymentNotice.id, PaymentNotice.stat_paid).where(PaymentNotice.id.in_(ids))
    return {int(nid): amount for nid, amount in session.execute(stmt).all()}
