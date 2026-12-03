"""Add verified pre-cutoff company rental amounts."""
from alembic import op
import sqlalchemy as sa

revision = 'companyrent261203'
down_revision = 'jcundo261202'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'proc_company_rental_history',
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('project.id'), primary_key=True),
        sa.Column('ym', sa.String(7), primary_key=True),
        sa.Column('amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('audit_batch', sa.String(64), nullable=False),
        sa.Column('source_ref', sa.Text()),
        sa.Column('note', sa.Text()),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ym ~ '^[0-9]{4}-(0[1-9]|1[0-2])$' AND ym < '2026-11'", name='ck_proc_company_rental_ym'),
        sa.CheckConstraint('amount >= 0', name='ck_proc_company_rental_amount'),
    )


def downgrade() -> None:
    op.drop_table('proc_company_rental_history')
