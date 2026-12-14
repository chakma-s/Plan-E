"""Reconcile reservations.expires_at drift and enforce financial/review/room constraints

Revision ID: 20261208_0002_reconcile_schema_constraints
Revises: 20260905_0001_initial_schema
Create Date: 2026-12-08 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "20261208_0002_reconcile_schema_constraints"
down_revision: Union[str, None] = "20260905_0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "reservations",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_reservations_expires_at", "reservations", ["expires_at"])

    # Use batch_alter_table so CHECK / UNIQUE constraint changes work on both PostgreSQL & SQLite
    with op.batch_alter_table("room_allocations") as batch_op:
        batch_op.create_check_constraint(
            "chk_rate_multiplier_positive", "rate_multiplier > 0"
        )

    with op.batch_alter_table("reservations") as batch_op:
        batch_op.create_check_constraint(
            "chk_room_subtotal_non_negative", "room_subtotal >= 0"
        )
        batch_op.create_check_constraint(
            "chk_guide_subtotal_non_negative", "guide_subtotal >= 0"
        )
        batch_op.create_check_constraint(
            "chk_platform_fee_non_negative", "platform_fee >= 0"
        )
        batch_op.create_check_constraint(
            "chk_tax_amount_non_negative", "tax_amount >= 0"
        )

    with op.batch_alter_table("reviews") as batch_op:
        batch_op.create_check_constraint(
            "chk_review_target_xor",
            "(target_type = 'PROPERTY' AND property_id IS NOT NULL AND guide_id IS NULL) OR "
            "(target_type = 'GUIDE' AND guide_id IS NOT NULL AND property_id IS NULL)",
        )
        batch_op.create_unique_constraint(
            "uq_review_reservation_user_target",
            ["reservation_id", "user_id", "target_type"],
        )

    op.create_index(
        "uq_reservations_provider_tx",
        "reservations",
        ["payment_provider", "payment_transaction_id"],
        unique=True,
        sqlite_where=sa.text("payment_transaction_id IS NOT NULL"),
        postgresql_where=sa.text("payment_transaction_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_reservations_provider_tx", table_name="reservations")

    with op.batch_alter_table("reviews") as batch_op:
        batch_op.drop_constraint("uq_review_reservation_user_target", type_="unique")
        batch_op.drop_constraint("chk_review_target_xor", type_="check")

    with op.batch_alter_table("reservations") as batch_op:
        batch_op.drop_constraint("chk_tax_amount_non_negative", type_="check")
        batch_op.drop_constraint("chk_platform_fee_non_negative", type_="check")
        batch_op.drop_constraint("chk_guide_subtotal_non_negative", type_="check")
        batch_op.drop_constraint("chk_room_subtotal_non_negative", type_="check")

    with op.batch_alter_table("room_allocations") as batch_op:
        batch_op.drop_constraint("chk_rate_multiplier_positive", type_="check")

    op.drop_index("ix_reservations_expires_at", table_name="reservations")
    op.drop_column("reservations", "expires_at")
