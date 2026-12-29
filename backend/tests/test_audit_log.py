"""PostgreSQL trigger audit behavior and classification guards."""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

import app.models_registry  # noqa: F401
from app.core import audit, db
from app.core import session as SESS
from app.core.db import Base
from app.mod01_projects.models import Project
from app.mod03_notice.models import PaymentNotice
from app.mod06_proc.models import ProcCompanyRentalHistory
from app.mod13_oilcard.invoice_retirement import purge_expired
from app.mod13_oilcard.models import OilInvoiceRetirement
from app.mod14_config.models import AppSetting
from tests._auth import TestClient


@pytest.fixture(autouse=True)
def _reset_audit_context():
    audit.set_audit_context()
    try:
        yield
    finally:
        audit.set_audit_context()


def test_every_orm_table_is_classified():
    audit.refresh_audit_tables()
    orm_tables = set(Base.metadata.tables)
    unclassified = sorted(orm_tables - (set(audit.AUDIT_TABLES) | set(audit.AUDIT_EXCLUDED_TABLES)))
    assert not unclassified, (
        f"ORM 表未归类到审计或排除清单：{unclassified}（请核对 backend/app/core/audit.py）"
    )
    stale_excluded = sorted(set(audit.AUDIT_EXCLUDED_TABLES) - orm_tables - {"alembic_version"})
    assert not stale_excluded, (
        f"AUDIT_EXCLUDED_TABLES 残留已退役/不存在的表：{stale_excluded}"
        "（请从 backend/app/core/audit.py 的 AUDIT_EXCLUDED_TABLES 删除）"
    )


def test_audited_orm_tables_use_jsonb_not_plain_json():
    """Offline guard: PostgreSQL audit triggers compare `OLD IS DISTINCT FROM NEW`, which fails on plain `json`."""
    from sqlalchemy import JSON as SA_JSON
    from sqlalchemy.dialects import postgresql

    audit.refresh_audit_tables()
    pg_dialect = postgresql.dialect()
    bad_cols: list[str] = []
    for table_name in sorted(audit.AUDIT_TABLES):
        table = Base.metadata.tables[table_name]
        for col in table.columns:
            impl = col.type.dialect_impl(pg_dialect)
            if isinstance(impl, SA_JSON) and not isinstance(impl, postgresql.JSONB):
                bad_cols.append(f"{table_name}.{col.name}")
    assert not bad_cols, (
        f"审计表禁止使用普通 JSON 列（PostgreSQL 触发器 IS DISTINCT FROM 不支持 json）：{bad_cols}。"
        "请改用 app.core.db.JSON_DOC。"
    )


@pytest.mark.db
def test_audited_tables_and_trigger_pk_args_match_orm_metadata(rollback_db):
    audit.refresh_audit_tables()
    rows = rollback_db.execute(text("""
        SELECT c.relname, t.tgname, t.tgnargs, t.tgargs
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND NOT t.tgisinternal
          AND t.tgname LIKE 'audit_%'
        ORDER BY c.relname
    """)).all()
    actual = {}
    for relname, tgname, tgnargs, tgargs in rows:
        raw = bytes(tgargs)
        args = tuple(part.decode("utf-8") for part in raw.split(b"\x00") if part) if tgnargs else ()
        actual[relname] = (tgname, args)

    expected_tables = set(audit.AUDIT_TABLES)
    assert set(actual) == expected_tables
    for table_name in sorted(expected_tables):
        tgname, args = actual[table_name]
        assert tgname == f"audit_{table_name}"
        pk_cols = tuple(col.name for col in Base.metadata.tables[table_name].primary_key.columns)
        expected_args = () if pk_cols == ("id",) else pk_cols
        assert args == expected_args, f"{table_name}: expected {expected_args}, got {args}"

    legacy_json_cols = rollback_db.execute(text("""
        SELECT c.relname, a.attname
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND a.attnum > 0 AND NOT a.attisdropped
          AND format_type(a.atttypid, a.atttypmod) = 'json'
          AND c.relname = ANY(:tables)
        ORDER BY c.relname, a.attname
    """), {"tables": list(expected_tables)}).all()
    assert legacy_json_cols == []


@pytest.mark.db
def test_row_changes_capture_context_and_skip_noop(rollback_db):
    audit.set_audit_context(actor="audit-test", request_id="req-audit", route="/audit-test")
    with db.session_scope() as session:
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
        logs = list(
            session.scalars(
                select(audit.AuditLog)
                .where(audit.AuditLog.table_name == "project", audit.AuditLog.row_pk == str(created_id))
                .order_by(audit.AuditLog.id)
            )
        )
    assert [entry.action for entry in logs] == ["INSERT", "UPDATE", "DELETE"]
    assert all(entry.actor == "audit-test" and entry.request_id == "req-audit" and entry.route == "/audit-test" for entry in logs)
    assert logs[1].before_data is not None
    assert logs[1].after_data is not None
    assert logs[1].before_data["name_full"] == "audit-row"
    assert logs[1].after_data["name_full"] == "audit-row-updated"
    assert logs[2].row_pk == str(created_id)
    assert logs[2].txid


@pytest.mark.db
def test_update_on_table_with_json_column_and_sql_noop(rollback_db):
    audit.set_audit_context(actor="audit-json", request_id="req-json", route="/audit-json")
    with db.session_scope() as session:
        notice = PaymentNotice(
            ph_id="AUDIT-JSON-1",
            bill_no="FKTZS-AUDIT-1",
            fields={"raw": "value", "nested": [1, 2]},
        )
        session.add(notice)
        session.flush()
        session.execute(
            update(PaymentNotice)
            .where(PaymentNotice.id == notice.id)
            .values(amount_approved=Decimal("20000.00"), stat_paid=Decimal("20000.00"))
        )
        # Real SQL no-op update forces the trigger to compare every column including JSON.
        session.execute(
            text("UPDATE payment_notice SET stat_paid = stat_paid WHERE id = :id"),
            {"id": notice.id},
        )
        session.execute(
            update(PaymentNotice)
            .where(PaymentNotice.id == notice.id)
            .values(fields={"raw": "changed", "nested": [1, 2, 3]})
        )
        logs = list(
            session.scalars(
                select(audit.AuditLog)
                .where(audit.AuditLog.table_name == "payment_notice", audit.AuditLog.row_pk == str(notice.id))
                .order_by(audit.AuditLog.id)
            )
        )
    assert [entry.action for entry in logs] == ["INSERT", "UPDATE", "UPDATE"]
    assert logs[1].before_data is not None
    assert logs[1].after_data is not None
    assert Decimal(str(logs[1].before_data["stat_paid"])) == Decimal("0.00")
    assert Decimal(str(logs[1].after_data["stat_paid"])) == Decimal("20000.00")
    assert logs[2].before_data is not None
    assert logs[2].after_data is not None
    assert logs[2].before_data["fields"] == {"raw": "value", "nested": [1, 2]}
    assert logs[2].after_data["fields"] == {"raw": "changed", "nested": [1, 2, 3]}


@pytest.mark.db
def test_non_id_single_and_composite_primary_key_row_pk(rollback_db):
    audit.set_audit_context(actor="audit-pk", request_id="req-pk", route="/audit-pk")
    setting_key = f"__audit_pk_{uuid4().hex[:8]}"
    with db.session_scope() as session:
        setting = AppSetting(key=setting_key, value="v1", updated_by="audit-pk")
        session.add(setting)
        session.flush()
        setting.value = "v2"
        session.flush()
        session.delete(setting)
        session.flush()

        project = Project(project_type="normal", name_full="audit-comp", warehouse_name=f"__comp_{uuid4().hex[:8]}", disp="comp")
        session.add(project)
        session.flush()
        rental = ProcCompanyRentalHistory(
            project_id=project.id,
            ym="2026-01",
            amount=Decimal("100.00"),
            audit_batch="audit-pk-batch",
        )
        session.add(rental)
        session.flush()
        rental.amount = Decimal("250.50")
        session.flush()
        session.delete(rental)
        session.flush()

        setting_logs = list(
            session.scalars(
                select(audit.AuditLog)
                .where(audit.AuditLog.table_name == "app_setting", audit.AuditLog.row_pk == setting_key)
                .order_by(audit.AuditLog.id)
            )
        )
        expected_comp_pk = f"{project.id}|2026-01"
        comp_logs = list(
            session.scalars(
                select(audit.AuditLog)
                .where(
                    audit.AuditLog.table_name == "proc_company_rental_history",
                    audit.AuditLog.row_pk == expected_comp_pk,
                )
                .order_by(audit.AuditLog.id)
            )
        )

    assert [entry.action for entry in setting_logs] == ["INSERT", "UPDATE", "DELETE"]
    assert all(entry.row_pk == setting_key for entry in setting_logs)
    assert [entry.action for entry in comp_logs] == ["INSERT", "UPDATE", "DELETE"]
    assert all(entry.row_pk == expected_comp_pk for entry in comp_logs)


@pytest.mark.db
def test_same_session_multi_transaction_refreshes_audit_context(rollback_db):
    token = uuid4().hex[:8]
    wh = f"__audit_multitx_{token}"
    engine = db.get_engine()
    created_id: int | None = None
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as session:
            audit.set_audit_context(actor="tx-actor-1", request_id="tx-req-1", route="/tx-1")
            project = Project(project_type="normal", name_full="multi-tx-1", warehouse_name=wh, disp="m1")
            session.add(project)
            session.commit()
            created_id = project.id

            audit.set_audit_context(actor="tx-actor-2", request_id="tx-req-2", route="/tx-2")
            project.name_full = "multi-tx-2"
            session.commit()

            logs = list(
                session.scalars(
                    select(audit.AuditLog)
                    .where(audit.AuditLog.table_name == "project", audit.AuditLog.row_pk == str(created_id))
                    .order_by(audit.AuditLog.id)
                )
            )
        assert [entry.action for entry in logs] == ["INSERT", "UPDATE"]
        assert logs[0].actor == "tx-actor-1"
        assert logs[0].request_id == "tx-req-1"
        assert logs[0].route == "/tx-1"
        assert logs[1].actor == "tx-actor-2"
        assert logs[1].request_id == "tx-req-2"
        assert logs[1].route == "/tx-2"
        assert logs[0].txid != logs[1].txid
    finally:
        with Session(engine, autoflush=False, expire_on_commit=False) as cleanup:
            if created_id is not None:
                cleanup.execute(delete(Project).where(Project.id == created_id))
                cleanup.execute(
                    delete(audit.AuditLog).where(
                        audit.AuditLog.table_name == "project",
                        audit.AuditLog.row_pk == str(created_id),
                    )
                )
            cleanup.commit()


@pytest.mark.db
def test_http_request_id_and_actor_propagate_to_audit_log(rollback_db):
    from app.main import create_app

    token = uuid4().hex[:8]
    key = f"__audit_http_{token}"
    with db.session_scope() as session:
        session.add(Project(warehouse_name=key, name_full=key))

    with TestClient(create_app()) as client:
        expected_actor = SESS.read(client.cookies.get(SESS.COOKIE_NAME))
        assert expected_actor

        resp_auto = client.post(
            "/api/m11/add",
            json={
                "project_key": key,
                "contract_date": "2026-10-14",
                "material_name": "audit-auto-rid",
                "supplier": "audit-sup",
                "contract_amt": "10.00",
            },
        )
        assert resp_auto.status_code == 200
        assert resp_auto.json()["ok"]
        auto_rid = resp_auto.headers["X-Request-ID"]
        auto_id = str(resp_auto.json()["id"])

        explicit_rid = f"req-explicit-{token}"
        resp_explicit = client.post(
            "/api/m11/add",
            headers={"X-Request-ID": explicit_rid},
            json={
                "project_key": key,
                "contract_date": "2026-10-14",
                "material_name": "audit-explicit-rid",
                "supplier": "audit-sup",
                "contract_amt": "20.00",
            },
        )
        assert resp_explicit.status_code == 200
        assert resp_explicit.json()["ok"]
        assert resp_explicit.headers["X-Request-ID"] == explicit_rid
        explicit_id = str(resp_explicit.json()["id"])

    with db.session_scope() as session:
        logs = {
            entry.row_pk: entry
            for entry in session.scalars(
                select(audit.AuditLog).where(
                    audit.AuditLog.table_name == "jc_contract",
                    audit.AuditLog.row_pk.in_([auto_id, explicit_id]),
                )
            )
        }
    assert logs[auto_id].request_id == auto_rid
    assert logs[auto_id].actor == expected_actor
    assert logs[auto_id].route == "/api/m11/add"
    assert logs[explicit_id].request_id == explicit_rid
    assert logs[explicit_id].actor == expected_actor
    assert logs[explicit_id].route == "/api/m11/add"


@pytest.mark.db
def test_excluded_tables_have_no_audit_trigger(rollback_db):
    with Session(rollback_db) as session:
        names = set(session.scalars(text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'user_account'::regclass")))
    assert not any(name.startswith("audit_") for name in names)


@pytest.mark.db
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

@pytest.mark.db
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
