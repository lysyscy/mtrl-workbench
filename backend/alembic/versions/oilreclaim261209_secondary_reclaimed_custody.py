"""Secondary oil card reclaimed status and physical custody flow events."""

from alembic import op
import sqlalchemy as sa

revision = 'oilreclaim261209'
down_revision = 'mechmonthoffset261208'
branch_labels = None
depends_on = None

TABLE = 'oil_card_custody'


def upgrade() -> None:
    op.drop_constraint('ck_oil_card_status', 'oil_card', type_='check')
    op.create_check_constraint('ck_oil_card_status', 'oil_card', "status IN ('active', 'reclaimed', 'archived')")
    op.create_check_constraint('ck_oil_card_primary_status', 'oil_card', "kind <> 'primary' OR status <> 'reclaimed'")
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('card_id', sa.Integer(), sa.ForeignKey('oil_card.id'), nullable=False),
        sa.Column('event_kind', sa.String(16), nullable=False),
        sa.Column('account_id', sa.Integer(), sa.ForeignKey('oil_account.id'), nullable=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id'), nullable=True),
        sa.Column('changed_by', sa.Text(), nullable=False, server_default=''),
        sa.Column('changed_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("event_kind IN ('reclaimed', 'dispatched')", name='ck_oil_card_custody_kind'),
    )
    op.create_index('ix_oil_card_custody_card_id', TABLE, ['card_id'])
    op.create_index('ix_oil_card_custody_account_id', TABLE, ['account_id'])
    op.create_index('ix_oil_card_custody_project_id', TABLE, ['project_id'])


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_constraint('ck_oil_card_primary_status', 'oil_card', type_='check')
    op.drop_constraint('ck_oil_card_status', 'oil_card', type_='check')
    op.create_check_constraint('ck_oil_card_status', 'oil_card', "status IN ('active', 'archived')")
