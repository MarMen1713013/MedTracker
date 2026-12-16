"""record the dates already charged by automatic stock usage

Revision ID: 007
Revises: 006
"""
from alembic import op
import sqlalchemy as sa

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "therapy_stock_usage",
        sa.Column(
            "medication_id", sa.Integer(), sa.ForeignKey("medications.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("usage_date", sa.Date(), primary_key=True),
    )
    op.create_index("ix_therapy_stock_usage_usage_date", "therapy_stock_usage", ["usage_date"])
    op.execute("""
        INSERT INTO therapy_stock_usage (medication_id, usage_date)
        SELECT DISTINCT medication_id, created_at::date - 1
        FROM stock_entries
        WHERE created_at::time = TIME '00:00:00'
          AND notes = 'uso per terapia del ' || to_char(created_at::date - 1, 'YYYYMMDD')
    """)


def downgrade() -> None:
    op.drop_table("therapy_stock_usage")
