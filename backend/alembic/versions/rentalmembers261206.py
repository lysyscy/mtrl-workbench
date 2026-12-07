"""Link each rental line to its individual distribution units."""
from alembic import op
import sqlalchemy as sa

revision = 'rentalmembers261206'
down_revision = 'rentaladjust261206'
branch_labels = None
depends_on = None

ITEMS = 'm16_equipment_items'
LINES = 'm16_rental_lines'
MEMBERS = 'm16_rental_line_equipments'
QUANTITY = "item_category <> 'equipment' OR quantity = 1"


def upgrade() -> None:
    op.create_unique_constraint('uq_m16_rental_lines_id_month', LINES, ['id', 'month'])
    op.create_table(
        MEMBERS,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('rental_line_id', sa.Integer(), nullable=False),
        sa.Column('month', sa.Text(), nullable=False),
        sa.Column('equipment_id', sa.Integer(), sa.ForeignKey(f'{ITEMS}.id'), nullable=False),
        sa.ForeignKeyConstraint(['rental_line_id', 'month'], [f'{LINES}.id', f'{LINES}.month'],
                                name='fk_m16_rental_line_equipments_line_month', ondelete='CASCADE'),
        sa.UniqueConstraint('month', 'equipment_id', name='uq_m16_rental_line_equipments_month_eq'),
        sa.UniqueConstraint('rental_line_id', 'equipment_id', name='uq_m16_rental_line_equipments_line_eq'),
    )
    op.create_index('ix_m16_rental_line_equipments_line', MEMBERS, ['rental_line_id'])
    op.create_index('ix_m16_rental_line_equipments_equipment', MEMBERS, ['equipment_id'])
    op.execute(f"""
        INSERT INTO {MEMBERS} (rental_line_id, month, equipment_id)
        SELECT id, month, equipment_id FROM {LINES} WHERE equipment_id IS NOT NULL
        ORDER BY id
    """)
    op.create_check_constraint(f'ck_{ITEMS}_equipment_qty', ITEMS, QUANTITY, postgresql_not_valid=True)
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM {ITEMS} WHERE NOT ({QUANTITY})) THEN
                ALTER TABLE {ITEMS} VALIDATE CONSTRAINT ck_{ITEMS}_equipment_qty;
            END IF;
        END;
        $$
    """)
    for table in ('m16_equipment_transfers', 'm16_equipment_scraps'):
        op.create_check_constraint(f'ck_{table}_equipment_qty', table, QUANTITY)


def downgrade() -> None:
    op.drop_table(MEMBERS)
    for table in (ITEMS, 'm16_equipment_transfers', 'm16_equipment_scraps'):
        op.drop_constraint(f'ck_{table}_equipment_qty', table, type_='check')
    op.drop_constraint('uq_m16_rental_lines_id_month', LINES, type_='unique')
