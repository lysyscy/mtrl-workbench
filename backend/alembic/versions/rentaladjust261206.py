"""Add month-scoped discount rate column to equipment rental lines."""
from alembic import op
import sqlalchemy as sa

revision = 'rentaladjust261206'
down_revision = 'rentconfirm261203'
branch_labels = None
depends_on = None

DISCOUNT_CHECK = 'ck_m16_rental_lines_monthly_discount_rate'


def upgrade() -> None:
    op.add_column('m16_rental_lines', sa.Column('monthly_discount_rate', sa.Numeric(5, 4)))
    op.create_check_constraint(DISCOUNT_CHECK, 'm16_rental_lines',
                               'monthly_discount_rate IS NULL OR (monthly_discount_rate > 0 AND monthly_discount_rate <= 1)')


def downgrade() -> None:
    op.execute("""
        UPDATE m16_rental_lines
        SET unit_price = COALESCE(custom_unit_price, ROUND(original_value * 0.05, 2)),
            amount = CASE
                WHEN billing_status = 'normal'
                THEN ROUND(COALESCE(custom_unit_price, ROUND(original_value * 0.05, 2)) * quantity, 2)
                ELSE NULL
            END
        WHERE monthly_discount_rate IS NOT NULL
    """)
    op.drop_constraint(DISCOUNT_CHECK, 'm16_rental_lines', type_='check')
    op.drop_column('m16_rental_lines', 'monthly_discount_rate')
