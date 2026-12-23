"""PostgreSQL trigger audit behavior and classification guards."""
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core import audit
from app.core.db import Base
from app.mod13_oilcard.invoice_retirement import purge_expired
from app.mod13_oilcard.models import OilInvoiceRetirement
from app.mod01_projects.models import Project


def test_every_orm_table_is_classified():
    audit.refresh_audit_tables()
    assert not (set(Base.metadata.tables) - (set(audit.AUDIT_TABLES) | set(audit.AUDIT_EXCLUDED_TABLES)))


def test_row_changes_capture_context_and_skip_noop(rollback_db):
    audit.set_audit_context(actor="audit-test", request_id="req-audit", route="/audit-test")
    with Session(rollback_db, autoflush=False, expire_on_commit=False) as session:
        audit.apply_session_audit_context(session)
        row = Project(project_type="normal", name_full="audit-row", warehouse_name="__audit_row__", disp="audit")
        session.add(row)
        session.flush()
        created_id = row.id
        row.name_full = "audit-row-updated"
        session.flush()
        row.name_full = "audit-row-updated"
        session.flush()
        session.delete(row)
        session.flush()
        logs = list(session.scalars(select(audit.AuditLog).where(audit.AuditLog.table_name == "project").order_by(audit.AuditLog.id)))
    assert [entry.action for entry in logs[-3:]] == ["INSERT", "UPDATE", "DELETE"]
    assert all(entry.actor == "audit-test" and entry.request_id == "req-audit" and entry.route == "/audit-test" for entry in logs[-3:])
    assert logs[-2].before_data is not None
    assert logs[-2].after_data is not None
    assert logs[-2].before_data["name_full"] == "audit-row"
    assert logs[-2].after_data["name_full"] == "audit-row-updated"
    assert logs[-1].row_pk == str(created_id)
    assert logs[-1].txid


def test_excluded_tables_have_no_audit_trigger(rollback_db):
    with Session(rollback_db) as session:
        names = set(session.scalars(text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'user_account'::regclass")))
    assert not any(name.startswith("audit_") for name in names)


def test_purge_expired_audit_logs(rollback_db):
    with Session(rollback_db, autoflush=False) as session:
        session.add_all([
            audit.AuditLog(txid=1, table_name="project", row_pk="old", action="UPDATE", actor="system", request_id="r", route="", created_at=datetime.now() - timedelta(days=181)),
            audit.AuditLog(txid=2, table_name="project", row_pk="new", action="UPDATE", actor="system", request_id="r", route="", created_at=datetime.now() - timedelta(days=1)),
        ])
        session.flush()
    audit.purge_expired_audit_logs(180)
    with Session(rollback_db, autoflush=False) as session:
        rows = list(session.scalars(select(audit.AuditLog).where(audit.AuditLog.row_pk.in_(["old", "new"]))))
    assert [row.row_pk for row in rows] == ["new"]

def test_oil_retirement_uses_thirty_day_grace(rollback_db):
    with Session(rollback_db, autoflush=False) as session:
        session.add_all([
            OilInvoiceRetirement(invoice_id=910001, deleted_at=datetime.now() - timedelta(days=31)),
            OilInvoiceRetirement(invoice_id=910002, deleted_at=datetime.now() - timedelta(days=29)),
        ])
        session.flush()
    purge_expired()
    with Session(rollback_db, autoflush=False) as session:
        kept = set(session.scalars(select(OilInvoiceRetirement.invoice_id)))
    assert kept == {910002}
