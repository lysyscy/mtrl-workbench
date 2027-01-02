"""集采通知书按合同分配。"""

import sqlalchemy as sa
from alembic import op

revision = "jcalloc270101"
down_revision = "batch2missing261229"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jc_payment", sa.Column("alloc_amount", sa.Numeric(18, 2), nullable=True))
    op.add_column("jc_payment", sa.Column("alloc_order", sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint("uq_jc_payment_notice", "jc_payment", type_="unique")
    op.create_unique_constraint("uq_jc_payment_contract_notice", "jc_payment", ["contract_id", "notice_id"])


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT 1 FROM jc_payment WHERE notice_id IS NOT NULL GROUP BY notice_id HAVING count(*) > 1 LIMIT 1"
    )):
        raise RuntimeError("存在多合同关联，请先解除后再降级")
    op.drop_constraint("uq_jc_payment_contract_notice", "jc_payment", type_="unique")
    op.drop_column("jc_payment", "alloc_order")
    op.drop_column("jc_payment", "alloc_amount")
    op.create_unique_constraint("uq_jc_payment_notice", "jc_payment", ["notice_id"])
