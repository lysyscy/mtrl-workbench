"""Add missing_in_i8 flag on inv_detail for upstream-voided adjusted rows."""
from alembic import op
import sqlalchemy as sa

revision = "invmissing261229"
down_revision = "whalias261227"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "inv_detail",
        sa.Column("missing_in_i8", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("inv_detail", "missing_in_i8")
