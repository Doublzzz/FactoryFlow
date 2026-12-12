"""Lightweight statement receivables, receipts, refunds and invoice registration."""

from alembic import op
from factoryflow.modules.receivables.adapters.schema import DDL

revision = "0022_receivables"
down_revision = "0021_delivery_exceptions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(DDL)


def downgrade():
    raise RuntimeError("Destructive downgrade is not supported; restore a verified backup")
