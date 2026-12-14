"""Initial unified schema with multi-jurisdiction indexes and allocation constraints

Revision ID: 20260905_0001_initial_schema
Revises: 
Create Date: 2026-09-05 20:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '20260905_0001_initial_schema'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID_TYPE = sa.Uuid(as_uuid=True).with_variant(postgresql.UUID(as_uuid=True), "postgresql")
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("phone_number", sa.String(length=50), nullable=True),
        sa.Column(
            "role",
            sa.Enum("CUSTOMER", "VENDOR", "ADMIN", "GUIDE", name="user_role"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_id", "users", ["id"])
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "vendor_profiles",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_name", sa.String(length=255), nullable=False),
        sa.Column("tax_id", sa.String(length=100), nullable=True),
        sa.Column("contact_email", sa.String(length=255), nullable=False),
        sa.Column("contact_phone", sa.String(length=50), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_vendor_profiles_user_id"),
    )
    op.create_index("ix_vendor_profiles_id", "vendor_profiles", ["id"])

    op.create_table(
        "otp_verifications",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("target", sa.String(length=255), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("otp_code", sa.String(length=128), nullable=False),
        sa.Column("purpose", sa.String(length=50), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_otp_verifications_id", "otp_verifications", ["id"])
    op.create_index("ix_otp_verifications_target", "otp_verifications", ["target"])

    op.create_table(
        "properties",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("vendor_id", UUID_TYPE, sa.ForeignKey("vendor_profiles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "property_type",
            sa.Enum("HOTEL", "RESORT", name="property_type"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("tagline", sa.String(length=255), nullable=True),
        sa.Column("address", sa.String(length=255), nullable=False),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=False),
        sa.Column("postal_code", sa.String(length=50), nullable=True),
        sa.Column("latitude", sa.Numeric(10, 7), nullable=False),
        sa.Column("longitude", sa.Numeric(10, 7), nullable=False),
        sa.Column("star_rating", sa.Numeric(2, 1), nullable=False),
        sa.Column("review_score", sa.Numeric(3, 2), nullable=False),
        sa.Column("review_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cover_image_url", sa.String(length=500), nullable=False),
        sa.Column("gallery_images", JSON_TYPE, nullable=False),
        sa.Column("amenities", JSON_TYPE, nullable=False),
        sa.Column("check_in_time", sa.Time(), nullable=False),
        sa.Column("check_out_time", sa.Time(), nullable=False),
        sa.Column("cancellation_policy", sa.Text(), nullable=False),
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_properties_id", "properties", ["id"])
    op.create_index("ix_properties_vendor_id", "properties", ["vendor_id"])
    op.create_index("ix_properties_property_type", "properties", ["property_type"])
    op.create_index("ix_properties_slug", "properties", ["slug"], unique=True)
    op.create_index("ix_properties_city", "properties", ["city"])
    op.create_index("ix_properties_geo", "properties", ["latitude", "longitude"])
    op.create_index("ix_properties_type_geo", "properties", ["property_type", "latitude", "longitude"])

    op.create_table(
        "room_types",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("property_id", UUID_TYPE, sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("max_occupancy", sa.Integer(), nullable=False),
        sa.Column("bed_configuration", sa.String(length=100), nullable=False),
        sa.Column("base_price_per_night", sa.Numeric(10, 2), nullable=False),
        sa.Column("amenities", JSON_TYPE, nullable=False),
        sa.Column("images", JSON_TYPE, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_room_types_id", "room_types", ["id"])
    op.create_index("ix_room_types_property_id", "room_types", ["property_id"])

    op.create_table(
        "room_allocations",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("room_type_id", UUID_TYPE, sa.ForeignKey("room_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("allocation_date", sa.Date(), nullable=False),
        sa.Column("total_allocated", sa.Integer(), nullable=False),
        sa.Column("booked_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rate_multiplier", sa.Numeric(4, 2), nullable=False),
        sa.Column("is_closed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_type_id", "allocation_date", name="uq_room_type_date"),
        sa.CheckConstraint("total_allocated >= 0", name="chk_total_allocated_non_negative"),
        sa.CheckConstraint("booked_count >= 0", name="chk_booked_count_non_negative"),
        sa.CheckConstraint("booked_count <= total_allocated", name="chk_booked_le_allocated"),
    )
    op.create_index("ix_room_allocations_id", "room_allocations", ["id"])
    op.create_index("ix_allocations_lookup", "room_allocations", ["room_type_id", "allocation_date", "is_closed"])

    op.create_table(
        "local_guides",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("vendor_id", UUID_TYPE, sa.ForeignKey("vendor_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("headline", sa.String(length=255), nullable=False),
        sa.Column("bio", sa.Text(), nullable=False),
        sa.Column("profile_photo_url", sa.String(length=500), nullable=False),
        sa.Column("languages", JSON_TYPE, nullable=False),
        sa.Column("years_of_experience", sa.Integer(), nullable=False),
        sa.Column("license_number", sa.String(length=100), nullable=True),
        sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("daily_rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("specialties", JSON_TYPE, nullable=False),
        sa.Column("rating", sa.Numeric(3, 2), nullable=False),
        sa.Column("review_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_local_guides_user_id"),
    )
    op.create_index("ix_local_guides_id", "local_guides", ["id"])
    op.create_index("ix_local_guides_rating", "local_guides", ["rating"])

    op.create_table(
        "resort_guide_associations",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("resort_id", UUID_TYPE, sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("guide_id", UUID_TYPE, sa.ForeignKey("local_guides.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("resort_id", "guide_id", name="uq_resort_guide"),
    )
    op.create_index("ix_resort_guide_associations_id", "resort_guide_associations", ["id"])
    op.create_index("ix_resort_guide_lookup", "resort_guide_associations", ["resort_id", "guide_id"])

    op.create_table(
        "guide_availabilities",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("guide_id", UUID_TYPE, sa.ForeignKey("local_guides.id", ondelete="CASCADE"), nullable=False),
        sa.Column("availability_date", sa.Date(), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_booked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("guide_id", "availability_date", name="uq_guide_date"),
    )
    op.create_index("ix_guide_availabilities_id", "guide_availabilities", ["id"])
    op.create_index(
        "ix_guide_avail_lookup",
        "guide_availabilities",
        ["guide_id", "availability_date", "is_available", "is_booked"],
    )

    op.create_table(
        "reservations",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("reservation_code", sa.String(length=20), nullable=False),
        sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("property_id", UUID_TYPE, sa.ForeignKey("properties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "booking_type",
            sa.Enum("HOTEL_ONLY", "RESORT_ONLY", "RESORT_WITH_GUIDE", name="booking_type"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("PENDING", "CONFIRMED", "CANCELLED", "COMPLETED", "REFUNDED", name="booking_status"),
            nullable=False,
        ),
        sa.Column(
            "payment_status",
            sa.Enum("UNPAID", "PAID", "REFUNDED", "FAILED", name="payment_status"),
            nullable=False,
        ),
        sa.Column("payment_provider", sa.String(length=50), nullable=True),
        sa.Column("payment_transaction_id", sa.String(length=120), nullable=True),
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("check_in_date", sa.Date(), nullable=False),
        sa.Column("check_out_date", sa.Date(), nullable=False),
        sa.Column("total_nights", sa.Integer(), nullable=False),
        sa.Column("guest_count", sa.Integer(), nullable=False),
        sa.Column("room_subtotal", sa.Numeric(10, 2), nullable=False),
        sa.Column("guide_subtotal", sa.Numeric(10, 2), nullable=False),
        sa.Column("platform_fee", sa.Numeric(10, 2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("total_amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("special_requests", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("total_nights > 0", name="chk_total_nights_positive"),
        sa.CheckConstraint("guest_count > 0", name="chk_guest_count_positive"),
        sa.CheckConstraint("check_out_date > check_in_date", name="chk_checkout_gt_checkin"),
        sa.CheckConstraint("total_amount >= 0", name="chk_total_amount_non_negative"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_reservations_user_idempotency"),
    )
    op.create_index("ix_reservations_id", "reservations", ["id"])
    op.create_index("ix_reservations_reservation_code", "reservations", ["reservation_code"], unique=True)
    op.create_index("ix_reservations_user_id", "reservations", ["user_id"])
    op.create_index("ix_reservations_property_id", "reservations", ["property_id"])
    op.create_index("ix_reservations_status", "reservations", ["status"])
    op.create_index("ix_reservations_payment_transaction_id", "reservations", ["payment_transaction_id"])
    op.create_index("ix_reservations_idempotency_key", "reservations", ["idempotency_key"])
    op.create_index("ix_reservations_user_status", "reservations", ["user_id", "status"])
    op.create_index("ix_reservations_property_created", "reservations", ["property_id", "created_at"])

    op.create_table(
        "room_booking_items",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("reservation_id", UUID_TYPE, sa.ForeignKey("reservations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("room_type_id", UUID_TYPE, sa.ForeignKey("room_types.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("rooms_count", sa.Integer(), nullable=False),
        sa.Column("price_per_night", sa.Numeric(10, 2), nullable=False),
        sa.Column("total_price", sa.Numeric(10, 2), nullable=False),
    )
    op.create_index("ix_room_booking_items_id", "room_booking_items", ["id"])
    op.create_index("ix_room_booking_items_reservation_id", "room_booking_items", ["reservation_id"])

    op.create_table(
        "guide_booking_items",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("reservation_id", UUID_TYPE, sa.ForeignKey("reservations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("guide_id", UUID_TYPE, sa.ForeignKey("local_guides.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("daily_rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("total_guide_fee", sa.Numeric(10, 2), nullable=False),
        sa.Column("special_requirements", sa.Text(), nullable=True),
    )
    op.create_index("ix_guide_booking_items_id", "guide_booking_items", ["id"])
    op.create_index("ix_guide_booking_items_reservation_id", "guide_booking_items", ["reservation_id"])

    op.create_table(
        "reviews",
        sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
        sa.Column("reservation_id", UUID_TYPE, sa.ForeignKey("reservations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID_TYPE, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "target_type",
            sa.Enum("PROPERTY", "GUIDE", name="review_target_type"),
            nullable=False,
        ),
        sa.Column("property_id", UUID_TYPE, sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=True),
        sa.Column("guide_id", UUID_TYPE, sa.ForeignKey("local_guides.id", ondelete="CASCADE"), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rating >= 1 AND rating <= 5", name="chk_review_rating_range"),
    )
    op.create_index("ix_reviews_id", "reviews", ["id"])
    op.create_index("ix_reviews_reservation_id", "reviews", ["reservation_id"])
    op.create_index("ix_reviews_user_id", "reviews", ["user_id"])
    op.create_index("ix_reviews_property", "reviews", ["property_id"])
    op.create_index("ix_reviews_guide", "reviews", ["guide_id"])


def downgrade() -> None:
    op.drop_table("reviews")
    op.drop_table("guide_booking_items")
    op.drop_table("room_booking_items")
    op.drop_table("reservations")
    op.drop_table("guide_availabilities")
    op.drop_table("resort_guide_associations")
    op.drop_table("local_guides")
    op.drop_table("room_allocations")
    op.drop_table("room_types")
    op.drop_table("properties")
    op.drop_table("otp_verifications")
    op.drop_table("vendor_profiles")
    op.drop_table("users")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for enum_name in (
            "review_target_type",
            "payment_status",
            "booking_status",
            "booking_type",
            "property_type",
            "user_role",
        ):
            sa.Enum(name=enum_name).drop(bind, checkfirst=True)
