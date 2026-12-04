"""Treat rental months before the confirmation cutoff as published."""
from alembic import op

revision = 'rentconfirm261203'
down_revision = 'companyrent261203'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE m16_rental_months
        SET status = 'confirmed', confirmed_at = COALESCE(confirmed_at, updated_at, created_at, NOW())
        WHERE month < '2026-12' AND (status <> 'confirmed' OR confirmed_at IS NULL)
    """)


def downgrade() -> None:
    pass
