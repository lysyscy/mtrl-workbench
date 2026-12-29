"""Add missing_in_i8 flag on payment_notice and jc_contract for upstream deletions."""
from alembic import op
import sqlalchemy as sa

revision = "batch2missing261229"
down_revision = "invmissing261229"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payment_notice",
        sa.Column("missing_in_i8", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "jc_contract",
        sa.Column("missing_in_i8", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("jc_contract", "missing_in_i8")
    op.drop_column("payment_notice", "missing_in_i8")
