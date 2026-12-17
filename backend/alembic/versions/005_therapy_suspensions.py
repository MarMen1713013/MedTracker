"""track therapy suspensions

Revision ID: 005
Revises: 004
"""
from alembic import op
import sqlalchemy as sa

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "therapy_suspensions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "therapy_id", sa.Integer(), sa.ForeignKey("therapies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("suspended_on", sa.Date(), nullable=False),
        sa.Column("resumed_on", sa.Date(), nullable=True),
    )
    op.create_index("ix_therapy_suspensions_therapy_id", "therapy_suspensions", ["therapy_id"])
    # Legacy inactive therapies have no recorded suspension date. Existing
    # stock entries are kept, but missing days must not be charged on resumption.
    op.execute(
        "INSERT INTO therapy_suspensions (therapy_id, suspended_on) "
        "SELECT id, start_date FROM therapies WHERE is_active = false"
    )


def downgrade() -> None:
    op.drop_table("therapy_suspensions")
