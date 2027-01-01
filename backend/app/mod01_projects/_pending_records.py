"""从最近的运行记录读取待人工处理清单。"""

from collections.abc import Callable

from sqlalchemy.orm import Session


def latest_run_pending(
    session: Session,
    *,
    run_type: str,
    limit: int,
    match_target: Callable[[str], bool],
    record_key: str,
    require_key: bool,
) -> dict:
    from app import project_lifecycle_registry as LIFECYCLE
    recs = LIFECYCLE.get_recent_run_records(session, run_type=run_type, limit=limit)
    # M09Session 不处理 order_by，显式按记录 id 倒序扫描。
    for r in sorted(recs, key=lambda x: getattr(x, "id", 0) or 0, reverse=True):
        if not match_target(getattr(r, "target", "")):
            continue
        detail = getattr(r, "detail", None) or {}
        if require_key and record_key not in detail:
            continue
        started = getattr(r, "started_at", None)
        return {
            "found": True,
            "items": [dict(x) for x in (detail.get(record_key) or [])],
            "target": str(getattr(r, "target", "") or ""),
            "at": started.isoformat(sep=" ", timespec="seconds") if started else "",
            "run_record_id": getattr(r, "id", None),
        }
    return {"found": False, "items": [], "target": "", "at": "", "run_record_id": None}
