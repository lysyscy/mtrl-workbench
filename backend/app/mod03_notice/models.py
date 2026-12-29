"""付款通知书（`MOD-03`）。

⚠️ **运行记录（`RunRecord`）已移出本模块** —— 它属 `MOD-02`（抓取/打印的执行记录），
   现定义在 `app.mod02_i8.models`（表名不变、迁移不动）。

依据：
- 《说明书》§4.2.3（分类三类）· §4.2.5（四个金额字段 + 两统计字段）· §4.2.6（手动新增行）
  · §4.2.7（再次导入的合并 / i8 已撤单）· §4.4.2（付款状态判定基准 = 审批金额）
- §9.3（留痕范围：**只**统计两金额 / 调整单 / 项目全名与状态）
- 金额列 **一律** `MONEY`（`numeric(18,2)`，§3.2 全站唯一出口），**不得**自写 Numeric

设计注记（最容易做错的三处）：
1. ⭐ **「三个金额字段」＋ 一个派生列**：唯一 i8 源字段 = **审批金额**；两个旁路 = 统计结算金额 / 统计付款金额；
   列表上的「付款金额」= **派生列**「审批金额 − 已付金额」，可会话级覆盖、**不落库**（`domain.derived_pay_amount`）。
   ⚠️ 原「**付款金额（源）**」（`pay_amount_src`）**已于 2026-09-16 取消**（i8 申请金额与审批金额恒等、零消费点，§4.2.5）。
   ⭐ 「统计付款金额」的**默认值 = 已付金额（有效流水汇总）**（§4.4.7，2026-09-16 起）。
2. **「是否手改」不设状态位** —— 唯一事实来源 = `NoticeStatLog` 的留痕（§4.2.7；副本必然静默过期）。
3. **剔除来源（`exclude_source`）必须区分**：「恢复剔除」**只恢复人工批量剔除**的行，
   规则命中的剔除不因人工操作而放开（要放开只能改规则配置，§4.2.2）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSON_DOC, MONEY
from app.mod03_notice.schemas import FetchJobStage, FetchJobStatus

# 剔除来源（§4.2.2）
EXCLUDE_NONE = ""                 # 未剔除
EXCLUDE_BY_RULE = "rule"          # 规则命中自动剔除
EXCLUDE_BY_MANUAL = "manual"      # 人工批量剔除（⭐ 2026-10-08 用户裁定：**与规则命中的一样**可被「恢复剔除」放开）


class PaymentNotice(Base):
    """付款通知书。

    - `ph_id`：i8 单据主键（唯一，幂等落库键）
    - `bill_type`：两类版式分流依据 —— `mechanical`（机械类）/ `material`（辅材·集采类）
    - `doc_date`：**单据日期** —— 归月、筛选、归集的**同一条时间轴**（§4.5.4）
    - `fields`：取数时的**原始记录**（列表接口字段，渲染时**打底**用）。
      ⚠️ 版式渲染的正式数据来自 `getInfo` / `getDetInfo` / `getFlowHisForPrint`（见 `print/fields.py`）；
      **签名不落库** —— 渲染时现场从流程接口取（`sign_nodes` / `signatures` 两列已于 2026-09-15 清理）
    """

    __tablename__ = "payment_notice"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ph_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    bill_no: Mapped[str] = mapped_column(String(64), index=True, default="")
    bill_type: Mapped[str] = mapped_column(String(32), index=True, default="material")
    project_name: Mapped[str] = mapped_column(String(255), default="")
    approve_status: Mapped[str] = mapped_column(String(32), default="")
    amount_approved: Mapped[Decimal] = mapped_column(MONEY, default=0)
    amount_paid: Mapped[Decimal] = mapped_column(MONEY, default=0)
    fields: Mapped[dict] = mapped_column(JSON_DOC, default=dict)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    # ---------------- M3 切片 3：付款域字段 ----------------
    doc_date: Mapped[str] = mapped_column(String(10), index=True, default="")   # 单据日期（归月依据）

    biz_type: Mapped[str] = mapped_column(String(64), default="")   # 业务类型（剔除规则 / 分类规则① 用）
    payee: Mapped[str] = mapped_column(String(255), default="")     # 收款单位（分类规则② 用）
    input_by: Mapped[str] = mapped_column(String(64), default="")   # 录入人（剔除规则命中值）

    category: Mapped[str] = mapped_column(String(16), index=True, default="")   # 分类（material/mechanical/jc）
    excluded: Mapped[bool] = mapped_column(Boolean, index=True, default=False)  # 剔除标记（默认隐藏）
    exclude_source: Mapped[str] = mapped_column(String(16), default=EXCLUDE_NONE)

    # 手动新增行（§4.2.6）：**只对手动行开放编辑 / 删除**；i8 抓取回来的行恒为 False（源数据只读）
    # ⚠️ 手动行的 `ph_id` 带 `MANUAL-` 前缀、**不是 i8 单据**（见 `notice_manual_actions.MANUAL_PH_PREFIX`）
    is_manual: Mapped[bool] = mapped_column(Boolean, index=True, default=False)

    # ⚠️ 原「**付款金额（源）**」（`pay_amount_src`）**已于 2026-09-16 取消**（§4.2.5）——
    #    唯一 i8 源字段 = `amount_approved`（审批金额，见上）；不要再加回这个字段。
    # 两个**旁路统计**字段（可手改、上限 = 审批金额、留痕、不被导入覆盖）
    #   ⭐ 「统计付款金额」默认值 = **已付金额（有效流水汇总）**（§4.4.7）
    stat_settle: Mapped[Decimal] = mapped_column(MONEY, default=0)
    stat_paid: Mapped[Decimal] = mapped_column(MONEY, default=0)

    # i8 已撤单（§4.2.7）：保留可查 + 退出全部统计 + 默认隐藏；**有牵涉则硬拦**（不许静默退出）
    i8_revoked: Mapped[bool] = mapped_column(Boolean, index=True, default=False)
    revoked_joint: Mapped[bool] = mapped_column(Boolean, default=False)

    # 归属（§2.5.1）：付款通知书行必须回答"这笔钱属于哪个具体小微"
    ownership_id: Mapped[int | None] = mapped_column(
        ForeignKey("project.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # ---------------- M5 切片 5：集采域字段（`MOD-11` 的付款域一侧） ----------------
    #: ⭐ **集采实际供应商**（§6.6.3 · 判据 `ACC-JC-PAY-001` 族）：i8 **不提供**该字段 ⇒
    #:   只能**人工录入**（或由「供应商自动匹配」预填后经人确认 —— ⛔ 自动预填**不静默落库**）。
    #:   它是两件事的**关联锚点**：①「按供应商统计欠款」② 集采台账付款引用的**候选收窄**。
    #:   ⚠️ **不受再次导入覆盖**（i8 源数据里没有它 ⇒ 被覆盖就等于抹掉人工劳动）⇒ 已并入 `merge.PROTECTED`。
    #: ⚠️ `server_default` 是**给存量行**的（迁移要带它，否则已有数据的库加 `NOT NULL` 列会 NotNullViolation）。
    jc_supplier: Mapped[str] = mapped_column(String(128), default="", server_default="")
    jc_auto_link_blocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # 拟付款方式由核对后确认写入；空值沿用付款计划，重抓不覆盖。
    planned_pay_method: Mapped[str] = mapped_column(String(32), default="", server_default="")
    missing_in_i8: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class NoticeFetchJob(Base):
    __tablename__ = "notice_fetch_job"
    __table_args__ = (
        Index("uq_notice_fetch_job_running", "account", unique=True,
              postgresql_where=text("status = 'running'")),
        Index("ix_notice_fetch_job_unacknowledged", "account", "id",
              postgresql_where=text("acknowledged_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account: Mapped[str] = mapped_column(String(64))
    year_month: Mapped[str] = mapped_column(String(32))
    status: Mapped[FetchJobStatus] = mapped_column(String(16))
    stage: Mapped[FetchJobStage] = mapped_column(String(24))
    stage_label: Mapped[str] = mapped_column(String(64))
    boot_id: Mapped[str] = mapped_column(String(32))
    result_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    changes_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True, deferred=True)
    error_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime)


class NoticeStatLog(Base):
    """统计金额手改**留痕**（§4.5.3 · §9.3）—— 改前值 / 改后值 / 改动人 / 时间。

    ⚠️ 本表同时是「**是否手改**」的**唯一事实来源**（§4.2.7 再导入合并的判据）：
       不另开 `edited` 之类的状态位 —— 同一件事存两份，副本必然静默过期。

    ⚠️ 人工调整与恢复自动均追加状态事件；不删旧人工留痕、不另存模式位。
    """
    __tablename__ = "notice_stat_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notice_id: Mapped[int] = mapped_column(
        ForeignKey("payment_notice.id", ondelete="CASCADE"), index=True
    )
    field: Mapped[str] = mapped_column(String(32), index=True)      # stat_settle / stat_paid / stat_paid_auto（恢复事件）
    before_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)  # 改前值
    after_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)   # 改后值
    changed_by: Mapped[str] = mapped_column(String(64), default="")  # 改动人
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)   # 时间
    note: Mapped[str] = mapped_column(String(512), default="")


class ExcludeRuleRow(Base):
    """**剔除规则的落库行**（§4.2.2 · 系统配置）—— `TAIL-40`。

    ⚠️ 与 `classify.ExcludeRule`（判定用的**不可变值对象**）**有意分开**：
       本类只管"存"（可变、有 `id`、有业务含义列）；判定一律由 `rules_repository` 转成
       `ExcludeRule` 后交给 `classify.match_exclude_rule`（**唯一判定出口**，⛔ 不分叉）。

    ⚠️ **命中值分隔符 = 全角 `｜`**（《说明书》§4.2.2 表内写法，与原型演示常量同款）；
       ⚠️ **解析时半角 `|` 也认**（手输常见）—— 写入统一规整成全角（唯一写法）。

    ⚠️ 配置类数据 ⇒ **硬删、不留痕**（§9.4）—— 与 `AppSetting` 的留痕**有意不同**。

    ⚠️ **本站不重算历史**：改规则**不改**已产生的剔除标记（§4.2.2）⇒ 本表无需版本 / 生效时间戳。
    """

    __tablename__ = "exclude_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32), index=True, server_default="")
    values: Mapped[str] = mapped_column(String(512), server_default="")     # 命中值原文（全角 ｜ 分隔）
    meaning: Mapped[str] = mapped_column(String(256), server_default="")    # 业务含义（**纯展示**，不参与判定）
    ord: Mapped[int] = mapped_column(Integer, server_default="0")           # 行序（同 §4.2.2 表序）
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
