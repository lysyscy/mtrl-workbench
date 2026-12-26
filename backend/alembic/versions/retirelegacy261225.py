"""Retire legacy mechanical ignore/matter records and drop analysis_big_project."""
from decimal import Decimal
import json
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = 'retirelegacy261225'
down_revision = 'oilholder261224'
branch_labels = None
depends_on = None


def _record_key(kind: str, *parts: str) -> str:
    return kind + ':' + json.dumps(parts, ensure_ascii=False, separators=(',', ':'))


def upgrade() -> None:
    bind = op.get_bind()
    op.execute('ALTER TABLE mechanical_workbench_record DISABLE TRIGGER audit_mechanical_workbench_record')
    try:
        rows = bind.execute(sa.text("""
            SELECT key, payload
            FROM mechanical_workbench_record
            WHERE key LIKE 'matter:%' OR key LIKE 'ignore:%'
            ORDER BY key
        """)).mappings().all()
        for row in rows:
            record_key = str(row['key'])
            payload = row['payload']
            if not isinstance(payload, dict) or payload.get('withdrawn') or payload.get('migrated_to'):
                continue
            record_type = record_key.partition(':')[0]
            if record_type == 'matter':
                item_id = str(payload.get('id') or uuid4())
                converted = {
                    'id': item_id,
                    'kind': 'clue',
                    'warehouse': str(payload['warehouse']),
                    'relation': 'report',
                    'origin_month': str(payload.get('origin_month') or ''),
                    'original_amount': None,
                    'note': str(payload['text']),
                    'completed': bool(payload.get('completed', False)),
                    'metadata': payload['metadata'] if isinstance(payload.get('metadata'), dict) else {},
                }
            elif record_type == 'ignore':
                amount = str(payload.get('amount') or '0.00')
                if Decimal(amount) == 0:
                    continue
                item_id = str(uuid4())
                converted = {
                    'id': item_id,
                    'kind': 'permanent',
                    'warehouse': str(payload['warehouse']),
                    'relation': str(payload['relation']),
                    'origin_month': '',
                    'original_amount': amount,
                    'note': '历史存量忽略',
                }
            else:
                continue
            bind.execute(
                sa.text("""
                    INSERT INTO mechanical_workbench_record (key, revision, payload, updated_at)
                    VALUES (:key, 1, CAST(:payload AS jsonb), now())
                    ON CONFLICT (key) DO NOTHING
                """),
                {'key': _record_key('reconciling-item', item_id), 'payload': json.dumps(converted, ensure_ascii=False)},
            )
        bind.execute(sa.text("DELETE FROM mechanical_workbench_record WHERE key LIKE 'matter:%' OR key LIKE 'ignore:%'"))
    finally:
        op.execute('ALTER TABLE mechanical_workbench_record ENABLE TRIGGER audit_mechanical_workbench_record')

    op.drop_table('analysis_big_project')


def downgrade() -> None:
    op.create_table(
        'analysis_big_project',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('warehouse_name', sa.String(length=128), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('warehouse_name', name='uq_big_project_wh'),
    )
    op.create_index('ix_analysis_big_project_warehouse_name', 'analysis_big_project', ['warehouse_name'])
    op.execute(sa.text(
        'CREATE TRIGGER audit_analysis_big_project '
        'AFTER INSERT OR UPDATE OR DELETE ON analysis_big_project '
        'FOR EACH ROW EXECUTE FUNCTION audit_row_change()'
    ))
