"""Database-backed row change audit context and retention."""
from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, String, delete, event, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapped, Session, mapped_column

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.db import Base

AUDIT_EXCLUDED_TABLES: frozenset[str] = frozenset({
    "audit_log", "oil_invoice_original", "user_account",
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
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, server_default=func.now(), index=True)


actor_context: ContextVar[str] = ContextVar("audit_actor", default="")
request_id_context: ContextVar[str] = ContextVar("audit_request_id", default="")
route_context: ContextVar[str] = ContextVar("audit_route", default="")

# Filled by models_registry after every ORM model has been imported.
AUDIT_TABLES: tuple[str, ...] = ()

_SET_AUDIT_CONFIG_SQL = text(
    "SELECT set_config('app.actor', :actor, true),"
    " set_config('app.request_id', :request_id, true),"
    " set_config('app.route', :route, true)"
)


def refresh_audit_tables() -> tuple[str, ...]:
    global AUDIT_TABLES
    AUDIT_TABLES = tuple(sorted(set(Base.metadata.tables) - AUDIT_EXCLUDED_TABLES))
    return AUDIT_TABLES


def set_audit_context(*, actor: str | None = None, request_id: str | None = None, route: str | None = None) -> None:
    actor_context.set((actor or "")[:128])
    request_id_context.set((request_id or "")[:64])
    route_context.set((route or "")[:256])


def _audit_params() -> dict[str, str]:
    return {
        "actor": actor_context.get() or "system",
        "request_id": request_id_context.get() or "system",
        "route": route_context.get(),
    }


def _has_audit_context() -> bool:
    return bool(actor_context.get() or request_id_context.get() or route_context.get())


def apply_connection_audit_context(connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    has_ctx = _has_audit_context()
    if not has_ctx and not connection.info.get("_audit_context_dirty"):
        return
    connection.execute(_SET_AUDIT_CONFIG_SQL, _audit_params())
    connection.info["_audit_context_dirty"] = has_ctx


@event.listens_for(Session, "after_begin")
def _on_session_after_begin(_session: Session, _transaction: object, connection: Connection) -> None:
    apply_connection_audit_context(connection)


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _on_session_tx_end(session: Session) -> None:
    if session.bind is not None and isinstance(session.bind, Connection) and not session.bind.in_transaction():
        session.bind.info.pop("_audit_context_dirty", None)


def install_audit_context(app) -> None:
    app.add_middleware(_AuditContext)


class _AuditContext:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from app.core import session as SESS

        actor = SESS.current_name() or ""
        rid = scope.get("state", {}).get("request_id", "") or Headers(scope=scope).get("X-Request-ID") or ""
        path = scope.get("path", "")
        tokens = (
            actor_context.set(str(actor)[:128]),
            request_id_context.set(str(rid)[:64]),
            route_context.set(path[:256]),
        )
        try:
            await self.app(scope, receive, send)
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
