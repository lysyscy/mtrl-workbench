"""执行记录的包间读写出口；标记解释留在业务域。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.mod02_i8.models import RunRecord


def create_run_record(session: Session, *, run_type: str, target: str, started_at: datetime | None,
                      total: int = 0) -> RunRecord:
    from app.mod02_i8 import repository
    return repository.create_run_record(session, run_type=run_type, target=target, total=total,
                                        started_at=started_at)


def finish_run_record(session: Session, rec: RunRecord, *, status: str, success: int, fail: int,
                      detail: dict, error_message: str = "") -> None:
    from app.mod02_i8 import repository
    return repository.finish_run_record(session, rec, status=status, success=success, fail=fail,
                                        detail=detail, error_message=error_message)


def recent_records(session, *, run_type: str, limit: int):
    from app.mod02_i8 import repository
    return repository.recent_records(session, run_type=run_type, limit=limit)


def marked_fetch(session, marker: str, *, run_id: int):
    from app.mod02_i8 import repository
    return repository.marked_fetch(session, marker, run_id=run_id)


def save_run_record(session, *, started_at, **values):
    """包间写出口：一次抓取的结果与失败独立留底。"""
    from app.mod02_i8 import repository
    return repository.save_run_record(session, started_at=started_at, **values)
