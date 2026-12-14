"""Add regional_policy_overrides table for shared multi-worker compliance config

Revision ID: 20261211_0003_regional_policy_overrides
Revises: 20261208_0002_reconcile_schema_constraints
Create Date: 2026-12-11 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "20261211_0003_regional_policy_overrides"
down_revision: Union[str, None] = "20261208_0002_reconcile_schema_constraints"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "regional_policy_overrides",
        sa.Column("setting_key", sa.String(length=32), nullable=False),
        sa.Column("region_code", sa.String(length=16), nullable=False, server_default="GLOBAL"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("setting_key"),
    )


def downgrade() -> None:
    op.drop_table("regional_policy_overrides")
