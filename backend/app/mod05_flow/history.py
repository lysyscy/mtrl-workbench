"""历史台账直接填表；2025-12起保留正常统计。"""
from __future__ import annotations

from decimal import Decimal
from hashlib import sha256
import json
import re

from app.core.errors import MustReportError
from app.core.money import MoneyError, ZERO, amount_text, to_money
from app.mod01_projects import service as projects
from . import repository as repo
from .domain import HISTORY_CUTOFF, NoticeDebtView, OpeningView
from .models import CATEGORY_MATERIAL, CATEGORY_MECH, OpeningBalance

MECHANICAL_SETTLEMENT_OVERRIDE = "month_override"


def kind(row):
    entry_kind = row.entry_kind or "manual"
    return "month" if entry_kind == MECHANICAL_SETTLEMENT_OVERRIDE else entry_kind


def digest(values):
    return sha256(json.dumps(values, default=str, ensure_ascii=False).encode()).hexdigest()


def record_token(row):
    return digest([getattr(row, key) for key in
                   ("id", "project_id", "category", "entry_kind", "cutoff_ym",
                    "settle_amount", "paid_amount", "remark")])


def cell_token(project_id, category, month, settle, paid, remark, record_id=None):
    return digest([project_id, category, month, str(to_money(settle)), str(to_money(paid)), remark, record_id])


def month_overrides(records: list[OpeningBalance]) -> dict[tuple[int | None, str, str], OpeningBalance]:
    return {(r.project_id, r.category, r.cutoff_ym): r for r in records if kind(r) == "month"}


def month_settlement_override(row: OpeningBalance) -> Decimal | None:
    if row.category == CATEGORY_MECH and (
        row.entry_kind != MECHANICAL_SETTLEMENT_OVERRIDE or row.cutoff_ym > HISTORY_CUTOFF
    ):
        return None
    return to_money(row.settle_amount)


def adjustments(
    records: list[OpeningBalance], rows: list[NoticeDebtView],
    mech_by_month: dict[int, dict[str, Decimal]],
) -> list[OpeningView]:
    """独立行全额计入，月份覆盖只计与基础金额的差额。"""
    overrides = month_overrides(records)
    notice_totals = dict.fromkeys(overrides, (ZERO, ZERO))
    for notice in rows:
        key = (notice.ownership_id, notice.category, notice.doc_date[:7])
        if not notice.excluded and key in notice_totals:
            settle, paid = notice_totals[key]
            notice_totals[key] = settle + notice.debt_settlement, paid + notice.pay_stat
    result = []
    for row in records:
        settle, paid = to_money(row.settle_amount), to_money(row.paid_amount)
        if kind(row) == "month":
            key = (row.project_id, row.category, row.cutoff_ym)
            if overrides[key] is not row:
                continue
            base_settle, base_paid = notice_totals[key]
            if row.category == CATEGORY_MECH and row.project_id is not None and row.cutoff_ym <= HISTORY_CUTOFF:
                base_settle = mech_by_month.get(row.project_id, {}).get(row.cutoff_ym, ZERO)
            override = month_settlement_override(row)
            settle = ZERO if override is None else override - base_settle
            paid -= base_paid
        result.append(OpeningView(row.category, row.project_id, row.cutoff_ym, settle, paid, int(row.id)))
    return result


def money(value):
    try:
        result = to_money(amount_text(value))
    except (MoneyError, ArithmeticError, ValueError):
        raise MustReportError("请填写有效金额") from None
    if abs(result) >= Decimal("10000000000000000"):
        raise MustReportError("金额过大，请核对")
    return result


def save(session, data, token=""):
    from .service import build_ledger
    project_id, category, month = int(data["project_id"]), data["category"], str(data["cutoff_ym"])
    project = projects.get_project(session, project_id, for_update=True)
    if project is None or project.project_type == "shell":
        raise MustReportError("请选择已有的非壳项目")
    if category not in (CATEGORY_MATERIAL, CATEGORY_MECH):
        raise MustReportError("请选择辅材或机械")
    if not re.fullmatch(r"[1-9]\d{3}-(0[1-9]|1[0-2])", month) or month > HISTORY_CUTOFF:
        raise MustReportError("只能修改2025-11及以前的历史月份")
    entry_kind = data.get("entry_kind", "manual")
    if entry_kind not in ("manual", "month") or (category == CATEGORY_MECH and entry_kind != "month"):
        raise MustReportError("机械请直接修改已有历史月份")
    row = repo.get_opening(session, data["id"]) if data.get("id") else None
    if data.get("id") and (row is None or row.project_id != project_id or row.category != category
                           or kind(row) != entry_kind):
        raise MustReportError("历史记录已变化，请刷新后重试")
    current = None
    if entry_kind == "month":
        ledger = build_ledger(session, project_id=project_id)
        side = next(s for s in ledger["sides"] if s["category"] == category)
        current = next((r for r in side["rows"] if r["row_kind"] == "month" and r["month"] == month), None)
        if current is None or current["token"] != token or current["record_id"] != data.get("id"):
            raise MustReportError("这一行已变化，请刷新后重试")
    elif row is not None and record_token(row) != token:
        raise MustReportError("这一行已变化，请刷新后重试")
    settle, paid = money(data["settle_amount"]), money(data["paid_amount"])
    if row is None:
        row = OpeningBalance(project_id=project_id, category=category, entry_kind=entry_kind)
    if category == CATEGORY_MECH and current is not None:
        if settle != to_money(current["other_expense"]):
            row.entry_kind = MECHANICAL_SETTLEMENT_OVERRIDE
        if row.entry_kind != MECHANICAL_SETTLEMENT_OVERRIDE:
            settle = ZERO
    row.cutoff_ym, row.settle_amount, row.paid_amount = month, settle, paid
    row.remark = str(data.get("remark", "")).strip()
    session.add(row)
    session.flush()
    return {"ok": True, "id": row.id, "message": "台账已保存"}


def delete(session, record_id, token):
    row = session.get(OpeningBalance, record_id, with_for_update=True)
    if row is None or kind(row) != "manual" or record_token(row) != token:
        raise MustReportError("这一行已变化，请刷新后重试")
    session.delete(row)
    return {"ok": True, "message": "历史行已删除"}
