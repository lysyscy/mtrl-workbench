"""Fix audit_row_change() JSON comparison, non-id PK extraction, and convert audited JSON columns to JSONB."""
from alembic import op
import sqlalchemy as sa

revision = "auditjson261224"
down_revision = "auditlog261223"
branch_labels = None
depends_on = None

NON_ID_PK_TRIGGERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("app_setting", ("key",)),
    ("jc_party_kind", ("name",)),
    ("mechanical_workbench_record", ("key",)),
    ("oil_continuation_source", ("source_id",)),
    ("proc_company_rental_history", ("project_id", "ym")),
    ("proc_mech_match_rule", ("warehouse_name",)),
)

# (table_name, column_name, default_json_literal_or_None)
AUDITED_JSON_TO_JSONB_COLUMNS: tuple[tuple[str, str, str | None], ...] = (
    ("inv_adjustment", "overrides", None),
    ("inv_adjustment", "before_values", None),
    ("mechanical_notice_match", "report_keys", None),
    ("mechanical_notice_match", "notice_ids", None),
    ("mechanical_workbench_preview", "payload", None),
    ("mechanical_workbench_preview", "result", None),
    ("mechanical_workbench_record", "payload", None),
    ("payment_notice", "fields", None),
    ("plan_row", "raw", None),
    ("proc_mech_manual", "source_batches", "'{}'"),
    ("proc_mech_match_rule", "aliases", None),
    ("project", "match_keywords", None),
)


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE OR REPLACE FUNCTION audit_row_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            old_json jsonb;
            new_json jsonb;
            pk_source jsonb;
            row_key text := '';
            i int;
        BEGIN
            old_json := CASE WHEN TG_OP IN ('UPDATE', 'DELETE') THEN to_jsonb(OLD) END;
            new_json := CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN to_jsonb(NEW) END;
            IF TG_OP = 'UPDATE' AND old_json IS NOT DISTINCT FROM new_json THEN
                RETURN NEW;
            END IF;
            pk_source := COALESCE(new_json, old_json);
            IF TG_NARGS = 0 THEN
                row_key := COALESCE(pk_source->>'id', '');
            ELSE
                FOR i IN 0..TG_NARGS - 1 LOOP
                    IF i > 0 THEN
                        row_key := row_key || '|';
                    END IF;
                    row_key := row_key || COALESCE(pk_source->>TG_ARGV[i], '');
                END LOOP;
            END IF;
            INSERT INTO audit_log (txid, table_name, row_pk, action, actor, request_id, route,
                                   before_data, after_data)
            VALUES (
                pg_current_xact_id()::text::bigint, TG_TABLE_NAME, left(row_key, 128), TG_OP,
                COALESCE(NULLIF(current_setting('app.actor', true), ''), 'system'),
                COALESCE(NULLIF(current_setting('app.request_id', true), ''), 'system'),
                COALESCE(current_setting('app.route', true), ''), old_json, new_json
            );
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END;
        $$
    """))
    for table_name, pk_cols in NON_ID_PK_TRIGGERS:
        args_sql = ", ".join(f"'{col}'" for col in pk_cols)
        op.execute(f"DROP TRIGGER IF EXISTS audit_{table_name} ON {table_name}")
        op.execute(
            f"CREATE TRIGGER audit_{table_name} AFTER INSERT OR UPDATE OR DELETE ON {table_name} "
            f"FOR EACH ROW EXECUTE FUNCTION audit_row_change({args_sql})"
        )
    for table_name, col_name, default_literal in AUDITED_JSON_TO_JSONB_COLUMNS:
        if default_literal is not None:
            op.execute(f"ALTER TABLE {table_name} ALTER COLUMN {col_name} DROP DEFAULT")
        op.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN {col_name} TYPE jsonb USING {col_name}::jsonb"
        )
        if default_literal is not None:
            op.execute(
                f"ALTER TABLE {table_name} ALTER COLUMN {col_name} SET DEFAULT {default_literal}::jsonb"
            )


def downgrade() -> None:
    for table_name, col_name, default_literal in reversed(AUDITED_JSON_TO_JSONB_COLUMNS):
        if default_literal is not None:
            op.execute(f"ALTER TABLE {table_name} ALTER COLUMN {col_name} DROP DEFAULT")
        op.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN {col_name} TYPE json USING {col_name}::json"
        )
        if default_literal is not None:
            op.execute(
                f"ALTER TABLE {table_name} ALTER COLUMN {col_name} SET DEFAULT {default_literal}::json"
            )
    for table_name, _ in NON_ID_PK_TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS audit_{table_name} ON {table_name}")
        op.execute(
            f"CREATE TRIGGER audit_{table_name} AFTER INSERT OR UPDATE OR DELETE ON {table_name} "
            "FOR EACH ROW EXECUTE FUNCTION audit_row_change()"
        )
    op.execute(sa.text("""
        CREATE OR REPLACE FUNCTION audit_row_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            old_json jsonb;
            new_json jsonb;
            row_key text;
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD IS NOT DISTINCT FROM NEW THEN
                RETURN NEW;
            END IF;
            old_json := CASE WHEN TG_OP IN ('UPDATE', 'DELETE') THEN to_jsonb(OLD) END;
            new_json := CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN to_jsonb(NEW) END;
            row_key := COALESCE(new_json, old_json)->>'id';
            INSERT INTO audit_log (txid, table_name, row_pk, action, actor, request_id, route,
                                   before_data, after_data)
            VALUES (
                pg_current_xact_id()::text::bigint, TG_TABLE_NAME, COALESCE(row_key, ''), TG_OP,
                COALESCE(NULLIF(current_setting('app.actor', true), ''), 'system'),
                COALESCE(NULLIF(current_setting('app.request_id', true), ''), 'system'),
                COALESCE(current_setting('app.route', true), ''), old_json, new_json
            );
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END;
        $$
    """))
