"""收发结存按核算年月刷新，抓取前检查报表登记。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.db import session_scope
from app.mod01_projects import service as P1S
from app.mod02_i8.fetch_task import CONFIRM_TOKEN, KICK_WARNING
from app.mod02_i8.report_fetch import build_month_plan, run_monthly_report_fetch
from app.mod07_setl import importer
from app.mod07_setl.repository import upsert_month

TABLE = "setl_detail"
SPEC_KEY = "setl"


def build_plan(year_month: str) -> dict:
    return build_month_plan(year_month)


def _parse(content: bytes, ym: str) -> tuple[list[dict], None]:
    return importer.parse_rows(content, ym=ym), None


def _persist(s: Session, ym: str, rows: list[dict], _ctx: None) -> tuple[dict, dict, dict]:
    stats = upsert_month(s, ym=ym, rows=rows, covered_warehouses=P1S.export_warehouses(s))
    return stats, {}, {}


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
        require_ready=True,
        parse=_parse,
        persist=_persist,
        session_scope=session_scope,
    )


__all__ = ["TABLE", "SPEC_KEY", "CONFIRM_TOKEN", "KICK_WARNING",
           "build_plan", "run_fetch"]
