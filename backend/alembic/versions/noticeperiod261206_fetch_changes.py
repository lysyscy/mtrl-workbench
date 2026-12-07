"""Persist notice fetch changes and allow one running period per account."""

import sqlalchemy as sa
from alembic import op

revision = "noticeperiod261206"
down_revision = "rentalmembers261206"
branch_labels = None
depends_on = None

TABLE = "notice_fetch_job"
RUNNING_INDEX = "uq_notice_fetch_job_running"
RUNNING = sa.text("status = 'running'")


def upgrade() -> None:
    op.alter_column(TABLE, "year_month", existing_type=sa.String(7), type_=sa.String(32), existing_nullable=False)
    op.add_column(TABLE, sa.Column("changes_json", sa.JSON(none_as_null=True), nullable=True))
    op.execute(sa.text("""
        WITH ranked AS (
            SELECT id, row_number() OVER (PARTITION BY account ORDER BY id DESC) AS position
            FROM notice_fetch_job WHERE status = 'running'
        )
        UPDATE notice_fetch_job AS job
        SET status = 'failed', stage = 'failed', stage_label = '本批处理未完成',
            completed_at = now(), updated_at = now(), error_message = :message,
            result_json = (COALESCE(job.result_json::jsonb, jsonb_build_object(
                'year_month', job.year_month, 'fetched', 0, 'upserted', 0)) ||
                jsonb_build_object(CASE WHEN job.result_json->>'notices_saved' = 'true'
                    THEN 'matching_error' ELSE 'fetch_error' END, CAST(:message AS text)))::json
        FROM ranked WHERE job.id = ranked.id AND ranked.position > 1
    """).bindparams(message="服务已升级，本批处理已中断。请核对已保存的通知书和关联结果。"))
    op.drop_index(RUNNING_INDEX, table_name=TABLE)
    op.create_index(RUNNING_INDEX, TABLE, ["account"], unique=True, postgresql_where=RUNNING)


def downgrade() -> None:
    op.alter_column(TABLE, "year_month", existing_type=sa.String(32), type_=sa.String(7), existing_nullable=False)
    op.drop_index(RUNNING_INDEX, table_name=TABLE)
    op.create_index(RUNNING_INDEX, TABLE, ["account", "year_month"], unique=True, postgresql_where=RUNNING)
    op.drop_column(TABLE, "changes_json")
