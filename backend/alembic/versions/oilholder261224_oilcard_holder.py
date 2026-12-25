"""Separate primary oil card holders from remarks."""
from alembic import op
import sqlalchemy as sa

revision = 'oilholder261224'
down_revision = 'auditjson261224'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('oil_card', sa.Column('holder', sa.String(64), nullable=False, server_default=''))
    op.create_check_constraint('ck_oil_card_primary_holder', 'oil_card', "kind = 'primary' OR holder = ''")
    op.execute('ALTER TABLE oil_card DISABLE TRIGGER audit_oil_card')
    op.execute(r"""
        WITH candidates AS (
            SELECT id, btrim(substr(btrim(remark, E' \t　'), 5), E' \t　') AS name
            FROM oil_card
            WHERE kind = 'primary' AND btrim(remark, E' \t　') ~ '^持卡人[：:][^\r\n]+$'
        )
        UPDATE oil_card SET holder = candidates.name
        FROM candidates
        WHERE oil_card.id = candidates.id AND length(candidates.name) BETWEEN 1 AND 64
    """)
    op.execute('ALTER TABLE oil_card ENABLE TRIGGER audit_oil_card')


def downgrade():
    op.drop_constraint('ck_oil_card_primary_holder', 'oil_card', type_='check')
    op.drop_column('oil_card', 'holder')
