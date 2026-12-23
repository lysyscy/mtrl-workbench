"""Database-backed row change audit context and retention."""
from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import BigInteger, DateTime, Index, String, delete, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, Session

from app.core.db import Base

AUDIT_EXCLUDED_TABLES: frozenset[str] = frozenset({
    "audit_log", "operation_history", "oil_invoice_original", "user_account",
    "oil_delivery_link", "inv_detail", "setl_detail", "run_record", "app_setting_log",
    "flow_revoke_log", "notice_stat_log", "project_field_log", "notice_fetch_job",
    "jc_subtable_operation", "oil_invoice_retirement", "alembic_version",
})

class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_table_row", "table_name", "row_pk"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    txid: Mapped[int] = mapped_column(BigInteger, index=True)
    table_name: Mapped[str] = mapped_column(String(64))
    row_pk: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(128))
    request_id: Mapped[str] = mapped_column(String(64))
    route: Mapped[str] = mapped_column(String(256))
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

actor_context: ContextVar[str] = ContextVar("audit_actor", default="system")
request_id_context: ContextVar[str] = ContextVar("audit_request_id", default="system")
route_context: ContextVar[str] = ContextVar("audit_route", default="")

# Filled by models_registry after every ORM model has been imported.
AUDIT_TABLES: tuple[str, ...] = ()

def refresh_audit_tables() -> tuple[str, ...]:
    global AUDIT_TABLES
    AUDIT_TABLES = tuple(sorted(set(Base.metadata.tables) - AUDIT_EXCLUDED_TABLES))
    return AUDIT_TABLES

def set_audit_context(*, actor: str | None = None, request_id: str | None = None, route: str | None = None) -> None:
    actor_context.set((actor or "system")[:128])
    request_id_context.set((request_id or "system")[:64])
    route_context.set((route or "")[:256])

def apply_session_audit_context(session: Session) -> None:
    session.execute(
        text(
            "SELECT set_config('app.actor', :actor, true),"
            " set_config('app.request_id', :request_id, true),"
            " set_config('app.route', :route, true)"
        ),
        {
            "actor": actor_context.get(),
            "request_id": request_id_context.get(),
            "route": route_context.get(),
        },
    )


def install_audit_context(app) -> None:
    @app.middleware("http")
    async def audit_context_middleware(request, call_next):
        from app.core import session as SESS

        actor = SESS.read(request.cookies.get(SESS.COOKIE_NAME)) or SESS.current_name() or "system"
        rid = request.headers.get("X-Request-ID") or uuid4().hex[:12]
        tokens = (
            actor_context.set(str(actor)[:128]),
            request_id_context.set(rid[:64]),
            route_context.set(request.url.path[:256]),
        )
        try:
            return await call_next(request)
        finally:
            actor_context.reset(tokens[0])
            request_id_context.reset(tokens[1])
            route_context.reset(tokens[2])

def purge_expired_audit_logs(retention_days: int = 180) -> int:
    from app.core.db import session_scope
    cutoff = datetime.now() - timedelta(days=retention_days)
    total = 0
    with session_scope() as session:
        session.connection().exec_driver_sql("SET LOCAL statement_timeout = '10s'")
        while True:
            ids = list(session.scalars(select(AuditLog.id).where(AuditLog.created_at < cutoff).order_by(AuditLog.id).limit(1000)))
            if not ids:
                break
            session.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
            total += len(ids)
            if len(ids) < 1000:
                break
    return total
