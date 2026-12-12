"""Actual returns and cancellations of unfilled quantities."""

from alembic import op
from factoryflow.modules.fulfillment.adapters.adjustment_schema import DDL
from factoryflow.modules.inventory.adapters.customer_returns_schema import DDL as STOCK_DDL
from factoryflow.modules.statements.adapters.return_schema import DDL as CLAIMS_DDL

revision = "0021_delivery_exceptions"
down_revision = "0020_group_deliveries"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(DDL)
    op.execute(STOCK_DDL)
    op.execute(CLAIMS_DDL)


def downgrade():
    raise RuntimeError("Destructive downgrade is not supported; restore a verified backup")
