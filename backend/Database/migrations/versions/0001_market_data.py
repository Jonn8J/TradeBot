import sqlalchemy as sa
from alembic import op

revision = "0001_market_data"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "instruments",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("ticker", sa.Text, nullable=False),
        sa.Column("venue", sa.Text, nullable=False),
        sa.UniqueConstraint("ticker", "venue", name="uq_instruments_ticker_venue"),
    )
    op.create_table(
        "candles",
        sa.Column(
            "instrument_id",
            sa.BigInteger,
            sa.ForeignKey("instruments.id"),
            primary_key=True,
        ),
        sa.Column("source", sa.Text, primary_key=True),
        sa.Column("timeframe", sa.SmallInteger, primary_key=True),
        sa.Column("start_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("open", sa.Numeric, nullable=False),
        sa.Column("high", sa.Numeric, nullable=False),
        sa.Column("low", sa.Numeric, nullable=False),
        sa.Column("close", sa.Numeric, nullable=False),
        sa.Column("volume", sa.Numeric, nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("timeframe > 0", name="ck_candles_timeframe"),
        sa.CheckConstraint(
            "low > 0 AND low <= LEAST(open, close) AND high >= GREATEST(open, close) AND volume >= 0",
            name="ck_candles_ohlcv",
        ),
    )
    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "instrument_id",
            sa.BigInteger,
            sa.ForeignKey("instruments.id"),
            nullable=False,
        ),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("source_symbol", sa.Text, nullable=False),
        sa.Column("timeframe", sa.SmallInteger, nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("read_count", sa.Integer),
        sa.Column("inserted_count", sa.Integer),
        sa.Column("error", sa.Text),
        sa.Column(
            "finished_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("start_at < end_at", name="ck_ingestion_runs_interval"),
    )


def downgrade():
    op.drop_table("ingestion_runs")
    op.drop_table("candles")
    op.drop_table("instruments")
