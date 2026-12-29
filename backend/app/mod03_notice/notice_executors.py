"""通知书抓取落库与打印批次共用的单据、版式和执行记录。"""

from __future__ import annotations

import re
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.db import session_scope
from app.core.errors import AppError, MustReportError, human_reason
from app.core.logging import get_logger
from app.core.money import to_money
from app.mod01_projects.domain import (
    OwnershipDecision,
    needs_archive,
    resolve_ownership,
)
from app.mod01_projects import service as P1S
from app.mod02_i8.browser_relay import open_i8_client
from app.mod02_i8.client import I8Client, I8OnlineConflictError, serialize_fetch
from app.mod02_i8.fetch_receipt import fetch_receipt
from app.mod02_i8.notice_source import NoticeDetailFetcher, NoticeFetcher
from app.mod02_i8.payable_source import fetch_payables
from app.mod02_i8.service import create_run_record, finish_run_record
from app.mod03_notice.domain import StatTrace
from app.mod03_notice.classify import DEFAULT_RULES, Placement, decide_placement, rows_needing_ownership
from app.mod03_notice.fetch_changes import (
    CreatedNoticeItem, ExcludedNoticeItem, NoticeChangeItem, NoticeFetchChanges, UpdatedNoticeItem,
)
from app.mod03_notice.fetch_period import NoticeFetchPeriod, parse_notice_fetch_period
from app.mod03_notice.merge import MergePlan, apply_placement_to_new, plan_merge
from app.mod03_notice.models import PaymentNotice
from app.mod03_notice.notice_manual_actions import is_manual_row
from app.mod03_notice.repository import (
    fetch_detail,
    lock_fetched_notices,
    get_notices_by_ids,
    notice_as_dict,
    reconcile_missing_notices,
    stat_trace_index_of,
    upsert_notice,
)
from app.mod03_notice.rules_repository import effective_rules
from app.mod03_notice.schemas import FetchJobStage, FetchResponse, FilteredNoticeOut
from app.mod03_notice.service import MODE_PRINT, BatchResult
from app.mod03_notice.print.design import DesignFetcher
from app.mod03_notice.print.render import PdfRenderer
from app.mod03_notice.print.signatures import SignatureStore

logger = get_logger()
_STANDARD_BILL_NO = re.compile(r"FKTZS\d{4}(?:0[1-9]|1[0-2])\d{4}", re.ASCII)


class _PrintDetails(NoticeDetailFetcher):
    def fetch_info(self, ph_id: str) -> dict:
        info = super().fetch_info(ph_id)
        if not info:
            raise MustReportError("i8 未返回通知书单头。")
        return info


def load_batch_notices(ids: tuple[int, ...]) -> list[PaymentNotice]:
    with session_scope() as session:
        found = {notice.id: notice for notice in get_notices_by_ids(session, list(ids))}
    return [found.get(notice_id) or PaymentNotice(id=notice_id, bill_no="单据不存在") for notice_id in ids]


def partition_printable_notices(
    notices: list[PaymentNotice],
) -> tuple[list[PaymentNotice], list[FilteredNoticeOut]]:
    eligible = []
    filtered = []
    for notice in notices:
        raw_bill_no = str(notice.bill_no or "")
        bill_no = raw_bill_no.strip()
        if is_manual_row(notice):
            reason = "手工付款通知书不支持按 i8 版式打印或导出 PDF"
        elif not _STANDARD_BILL_NO.fullmatch(raw_bill_no):
            reason = "单号非标准付款通知书格式（须为 FKTZS+6位年月+4位序号）"
        else:
            eligible.append(notice)
            continue
        filtered.append(FilteredNoticeOut(notice_id=notice.id, bill_no=bill_no, reason=reason))
    return eligible, filtered


def load_printable_notices(ids: tuple[int, ...]) -> tuple[list[PaymentNotice], list[FilteredNoticeOut]]:
    eligible, filtered = partition_printable_notices(load_batch_notices(ids))
    if not eligible:
        items = "；".join(
            f"{item.bill_no or f'单号缺失（ID {item.notice_id}）'}：{item.reason}" for item in filtered
        )
        raise MustReportError(
            f"所选通知书均已过滤，无法打印或导出 PDF。{items}",
            detail={"filtered_items": [item.model_dump() for item in filtered]},
        )
    return eligible, filtered


@contextmanager
def batch_resources(owner: str):
    """Keep the client, reads and PDF renderer in the caller's thread and i8 scope."""
    with ExitStack() as stack:
        client = stack.enter_context(closing(open_i8_client(owner=owner)))
        renderer = None

        def _get_renderer():
            nonlocal renderer
            if renderer is None:
                renderer = stack.enter_context(closing(PdfRenderer()))
            return renderer

        def render(html: str) -> bytes:
            return _get_renderer().render_html_to_pdf(html)

        def render_typst(doc) -> bytes:
            return _get_renderer().render_typst_to_pdf(doc)

        resources: dict[str, object] = {
            "design_fetcher": DesignFetcher(client),
            "detail_fetcher": _PrintDetails(client),
            "signature_store": SignatureStore(client),
            "render_pdf": render,
        }
        if hasattr(PdfRenderer, "render_typst_to_pdf"):
            resources["render_typst"] = render_typst
        yield resources


def persist_batch_run(result: BatchResult, started: datetime) -> None:
    _persist_run(
        run_type="print" if result.mode == MODE_PRINT else "export_pdf",
        target=",".join(item.bill_no for item in result.outcomes)[:512],
        result=result, started=started,
    )


@dataclass(frozen=True)
class FetchedNoticeWrite:
    notice: PaymentNotice
    placement: Placement | None = None
    merge: MergePlan | None = None


@dataclass(frozen=True)
class SavedNoticeBatch:
    result: FetchResponse
    match_ids: list[int]


FetchProgress = Callable[[Session, FetchJobStage, FetchResponse, NoticeFetchChanges | None], None]


def apply_fetched_row(session, row: dict, *, existing: PaymentNotice | None,
                      ownership_id: int | None, rules, traces: list[StatTrace] | None) -> FetchedNoticeWrite:
    """落一条通知书，保留原归属和人工字段。"""
    if existing is None:
        placement = decide_placement(row, rules=rules if rules is not None else DEFAULT_RULES)
        notice = upsert_notice(session, **apply_placement_to_new(placement, row, ownership_id=ownership_id))
        return FetchedNoticeWrite(notice, placement=placement)

    plan = plan_merge(notice_as_dict(existing), row, traces, notice_id=existing.id)
    for key, value in plan.values.items():
        setattr(existing, key, value)
    if "fields" in plan.values:
        flag_modified(existing, "fields")
    existing.missing_in_i8 = False
    existing.fetched_at = datetime.now()
    if plan.alerts:
        logger.warning(
            "再次导入提醒（单 {}）：{}", existing.bill_no or existing.ph_id, "；".join(plan.alerts)
        )
    return FetchedNoticeWrite(existing, merge=plan)


def _fetch_and_save(period: NoticeFetchPeriod, client: I8Client, progress: FetchProgress | None) -> SavedNoticeBatch:
    t0 = datetime.now()
    target = f"付款通知书 {period.value}"
    fetcher = NoticeFetcher(client)
    try:
        rows = (fetcher.fetch_month(period.value) if period.mode == "month" else
                fetcher.fetch_period(period.start_date, period.end_date))
    except I8OnlineConflictError:
        raise
    except Exception as exc:
        with session_scope() as session:
            rec = create_run_record(session, run_type="fetch", target=target, total=0, started_at=t0)
            finish_run_record(
                session, rec, status="failed", success=0, fail=0, detail=fetch_detail(),
                error_message=exc.message if isinstance(exc, AppError) else human_reason("付款通知书抓取失败", exc),
            )
        raise

    if progress is not None:
        with session_scope() as session:
            progress(session, "saving_notices", FetchResponse(year_month=period.value, fetched=len(rows), upserted=0), None)

    # 同一份规则用于归属筛选和写入。规则剔除行无需先确定归属。
    with session_scope() as session:
        rules = effective_rules(session)
    need_own = rows_needing_ownership(rows, rules)   # `[(原序号, 行)]` —— 剔除行已被排除

    def _judge() -> list[tuple[int, dict, OwnershipDecision]]:
        """对 `need_own` 跑一遍归属判定（**每次都读最新档案** —— 建档后要重判）。"""
        with session_scope() as session:
            projects = P1S.all_projects(session)
            return [
                (
                    i,
                    row,
                    resolve_ownership(
                        name_full=str(row.get("project_name") or ""),
                        doc_name=str((row.get("fields") or {}).get("BillName") or ""),
                        projects=projects,
                    ),
                )
                for i, row in need_own
            ]

    judged = _judge()

    # 补建档沿用本次会话，建档成功后再按最新档案判断归属。
    if needs_archive([d for _, _, d in judged]):
        from app.mod01_projects.sync_service import sync_and_archive          # noqa: PLC0415
        from app.mod02_i8.router import get_common_project_rows, get_warehouse_rows  # noqa: PLC0415

        cp_loader = get_common_project_rows()
        wh_loader = get_warehouse_rows()
        online_conflict = None

        def load_for_archive(loader):
            nonlocal online_conflict
            try:
                return loader(False, client)
            except I8OnlineConflictError as exc:
                online_conflict = exc
                raise

        with session_scope() as session:
            archive_out = sync_and_archive(
                session,
                load_common=lambda: load_for_archive(cp_loader),
                load_warehouses=lambda: load_for_archive(wh_loader),
            )
            if online_conflict is not None:
                raise online_conflict
        if not archive_out.get("degraded"):
            judged = _judge()

    ignored_indices = {i for i, _, d in judged if not d.settled}
    ignored = [
        {
            "project_name": str(r.get("project_name") or ""),
            "doc_name": str((r.get("fields") or {}).get("BillName") or ""),
            "bill_no": str(r.get("bill_no") or ""),
            "kind": d.kind,
            "shell_id": d.shell_id,
            "reason": d.reason,
        }
        for _, r, d in judged if not d.settled
    ]
    accepted = [(i, row) for i, row in enumerate(rows) if i not in ignored_indices]

    # 行序号 → 有效行归属；剔除行写入后尝试非阻断回填，不参与整批校验。
    ownership_of: dict[int, int | None] = {i: d.target_id for i, _, d in judged}

    returned_ph_ids = {str(r.get("ph_id") or "").strip() for r in rows if str(r.get("ph_id") or "").strip()}
    with session_scope() as session:
        saved_rows = _save_fetched_rows(session, accepted, ownership_of, rules)
        missing_items = reconcile_missing_notices(
            session,
            returned_ph_ids=returned_ph_ids,
            start_date=period.start_date,
            end_date=period.end_date,
        )
        changes = saved_rows.changes
        created, updated, excluded = len(changes.created), len(changes.updated), len(changes.excluded)
        rec = create_run_record(session, run_type="fetch", target=target, total=len(rows), started_at=t0)
        finish_run_record(
            session, rec, status="partial" if ignored else "success",
            success=saved_rows.saved, fail=len(ignored),
            detail=fetch_detail(created=created, updated=updated, total=len(rows),
                                excluded=excluded, ownership_filled=saved_rows.ownership_filled,
                                missing_in_i8=len(missing_items), missing_in_i8_items=missing_items[:200],
                                reason="ownership_unsettled" if ignored else "", unresolved=ignored),
            error_message=f"已忽略 {len(ignored)} 条归属未确定的单据，所选范围数据尚未导齐" if ignored else "",
        )
        result = FetchResponse(
            year_month=period.value, fetched=len(rows), upserted=created + updated,
            notices_saved=True, has_change_details=True, saved=saved_rows.saved, created=created, updated=updated,
            ignored=ignored, ignored_count=len(ignored), unresolved=len(ignored), excluded=excluded,
            missing_in_i8=len(missing_items), missing_in_i8_items=missing_items[:200],
            receipt=fetch_receipt(rec),
        )
        if progress is not None:
            progress(session, "matching_jc", result, changes)
    return SavedNoticeBatch(result, saved_rows.match_ids)


@dataclass(frozen=True)
class NoticesWritten:
    saved: int
    changes: NoticeFetchChanges
    ownership_filled: int
    match_ids: list[int]


def _save_fetched_rows(session: Session, rows: list[tuple[int, dict]], ownership_of: dict[int, int | None],
                       rules) -> NoticesWritten:
    from app.mod03_notice.notice_actions import refill_ownership

    existing = lock_fetched_notices(session, list({row["ph_id"] for _, row in rows}))
    traces = stat_trace_index_of(session, [notice.id for notice in existing.values()])
    changes = NoticeFetchChanges()
    touched = {}
    for index, row in rows:
        ph_id = row["ph_id"]
        previous = existing.get(ph_id)
        write = apply_fetched_row(
            session, row, existing=previous, ownership_id=ownership_of.get(index), rules=rules,
            traces=traces.get(previous.id) if previous is not None else None,
        )
        notice = write.notice
        existing[ph_id] = touched[notice.id] = notice
        if write.placement is not None or (write.merge is not None and write.merge.business_changed):
            _record_notice_change(changes, write)

    refill = refill_ownership(session, [n.id for n in touched.values() if n.excluded and n.ownership_id is None])
    match_ids = sorted(n.id for n in touched.values() if n.category == "jc")
    return NoticesWritten(len(touched), changes, len(refill.filled), match_ids)


def _record_notice_change(changes: NoticeFetchChanges, write: FetchedNoticeWrite) -> None:
    n = write.notice
    base = NoticeChangeItem(notice_id=n.id, bill_no=n.bill_no, doc_date=n.doc_date,
                            bill_name=str((n.fields or {}).get("BillName") or ""),
                            project_name=n.project_name, payee=n.payee).model_dump()
    if write.placement is not None:
        amount = str(to_money(n.amount_approved))
        changes.created.append(CreatedNoticeItem(**base, amount_approved=amount,
                                                approve_status=n.approve_status, excluded=write.placement.excluded))
        rule = write.placement.matched_rule
        if write.placement.excluded and rule is not None:
            changes.excluded.append(ExcludedNoticeItem(**base, amount_approved=amount, rule_kind=rule.kind,
                                                      rule_label=rule.label, matched_values=write.placement.matched_values))
    elif write.merge is not None:
        changes.updated.append(UpdatedNoticeItem(**base, changes=write.merge.field_changes,
                                                alerts=write.merge.structured_alerts))


def run_notice_fetch(period: NoticeFetchPeriod | str, client: I8Client, *, progress: FetchProgress | None = None) -> FetchResponse:
    from app import payment_enrichment_registry as jc

    period = parse_notice_fetch_period(period) if isinstance(period, str) else period
    with serialize_fetch("payment_notice"):
        saved = _fetch_and_save(period, client, progress)
    result = saved.result
    payables = None
    match_ids = saved.match_ids
    try:
        if match_ids:
            with session_scope() as session:
                initial = jc.auto_link_plan(session, match_ids)
            match_ids = [row.notice_id for row in initial if row.outcome.bucket != "skipped"]
            if any(row.outcome.rule_code == "payable_required" for row in initial):
                try:
                    payables = fetch_payables(client)
                except Exception as exc:
                    message = exc.message if isinstance(exc, AppError) else human_reason("读取采购应付失败", exc)
                    result = result.model_copy(update={"payable_source_failed": True, "payable_source_error": message})
        return _match_saved_notices(match_ids, result, payables, progress)
    except Exception as exc:
        message = exc.message if isinstance(exc, AppError) else human_reason("自动关联集采合同失败", exc)
        result = result.model_copy(update={"matching_error": message})
        if progress is not None:
            with session_scope() as session:
                progress(session, "failed", result, None)
        return result


def _match_saved_notices(
    ids: list[int], result: FetchResponse, payables: list[dict] | None, progress: FetchProgress | None,
) -> FetchResponse:
    from app import payment_enrichment_registry as jc

    with session_scope() as session:
        matches = jc.auto_link_plan(session, ids, payables,
                                    payable_source_failed=result.payable_source_failed, for_update=True)
        review = [row.as_row() for row in matches if row.outcome.bucket == "needs_review"]
        ready = [row for row in matches if row.outcome.target is not None]
        selections = [
            jc.make_link_selection(row.notice_id, row.outcome.target.contract_id, row.expected_amount,
                                   row.expected_jc_supplier, row.expected_warehouse_key, row.outcome.target.supplier_name)
            for row in ready
        ]
        linked = []
        applied = jc.act_auto_link(session, selections)
        for row, write in zip(ready, applied["rows"], strict=True):
            detail = row.as_row()
            if write["contract_id"] is not None:
                linked.append(detail)
            else:
                review.append(detail | {
                    "bucket": "needs_review", "rule_code": "local_facts_changed", "reason": write["reason"],
                    "candidates": [detail["target"] | {"selectable": False}], "target": None,
                })
        completed = result.model_copy(update={
            "auto_linked_items": linked, "auto_linked": len(linked),
            "manual_review_items": review, "manual_review": len(review),
        })
        if progress is not None:
            progress(session, "completed", completed, None)
    return completed


def _persist_run(*, run_type: str, target: str, result: BatchResult,
                 started: datetime | None = None) -> None:
    """落一条执行记录。

    ⚠️⚠️ `started` = 本次动作**开始前**的时刻（调用方取）——
       本函数是**做完才被调**的 ⇒ 不传 ⇒ `started_at` 与 `finished_at` 同刻、**耗时恒 0**
       （用户 2026-09-20 实测「耗时一直是 0 秒」的根因，详见 `mod02_i8.repository.create_run_record`）。
    """
    detail = {
        "items": [
            {
                "notice_id": o.notice_id,
                "bill_no": o.bill_no,
                "ok": o.ok,
                "unverified": o.unverified,
                "reason": o.reason,
                "pdf_path": o.pdf_path,
                **o.receipt_fields(),
            }
            for o in result.outcomes
        ]
    }
    status = "partial" if result.unknown else (
        "success" if not result.failed else ("partial" if result.success else "failed")
    )
    messages = []
    if result.failed:
        messages.append("未产出单号：" + "、".join(result.unprinted_bill_nos))
    if result.unknown:
        messages.append("结果待核实：" + "、".join(item.bill_no for item in result.unknown))
    error_message = "；".join(messages)
    with session_scope() as session:
        rec = create_run_record(session, run_type=run_type, target=target, total=result.total,
                                started_at=started)
        finish_run_record(
            session,
            rec,
            status=status,
            success=len(result.success),
            fail=len(result.failed),
            detail=detail,
            error_message=error_message,
        )
