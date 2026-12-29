"""库存单据明细按核算年月和仓库刷新，源文件另存供透视导出。"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects import service as P1S
from app.mod02_i8 import source_cache
from app.mod02_i8.fetch_task import CONFIRM_TOKEN, KICK_WARNING
from app.mod02_i8.report_fetch import build_month_plan, run_monthly_report_fetch
from app.mod08_inv import importer
from app.mod08_inv.repository import list_details, upsert_details

logger = logging.getLogger(__name__)

TABLE = "inv_detail"
SPEC_KEY = "inv"


def build_plan(year_month: str) -> dict:
    return build_month_plan(year_month)


def group_by_scope(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """按「**核算年月 ＋ 仓库名**」分组（幂等刷新的范围）。"""
    out: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = (str(row.get("ym") or ""), str(row.get("warehouse_name") or ""))
        out.setdefault(key, []).append(row)
    return out


def _parse(content: bytes, ym: str) -> tuple[list[dict], dict[tuple[str, str], list[dict]]]:
    rows = importer.parse_rows(content)
    groups = group_by_scope(rows)
    unexpected = sorted({month for month, _ in groups if month != ym})
    if unexpected:
        raise MustReportError(f"请求核算月 {ym}，导出含范围外月份：{'、'.join(unexpected)}")
    try:
        source_cache.save(SPEC_KEY, ym, content)
    except OSError as cache_exc:
        logger.warning("i8 源文件存档失败（不影响抓取）：%s", cache_exc)
    return rows, groups


def _persist(
    s: Session, ym: str, _rows: list[dict], groups: dict[tuple[str, str], list[dict]],
) -> tuple[dict, dict, dict]:
    stats = {"inserted": 0, "updated": 0, "deleted": 0, "kept_with_adjustment": 0}
    kept_items: list[dict] = []
    for (_, warehouse), group in groups.items():
        part = upsert_details(s, ym=ym, warehouse=warehouse, rows=group, kept_items=kept_items)
        for k in stats:
            stats[k] += part[k]

    covered_whs = P1S.export_warehouses(s)
    present_whs = {warehouse for _, warehouse in groups}
    existing_whs = {str(d.warehouse_name or "") for d in list_details(s, ym=ym)
                    if str(d.ym or "") == ym and str(d.warehouse_name or "")}
    for warehouse in sorted((existing_whs & covered_whs) - present_whs):
        part = upsert_details(s, ym=ym, warehouse=warehouse, rows=[], kept_items=kept_items)
        for k in stats:
            stats[k] += part[k]

    extra = {"kept_adjustment_items": kept_items[:200]}
    return stats, extra, extra


def run_fetch(
    *,
    year_month: str,
    confirmed: bool,
    operator: str = "",
    client_factory=None,
    export=None,
) -> dict:
    return run_monthly_report_fetch(
        table=TABLE,
        spec_key=SPEC_KEY,
        year_month=year_month,
        confirmed=confirmed,
        operator=operator,
        client_factory=client_factory,
        export=export,
        parse=_parse,
        persist=_persist,
        session_scope=session_scope,
    )


__all__ = ["TABLE", "SPEC_KEY", "CONFIRM_TOKEN", "KICK_WARNING",
           "build_plan", "group_by_scope", "run_fetch"]
