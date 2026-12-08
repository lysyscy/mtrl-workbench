"""Persist user-confirmed cross-month offsets."""

from alembic import op
import sqlalchemy as sa

revision = 'mechmonthoffset261208'
down_revision = 'mechnoticematch261207'
branch_labels = None
depends_on = None

TABLE = 'mechanical_month_offset'


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id', ondelete='CASCADE'), nullable=False),
        sa.Column('relation', sa.String(8), nullable=False),
        sa.Column('negative_ym', sa.String(7), nullable=False),
        sa.Column('positive_ym', sa.String(7), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("relation IN ('report', 'internal')", name='ck_mechanical_month_offset_relation'),
        sa.CheckConstraint('negative_ym <> positive_ym', name='ck_mechanical_month_offset_months'),
        sa.CheckConstraint('amount > 0', name='ck_mechanical_month_offset_amount'),
    )
    op.create_index('ix_mechanical_month_offset_project_id', TABLE, ['project_id'])


def downgrade() -> None:
    op.drop_table(TABLE)
