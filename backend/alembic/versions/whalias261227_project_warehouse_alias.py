"""Add project_warehouse_alias table for multi-warehouse project consolidation."""
from alembic import op
import sqlalchemy as sa

revision = "whalias261227"
down_revision = "retirelegacy261225"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_warehouse_alias",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("warehouse_name", sa.String(length=255), nullable=False),
        sa.Column("note", sa.String(length=255), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("warehouse_name", name="uq_project_warehouse_alias_name"),
    )
    op.create_index("ix_project_warehouse_alias_project_id", "project_warehouse_alias", ["project_id"])
    op.create_index("ix_project_warehouse_alias_warehouse_name", "project_warehouse_alias", ["warehouse_name"])
    op.execute(sa.text(
        "CREATE TRIGGER audit_project_warehouse_alias "
        "AFTER INSERT OR UPDATE OR DELETE ON project_warehouse_alias "
        "FOR EACH ROW EXECUTE FUNCTION audit_row_change()"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS audit_project_warehouse_alias ON project_warehouse_alias"))
    op.drop_index("ix_project_warehouse_alias_warehouse_name", table_name="project_warehouse_alias")
    op.drop_index("ix_project_warehouse_alias_project_id", table_name="project_warehouse_alias")
    op.drop_table("project_warehouse_alias")
