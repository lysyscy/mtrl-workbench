"""单月报表抓取。同表锁持续到应用事务提交，外部读取和解析期间不占用数据库连接。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import session_scope as default_session_scope
from app.core.errors import MustReportError
from app.core.identity import current_operator
from app.core.session import current_name
from app.mod01_projects import service as P1S
from app.mod01_projects.pending import record_detail
from app.mod01_projects.recovery import (
    recover_unknown_warehouses,
    unknown_warehouses,
    warehouse_snapshot_loader,
)
from app.mod02_i8 import fetch_task, report_export
from app.mod02_i8.browser_relay import open_i8_client
from app.mod02_i8.browser_session import StrictSessionStopped
from app.mod02_i8.client import I8OnlineConflictError, serialize_fetch
from app.mod02_i8.fetch_receipt import fetch_receipt
from app.mod02_i8.fetch_task import KICK_WARNING
from app.mod02_i8.service import save_run_record
from app.mod02_i8.sources import load_warehouse_rows


def build_month_plan(year_month: str) -> dict:
    y1, m1, y2, m2 = report_export.single_month(year_month)
    return {"ym": f"{int(y1):04d}-{int(m1):02d}", "start": (y1, m1), "end": (y2, m2)}


def run_monthly_report_fetch(
    *,
    table: str,
    spec_key: str,
    year_month: str,
    confirmed: bool,
    parse: Callable[[bytes, str], tuple[list[dict], Any]],
    persist: Callable[[Session, str, list[dict], Any], tuple[dict, dict, dict]],
    operator: str = "",
    client_factory=None,
    export=None,
    require_ready: bool = False,
    session_scope=default_session_scope,
) -> dict:
    t0 = datetime.now()
    plan = build_month_plan(year_month)
    if not confirmed:
        raise MustReportError(f"抓取前必须二次确认：{KICK_WARNING}")

    with session_scope() as s:
        ids = P1S.export_phids(s)
    if require_ready:
        report_export.require_ready(spec_key)
    operator = operator or current_operator()
    client_factory = client_factory or (lambda: open_i8_client(owner=current_name()))
    export = export or (lambda c, ym, ids_: report_export.export(
        c, spec_key=spec_key, year_month=ym, proj_ids=ids_))

    target = f"{spec_key} {plan['ym']}（{len(ids.split(','))} 个项目）"
    with ExitStack() as batch:
        try:
            batch.enter_context(serialize_fetch(table))
            client = client_factory()
            try:
                content = export(client, plan["ym"], ids)
                wh_rows = load_warehouse_rows(client)
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
            rows, parsed_ctx = parse(content, plan["ym"])
        except (StrictSessionStopped, I8OnlineConflictError):
            raise
        except Exception as exc:
            message = exc.message if isinstance(exc, MustReportError) else fetch_task.degrade_no_manual(exc)["message"]
            with session_scope() as s:
                run = save_run_record(s, **fetch_task.fetch_record_payload(
                    object_desc=target, success=0, fail=1,
                    error_message=f"{type(exc).__name__}: {exc}"),
                    detail=record_detail(), operator=operator, started_at=t0)
            return {"ok": False, "degraded": True, "message": message,
                    "ym": plan["ym"], "run_record_id": getattr(run, "id", None)}

        with session_scope() as s:
            if not rows:
                run = save_run_record(s, **fetch_task.fetch_record_payload(
                    object_desc=target, success=0, fail=0),
                    detail={**record_detail(), "report_empty": True}, operator=operator,
                    started_at=t0)
                return {"ok": False, "degraded": False, "empty": True, "ym": plan["ym"],
                        "message": (f"{plan['ym']} 的导出里**一行明细都没有** ⇒ **未改动本地数据**"
                                    "（不拿空结果去清已有数据）—— 请核对导出条件后再抓。"),
                        "run_record_id": getattr(run, "id", None)}

            stats, extra_detail, extra_result = persist(s, plan["ym"], rows, parsed_ctx)
            unknown = unknown_warehouses(s, rows)
            recovery_result = recover_unknown_warehouses(
                s, unknown_wh=unknown, load_warehouse_rows=warehouse_snapshot_loader(wh_rows), operator=operator)
            run = save_run_record(s, **fetch_task.fetch_record_payload(
                object_desc=target, success=len(rows), fail=0),
                detail={
                    **record_detail(recovery_result.get("unresolved_items")),
                    "report_stats": stats,
                    **extra_detail,
                    "report_recovery": {
                        "promote": recovery_result.get("promote"), "create": recovery_result.get("create"),
                        "unsettled": recovery_result.get("unresolved"),
                    },
                    "report_warning": recovery_result.get("message", "") if recovery_result.get("degraded") else "",
                }, operator=operator,
                started_at=t0)
            return {"ok": True, "degraded": False, "ym": plan["ym"], "rows": len(rows),
                    "stats": stats, **extra_result, "unknown_warehouses": unknown, "recovery": recovery_result,
                    "run_record_id": getattr(run, "id", None), "receipt": fetch_receipt(run)}
