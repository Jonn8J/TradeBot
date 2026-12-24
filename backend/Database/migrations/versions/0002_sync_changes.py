"""История сверки и согласованных исправлений без изменения прежних записей."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_sync_changes"
down_revision = "0001_market_data"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ingestion_runs", sa.Column("changes", JSONB, nullable=True))


def downgrade():
    op.drop_column("ingestion_runs", "changes")
