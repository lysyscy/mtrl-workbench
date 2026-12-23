"""Replace global operation history with PostgreSQL row-change audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "auditlog261223"
down_revision = "oilreclaim261209"
branch_labels = None
depends_on = None

AUDITED_TABLES = ['analysis_big_manual', 'analysis_big_month_project', 'analysis_big_project', 'app_setting', 'big_oil_binding', 'exclude_rule', 'fee_item', 'fee_manual_item', 'fee_monthly_amount', 'fee_oil_binding', 'inv_adjustment', 'jc_contract', 'jc_ignore_project', 'jc_import_batch', 'jc_invoice', 'jc_party_kind', 'jc_payment', 'ledger_remark', 'm16_equipment_items', 'm16_equipment_scraps', 'm16_equipment_transfers', 'm16_inventory_items', 'm16_locations', 'm16_rental_line_equipments', 'm16_rental_lines', 'm16_rental_months', 'mechanical_month_offset', 'mechanical_notice_match', 'mechanical_workbench_preview', 'mechanical_workbench_record', 'oil_account', 'oil_account_assignment', 'oil_big_custom', 'oil_card', 'oil_card_custody', 'oil_continuation_source', 'oil_delivery_batch', 'oil_delivery_item', 'oil_entry', 'oil_fee_custom', 'oil_invoice', 'oil_invoice_allocation', 'oil_invoice_number', 'oil_opening_balance', 'opening_balance', 'payment_flow', 'payment_notice', 'plan_row', 'proc_company_rental_history', 'proc_cutoff', 'proc_history_batch', 'proc_history_snapshot', 'proc_material_manual', 'proc_mech_import_change', 'proc_mech_manual', 'proc_mech_match_rule', 'project', 'weldgas_balance']


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("txid", sa.BigInteger(), nullable=False),
        sa.Column("table_name", sa.String(64), nullable=False),
        sa.Column("row_pk", sa.String(128), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("route", sa.String(256), nullable=False),
        sa.Column("before_data", postgresql.JSONB(), nullable=True),
        sa.Column("after_data", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_log_txid", "audit_log", ["txid"])
    op.create_index("ix_audit_log_table_row", "audit_log", ["table_name", "row_pk"])
    op.create_index("ix_audit_log_created_at", "audit_log", ["created_at"])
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
    op.execute("CREATE TRIGGER audit_analysis_big_manual AFTER INSERT OR UPDATE OR DELETE ON analysis_big_manual FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_analysis_big_month_project AFTER INSERT OR UPDATE OR DELETE ON analysis_big_month_project FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_analysis_big_project AFTER INSERT OR UPDATE OR DELETE ON analysis_big_project FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_app_setting AFTER INSERT OR UPDATE OR DELETE ON app_setting FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_big_oil_binding AFTER INSERT OR UPDATE OR DELETE ON big_oil_binding FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_exclude_rule AFTER INSERT OR UPDATE OR DELETE ON exclude_rule FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_fee_item AFTER INSERT OR UPDATE OR DELETE ON fee_item FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_fee_manual_item AFTER INSERT OR UPDATE OR DELETE ON fee_manual_item FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_fee_monthly_amount AFTER INSERT OR UPDATE OR DELETE ON fee_monthly_amount FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_fee_oil_binding AFTER INSERT OR UPDATE OR DELETE ON fee_oil_binding FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_inv_adjustment AFTER INSERT OR UPDATE OR DELETE ON inv_adjustment FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_contract AFTER INSERT OR UPDATE OR DELETE ON jc_contract FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_ignore_project AFTER INSERT OR UPDATE OR DELETE ON jc_ignore_project FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_import_batch AFTER INSERT OR UPDATE OR DELETE ON jc_import_batch FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_invoice AFTER INSERT OR UPDATE OR DELETE ON jc_invoice FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_party_kind AFTER INSERT OR UPDATE OR DELETE ON jc_party_kind FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_jc_payment AFTER INSERT OR UPDATE OR DELETE ON jc_payment FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_ledger_remark AFTER INSERT OR UPDATE OR DELETE ON ledger_remark FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_equipment_items AFTER INSERT OR UPDATE OR DELETE ON m16_equipment_items FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_equipment_scraps AFTER INSERT OR UPDATE OR DELETE ON m16_equipment_scraps FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_equipment_transfers AFTER INSERT OR UPDATE OR DELETE ON m16_equipment_transfers FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_inventory_items AFTER INSERT OR UPDATE OR DELETE ON m16_inventory_items FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_locations AFTER INSERT OR UPDATE OR DELETE ON m16_locations FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_rental_line_equipments AFTER INSERT OR UPDATE OR DELETE ON m16_rental_line_equipments FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_rental_lines AFTER INSERT OR UPDATE OR DELETE ON m16_rental_lines FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_m16_rental_months AFTER INSERT OR UPDATE OR DELETE ON m16_rental_months FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_mechanical_month_offset AFTER INSERT OR UPDATE OR DELETE ON mechanical_month_offset FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_mechanical_notice_match AFTER INSERT OR UPDATE OR DELETE ON mechanical_notice_match FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_mechanical_workbench_preview AFTER INSERT OR UPDATE OR DELETE ON mechanical_workbench_preview FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_mechanical_workbench_record AFTER INSERT OR UPDATE OR DELETE ON mechanical_workbench_record FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_account AFTER INSERT OR UPDATE OR DELETE ON oil_account FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_account_assignment AFTER INSERT OR UPDATE OR DELETE ON oil_account_assignment FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_big_custom AFTER INSERT OR UPDATE OR DELETE ON oil_big_custom FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_card AFTER INSERT OR UPDATE OR DELETE ON oil_card FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_card_custody AFTER INSERT OR UPDATE OR DELETE ON oil_card_custody FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_continuation_source AFTER INSERT OR UPDATE OR DELETE ON oil_continuation_source FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_delivery_batch AFTER INSERT OR UPDATE OR DELETE ON oil_delivery_batch FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_delivery_item AFTER INSERT OR UPDATE OR DELETE ON oil_delivery_item FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_entry AFTER INSERT OR UPDATE OR DELETE ON oil_entry FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_fee_custom AFTER INSERT OR UPDATE OR DELETE ON oil_fee_custom FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_invoice AFTER INSERT OR UPDATE OR DELETE ON oil_invoice FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_invoice_allocation AFTER INSERT OR UPDATE OR DELETE ON oil_invoice_allocation FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_invoice_number AFTER INSERT OR UPDATE OR DELETE ON oil_invoice_number FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_oil_opening_balance AFTER INSERT OR UPDATE OR DELETE ON oil_opening_balance FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_opening_balance AFTER INSERT OR UPDATE OR DELETE ON opening_balance FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_payment_flow AFTER INSERT OR UPDATE OR DELETE ON payment_flow FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_payment_notice AFTER INSERT OR UPDATE OR DELETE ON payment_notice FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_plan_row AFTER INSERT OR UPDATE OR DELETE ON plan_row FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_company_rental_history AFTER INSERT OR UPDATE OR DELETE ON proc_company_rental_history FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_cutoff AFTER INSERT OR UPDATE OR DELETE ON proc_cutoff FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_history_batch AFTER INSERT OR UPDATE OR DELETE ON proc_history_batch FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_history_snapshot AFTER INSERT OR UPDATE OR DELETE ON proc_history_snapshot FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_material_manual AFTER INSERT OR UPDATE OR DELETE ON proc_material_manual FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_mech_import_change AFTER INSERT OR UPDATE OR DELETE ON proc_mech_import_change FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_mech_manual AFTER INSERT OR UPDATE OR DELETE ON proc_mech_manual FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_proc_mech_match_rule AFTER INSERT OR UPDATE OR DELETE ON proc_mech_match_rule FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_project AFTER INSERT OR UPDATE OR DELETE ON project FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.execute("CREATE TRIGGER audit_weldgas_balance AFTER INSERT OR UPDATE OR DELETE ON weldgas_balance FOR EACH ROW EXECUTE FUNCTION audit_row_change()")
    op.add_column("oil_invoice_retirement", sa.Column("deleted_at", sa.DateTime(), nullable=True, server_default=sa.func.now()))
    op.execute("UPDATE oil_invoice_retirement SET deleted_at = now() WHERE deleted_at IS NULL")
    op.alter_column("oil_invoice_retirement", "deleted_at", nullable=False)
    op.drop_column("oil_invoice_retirement", "operation_id")
    op.drop_table("operation_history")


def downgrade() -> None:
    op.create_table(
        "operation_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("label", sa.String(128), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("oil_invoice_retirement", sa.Column("operation_id", sa.Integer(), nullable=True))
    op.drop_column("oil_invoice_retirement", "deleted_at")
    op.execute("DROP TRIGGER IF EXISTS audit_analysis_big_manual ON analysis_big_manual")
    op.execute("DROP TRIGGER IF EXISTS audit_analysis_big_month_project ON analysis_big_month_project")
    op.execute("DROP TRIGGER IF EXISTS audit_analysis_big_project ON analysis_big_project")
    op.execute("DROP TRIGGER IF EXISTS audit_app_setting ON app_setting")
    op.execute("DROP TRIGGER IF EXISTS audit_big_oil_binding ON big_oil_binding")
    op.execute("DROP TRIGGER IF EXISTS audit_exclude_rule ON exclude_rule")
    op.execute("DROP TRIGGER IF EXISTS audit_fee_item ON fee_item")
    op.execute("DROP TRIGGER IF EXISTS audit_fee_manual_item ON fee_manual_item")
    op.execute("DROP TRIGGER IF EXISTS audit_fee_monthly_amount ON fee_monthly_amount")
    op.execute("DROP TRIGGER IF EXISTS audit_fee_oil_binding ON fee_oil_binding")
    op.execute("DROP TRIGGER IF EXISTS audit_inv_adjustment ON inv_adjustment")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_contract ON jc_contract")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_ignore_project ON jc_ignore_project")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_import_batch ON jc_import_batch")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_invoice ON jc_invoice")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_party_kind ON jc_party_kind")
    op.execute("DROP TRIGGER IF EXISTS audit_jc_payment ON jc_payment")
    op.execute("DROP TRIGGER IF EXISTS audit_ledger_remark ON ledger_remark")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_equipment_items ON m16_equipment_items")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_equipment_scraps ON m16_equipment_scraps")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_equipment_transfers ON m16_equipment_transfers")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_inventory_items ON m16_inventory_items")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_locations ON m16_locations")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_rental_line_equipments ON m16_rental_line_equipments")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_rental_lines ON m16_rental_lines")
    op.execute("DROP TRIGGER IF EXISTS audit_m16_rental_months ON m16_rental_months")
    op.execute("DROP TRIGGER IF EXISTS audit_mechanical_month_offset ON mechanical_month_offset")
    op.execute("DROP TRIGGER IF EXISTS audit_mechanical_notice_match ON mechanical_notice_match")
    op.execute("DROP TRIGGER IF EXISTS audit_mechanical_workbench_preview ON mechanical_workbench_preview")
    op.execute("DROP TRIGGER IF EXISTS audit_mechanical_workbench_record ON mechanical_workbench_record")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_account ON oil_account")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_account_assignment ON oil_account_assignment")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_big_custom ON oil_big_custom")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_card ON oil_card")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_card_custody ON oil_card_custody")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_continuation_source ON oil_continuation_source")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_delivery_batch ON oil_delivery_batch")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_delivery_item ON oil_delivery_item")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_entry ON oil_entry")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_fee_custom ON oil_fee_custom")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_invoice ON oil_invoice")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_invoice_allocation ON oil_invoice_allocation")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_invoice_number ON oil_invoice_number")
    op.execute("DROP TRIGGER IF EXISTS audit_oil_opening_balance ON oil_opening_balance")
    op.execute("DROP TRIGGER IF EXISTS audit_opening_balance ON opening_balance")
    op.execute("DROP TRIGGER IF EXISTS audit_payment_flow ON payment_flow")
    op.execute("DROP TRIGGER IF EXISTS audit_payment_notice ON payment_notice")
    op.execute("DROP TRIGGER IF EXISTS audit_plan_row ON plan_row")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_company_rental_history ON proc_company_rental_history")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_cutoff ON proc_cutoff")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_history_batch ON proc_history_batch")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_history_snapshot ON proc_history_snapshot")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_material_manual ON proc_material_manual")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_mech_import_change ON proc_mech_import_change")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_mech_manual ON proc_mech_manual")
    op.execute("DROP TRIGGER IF EXISTS audit_proc_mech_match_rule ON proc_mech_match_rule")
    op.execute("DROP TRIGGER IF EXISTS audit_project ON project")
    op.execute("DROP TRIGGER IF EXISTS audit_weldgas_balance ON weldgas_balance")
    op.execute("DROP FUNCTION IF EXISTS audit_row_change()")
    op.drop_index("ix_audit_log_created_at", table_name="audit_log")
    op.drop_index("ix_audit_log_table_row", table_name="audit_log")
    op.drop_index("ix_audit_log_txid", table_name="audit_log")
    op.drop_table("audit_log")
