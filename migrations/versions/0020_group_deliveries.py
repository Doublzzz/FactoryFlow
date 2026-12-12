"""Preserve per-line origins when shipping multiple orders or a replacement."""

from alembic import op
from factoryflow.modules.fulfillment.adapters.group_schema import DDL

revision = "0020_group_deliveries"
down_revision = "0019_order_line_dates"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(DDL)


def downgrade():
    raise RuntimeError("Destructive downgrade is not supported; restore a verified backup")
