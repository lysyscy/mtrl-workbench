"""Drop retired JC import undo records. Downgrade restores the empty table."""
from alembic import op
import sqlalchemy as sa

revision = "jcundo261202"
down_revision = "noticejobs261126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("jc_import_undo")


def downgrade() -> None:
    op.create_table(
        "jc_import_undo",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("batch_no", sa.String(64), nullable=False),
        sa.Column("contract_id", sa.Integer(), nullable=False),
        sa.Column("before_json", sa.Text(), nullable=False),
        sa.Column("after_json", sa.Text(), nullable=False),
        sa.Column("invoice_ids", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_jc_import_undo_batch_no", "jc_import_undo", ["batch_no"])
    op.create_index("ix_jc_import_undo_contract_id", "jc_import_undo", ["contract_id"])
