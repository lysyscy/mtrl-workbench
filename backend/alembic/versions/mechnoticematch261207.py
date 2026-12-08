"""Persist manual mechanical notice match groups."""

from alembic import op
import sqlalchemy as sa

revision = 'mechnoticematch261207'
down_revision = 'noticeperiod261206'
branch_labels = None
depends_on = None

TABLE = 'mechanical_notice_match'


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id', ondelete='CASCADE'), nullable=False),
        sa.Column('report_keys', sa.JSON(), nullable=False),
        sa.Column('notice_ids', sa.JSON(), nullable=False),
        sa.Column('note', sa.String(200), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_mechanical_notice_match_project_id', TABLE, ['project_id'])


def downgrade() -> None:
    op.drop_table(TABLE)
