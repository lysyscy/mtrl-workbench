"""MOD-03 API 出入参（切片 1 最小）。

⚠️ 这里的字段只服务「打印 / 仅导出 PDF / 打印机设置」三条入口，**不含业务取值**。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.schema_types import ApiResponseBase, MoneyStr


PrintMode = Literal["print", "pdf"]
PrintStage = Literal["connecting", "preparing", "dispatching", "done"]
PrintStatus = Literal["running", "ready", "failed", "complete"]


class BatchRequest(BaseModel):
    """批量操作请求。

    ⚠️ `ids` 来自**系统内勾选**（单选 = 1 个元素、多选 = N 个元素）——
    **不接受文件 / 手输清单**（001-09 / PDF-001-01）。
    """

    ids: list[int] = Field(..., min_length=1, description="系统内勾选的单据 id（单选或多选）")
    mode: PrintMode = Field("print", description="print=批量打印；pdf=只导出 PDF")
    session_mode: str = ""
    device_id: str = ""
    kick_token: str = ""
    expected_account: str | None = None


class DeliveryAttemptOut(BaseModel):
    channel: str
    status: Literal["accepted", "failed", "unknown"]
    job_id: int | None = None
    job_state: int | None = None
    reason: str


class DeliveryFields(BaseModel):
    channel: str = ""
    job_id: int | None = None
    job_state: int | None = None
    attempts: list[DeliveryAttemptOut] = Field(default_factory=list)


class ItemOutcomeOut(DeliveryFields):
    delivery_status: Literal["pending", "accepted", "failed", "unknown"] = "pending"
    notice_id: int
    bill_no: str
    ok: bool
    unverified: bool = Field(
        False,
        description="**已投递但无法核实**（`ok=True` 时为「说不清」）—— ⚠️ 它不是失败：报失败会让人重复打印",
    )
    reason: str = ""
    pdf_path: str = ""
    download_url: str = ""


class FilteredNoticeOut(BaseModel):
    notice_id: int
    bill_no: str
    reason: str


class BatchResponse(BaseModel):
    mode: str
    total: int
    success: int
    failed: int
    unknown: int = 0
    unprinted_bill_nos: list[str] = Field(default_factory=list, description="未产出单据的单号（001-07 / PDF-001-06）")
    batch_dir: str = ""
    items: list[ItemOutcomeOut] = Field(default_factory=list)
    filtered_items: list[FilteredNoticeOut] = Field(default_factory=list)


class PreparationItemOut(DeliveryFields):
    delivery_status: Literal["pending", "in_flight", "accepted", "failed", "unknown"] = "pending"
    notice_id: int
    bill_no: str
    status: Literal["pending", "preparing", "prepared", "failed", "skipped"]
    reason: str = ""


class PrintDispatchRequest(BaseModel):
    mode: Literal["auto", "ipp", "driver", "raw"] | None = Field(None, description="省略时沿用设置；ipp 可为本批指定 IPP。")
    printer_uri: str | None = None


class A4BlockOut(BaseModel):
    code: Literal["a4_blocked"] = "a4_blocked"
    reason: str
    can_switch_channel: bool = True
    export_action: str
    attempts: list[DeliveryAttemptOut]


class PrintBatchExportOut(BaseModel):
    download_url: str


class PrintBatchOut(BaseModel):
    batch_id: str
    mode: PrintMode
    ids: tuple[int, ...]
    stage: PrintStage
    status: PrintStatus
    total: int
    prepared_count: int
    dispatch_processed_count: int
    dispatched_count: int
    current_bill_no: str = ""
    failed_bill_no: str = ""
    failed_notice_id: int | None = None
    reason: str = ""
    session_stopped: bool = False
    kick_token: str = ""
    items: list[PreparationItemOut]
    filtered_items: list[FilteredNoticeOut] = Field(default_factory=list)
    result: BatchResponse | None = None
    a4_blocked: A4BlockOut | None = None


class FetchRequest(BaseModel):
    """按核算年月抓取付款通知书（D4 最小取数 · 纯手动触发）。"""

    year_month: str = Field(..., description="核算年月，形如 2026-08")
    expected_account: str | None = None
    allow_kick: bool = False
    session_mode: str = Field("", description="必选：工作台直连 http 或浏览器已有会话 browser")
    device_id: str = Field("", description="浏览器模式必传：本页面的连接标识（不是账号，不是凭据）")
    kick_token: str = ""


# --------------------------------------------------------------- 链路 C 弹窗（`TAIL-29`-② ④）


class SmallCandidateOut(BaseModel):
    """候选具体小微（弹窗逐行显示）。⚠️ 写操作一律按 **`id`** 定位，⛔ 不用全名反查。"""

    id: int
    disp: str = ""
    warehouse_name: str = ""
    keywords: list[str] = []
    status: str = ""


class UnresolvedItemOut(BaseModel):
    """一条「归属未走完」的记录 —— 链路口径：**弹窗的全部输入**。"""

    project_name: str = ""
    doc_name: str = ""
    bill_no: str = ""
    kind: str = ""
    shell_id: int | None = None
    reason: str = ""
    candidates: list[SmallCandidateOut] = []


class FetchResponse(BaseModel):
    year_month: str
    fetched: int
    upserted: int
    ignored: list[UnresolvedItemOut] = Field(default_factory=list)
    receipt: dict | None = None
    notices_saved: bool = False
    has_change_details: bool = False
    saved: int = 0
    created: int = 0
    updated: int = 0
    ignored_count: int = 0
    excluded: int = 0
    unresolved: int = 0
    missing_in_i8: int = 0
    missing_in_i8_items: list[dict] = Field(default_factory=list)
    auto_linked: int = 0
    auto_linked_items: list[dict] = Field(default_factory=list)
    manual_review: int = 0
    manual_review_items: list[dict] = Field(default_factory=list)
    payable_source_failed: bool = False
    payable_source_error: str = ""
    fetch_error: str = ""
    matching_error: str = ""


FetchJobStatus = Literal["running", "completed", "failed"]
FetchJobStage = Literal["fetching_notices", "saving_notices", "matching_jc", "completed", "failed"]


class FetchJobOut(BaseModel):
    id: int
    account: str
    year_month: str
    status: FetchJobStatus
    stage: FetchJobStage
    stage_label: str
    result: FetchResponse | None
    error_message: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    acknowledged_at: datetime | None


class UnresolvedResponse(BaseModel):
    """最近一次「归属未走完」的抓取 ⇒ **未命中清单**。

    ⛔ 这里**不暂存整批数据**（用户 2026-09-18 裁定 `B`：补完关键词**再抓一次**）。
    """

    items: list[UnresolvedItemOut] = []


class AssignRequest(BaseModel):
    """补词 / 选小微（链路 C 弹窗提交，形态与原型 `ownOk` 一致）。

    - **选已有小微** ⇒ `small_id` ＋ `keyword`（关键词**必须出现在单据名里**）
    - **属于新小微** ⇒ `shell_id` ＋ `new_small_name` ＋ `keyword`
    """

    doc_name: str = ""
    keyword: str = ""
    small_id: int | None = None
    shell_id: int | None = None
    new_small_name: str = ""


class AssignResponse(BaseModel):
    ok: bool = False
    message: str = ""


class WarehouseCheckRequest(BaseModel):
    """兜底前先查 i8 仓库名单（TAIL-39）。"""

    warehouse_name: str = ""
    session_mode: str = Field("", description="http＝工作台直连；browser＝浏览器已有会话")
    device_id: str = Field("", description="浏览器方式必传：本页面的连接标识")
    kick_token: str = ""


class WarehouseCheckOut(BaseModel):
    """查一次的结果 —— ⚠️ 四态要分清（禁静默）：
    `found` 真 = 名单里有它 ｜ `found` 假且**没降级** = 名单里确实没有 ｜ `degraded` 真 = **没取到名单**（≠ 没有）。
    """

    warehouse_name: str
    found: bool = False
    owners: list[str] = []
    total: int = 0
    degraded: bool = False
    from_cache: bool = Field(False, description="这份结论用的是**上一次抓到的名单**（⛔ 不是刚抓的）")
    cached_at: str = Field("", description="上面那份缓存的抓取时间（`from_cache` 为真时必须一起说给用户）")
    message: str = ""


class PrinterSettingRequest(BaseModel):
    printer_ipp_url: str = Field(..., description="打印机地址，形如 ipp://192.168.5.248")
    print_mode: str | None = Field(None, description="从旧通道切换时明确指定 ipp。")


class PrinterSettingResponse(BaseModel):
    printer_ipp_url: str
    print_mode: str
    # Older open clients require this string to display both printer and template settings.
    printer_name: str = ""


class NoticeListFiltersOut(ApiResponseBase):
    period: str
    project_ids: list[str]
    category: str
    approve_status: str
    pay_status: str


class NoticeListCountersOut(ApiResponseBase):
    shown: int
    effective: int
    excluded: int
    revoked: int
    excluded_by: dict[str, int]
    text: str


class NoticeItemOut(ApiResponseBase):
    notice_id: int
    doc_date: str
    bill_no: str
    project_display: str
    project_name: str
    ownership_id: int | None = None
    category: str
    category_label: str
    bill_name: str
    biz_type: str
    payee: str
    jc_supplier: str
    planned_pay_method: str
    input_by: str
    amount_approved_text: str
    pay_amount_text: str
    amount_paid_text: str
    stat_settle_text: str
    stat_paid_text: str
    approve_status: str
    pay_status: str
    pay_block_reason: str
    is_excluded: bool
    exclude_source: str
    exclude_rule_hint: str
    jc_contract_warning: str
    jc_link_warning: str = ""
    is_revoked: bool
    is_manual: bool
    edited_fields: list[str]
    amount_approved: MoneyStr
    amount_paid: MoneyStr
    pay_amount: MoneyStr
    stat_settle: MoneyStr
    stat_paid: MoneyStr
    has_effective_flow: bool
    has_any_flow: bool
    link_count: int = 0
    has_link: bool
    is_overpaid: bool
    missing_in_i8: bool = False


class NoticeListResponse(ApiResponseBase):
    filters: NoticeListFiltersOut
    counters: NoticeListCountersOut
    payment_methods: list[str]
    items: list[NoticeItemOut]


class NoticePaymentPreviewResponse(ApiResponseBase):
    payment_methods: list[str]
    items: list[NoticeItemOut]


class NoticeAmountActionResponse(ApiResponseBase):
    ok: bool
    changed: bool
    message: str
    notice_id: int | None = None
    field: str | None = None
    before: MoneyStr | None = None
    after: MoneyStr | None = None
    label: str | None = None


class NoticeCategoryActionResponse(ApiResponseBase):
    code: str | None = None
    detail: dict[str, int] | None = None
    ok: bool
    changed: list[int]
    message: str
    category: str | None = None
    warning: str | None = None


class NoticeBatchPayFlowOut(ApiResponseBase):
    notice_id: int
    flow_no: str
    amount: MoneyStr
    pay_date: str
    pay_method: str
    remark: str


class NoticeBatchPayResponse(ApiResponseBase):
    ok: bool
    created: list[int]
    message: str
    count: int | None = None
    flows: list[NoticeBatchPayFlowOut] | None = None
