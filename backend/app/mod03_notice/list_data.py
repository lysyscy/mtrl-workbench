"""付款通知书查询与列表数据投影。"""

from __future__ import annotations

from app.core.money import to_money
from app.core.period import default_period
from app.mod03_notice.list_view import (
    NoticeFilters,
    build_rows,
    count_rows,
    filter_rows,
)
from app.mod03_notice.list_page import sort_rows
from app.core.payment_contracts import PAY_STATUS_PAID

# ⚠️ 默认年月的**口径键** —— 必须是 `period.default_period()` 认得的付款侧键（"notice"），
#    不是控件标识 "nt"。§9.2：付款域类表默认 = **当月**（此前误传 "nt" ⇒ 落到"上月"分支）。
PERIOD_DEFAULT_KEY = "notice"


def _amt(value) -> str:
    """列表里的金额：**千分位 ＋ 2 位小数**（零值显示 `0.00`）。

    ⚠️ 与打印件的「零值金额格留空」（§4.2.5 / 001-10）**故意不同** —— 列表上留空会看不出"是不是没数"。
    """
    try:
        return f"{to_money(value):,.2f}"
    except Exception:  # noqa: BLE001
        return str(value or "")


def _row_dict(row) -> dict:
    """组装列表显示值及其原始通知书行。"""
    from app.mod03_notice.notice_actions import category_name

    return {
        "notice_id": row.notice_id,
        "link_count": row.link_count,
        "doc_date": row.doc_date,
        "bill_no": row.bill_no,
        "project_display": row.project_display or row.project_name,
        "category_label": category_name(row.category),
        "bill_name": row.bill_name,
        "biz_type": row.biz_type,
        "payee": row.payee,
        # ⭐ 2026-09-19（`M5-5`）：不再是空占位 —— 该字段已随 M5 落地（人工录入 / 匹配确认，不受导入覆盖）
        # ⚠️ **直取、不得 `getattr(..., "")` 兜空**：兜空会把「`NoticeRow` 漏装该字段」变成**静默空串** ——
        #    症状是页面上供应商恒空、点「采用」反而把已匹配上的值清空（漏了也不报错，最难查）。
        "jc_supplier": str(row.jc_supplier or ""),
        "planned_pay_method": row.planned_pay_method,
        "input_by": row.input_by,
        "amount_approved_text": _amt(row.amount_approved),
        "pay_amount_text": _amt(row.pay_amount),
        "amount_paid_text": _amt(row.amount_paid),
        "stat_settle_text": _amt(row.stat_settle),
        "stat_paid_text": _amt(row.stat_paid),
        "approve_status": row.approve_status,
        "pay_status": "已付清" if row.pay_status == PAY_STATUS_PAID else "未付清",
        "_row": row,
    }


def build_page_data(
    session,
    *,
    filters: NoticeFilters | None = None,
    sort_col: str = "",
    sort_dir: int = 0,
    flows_of=None,
    links_of=None,
    traces_of=None,
    notice_ids: list[int] | None = None,
) -> dict:
    """组装付款通知书列表与导出共用的行和计数。"""
    f = filters or NoticeFilters(period=default_period(PERIOD_DEFAULT_KEY))
    options = {} if notice_ids is None else {"notice_ids": notice_ids}
    rows = build_rows(session, flows_of=flows_of, links_of=links_of, traces_of=traces_of, **options)
    shown = filter_rows(rows, f, project_key=lambda r: r.ownership_id)
    counters = count_rows(rows, shown)

    records = [_row_dict(r) for r in shown]
    if sort_col:
        records = sort_rows(records, column=sort_col, direction=sort_dir)

    return {"rows": records, "counters": counters}


__all__ = ["PERIOD_DEFAULT_KEY", "build_page_data"]
