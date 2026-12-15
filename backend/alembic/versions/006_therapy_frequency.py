"""add configurable therapy frequencies

Revision ID: 006
Revises: 005
"""
from alembic import op
import sqlalchemy as sa

revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "therapies", sa.Column("period_unit", sa.String(5), server_default="day", nullable=False)
    )
    op.add_column(
        "therapies", sa.Column("period_length", sa.Integer(), server_default="1", nullable=False)
    )
    op.create_table(
        "therapy_schedule_history",
        sa.Column(
            "therapy_id", sa.Integer(), sa.ForeignKey("therapies.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("effective_until", sa.Date(), primary_key=True),
        sa.Column("dose_per_intake", sa.Numeric(8, 4), nullable=False),
        sa.Column("intakes_per_period", sa.Integer(), nullable=False),
        sa.Column("period_unit", sa.String(5), nullable=False),
        sa.Column("period_length", sa.Integer(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("therapy_schedule_history")
    op.drop_column("therapies", "period_length")
    op.drop_column("therapies", "period_unit")
