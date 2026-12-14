"""
Smoke tests verifying E2E-M1 test infrastructure guarantees:
1. Database URL & engine isolation (never bound to backend/plane.db) + SHA-256 verification.
2. Health endpoint & seeded Hotels, Resorts, and Guides catalog endpoints.
3. Strict per-test database isolation across sequential tests.
4. Seeded role authentication & header helpers (Admin, Vendor, Customer).
5. Static web_portal serving & PortalHTMLInspector extraction.
6. Deterministic async entity factory helpers.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import engine as app_default_engine
from app.models.booking import BookingStatus, BookingType, PaymentStatus
from app.models.property import PropertyType
from app.models.review import ReviewTargetType
from app.models.user import User, UserRole
from tests.e2e.conftest import (
    EXPECTED_PLANE_DB_SHA256,
    PLANE_DB_PATH,
    PortalHTMLInspector,
    SEEDED_USERS,
    compute_sha256,
    create_test_allocations,
    create_test_booking_via_orm,
    create_test_guide,
    create_test_guide_availability,
    create_test_property,
    create_test_review,
    create_test_room_type,
    create_test_user,
    create_test_vendor_profile,
    extract_dom_ids,
    extract_inline_scripts,
    mint_token_headers,
    read_portal_file,
)


def test_plane_db_hash_and_url_isolation():
    """Verify neither settings nor app engine points to plane.db, and plane.db hash matches."""
    assert "plane.db" not in settings.DATABASE_URL
    assert "plane.db" not in str(app_default_engine.url)
    assert settings.ENVIRONMENT == "testing"
    assert compute_sha256(PLANE_DB_PATH) == EXPECTED_PLANE_DB_SHA256


async def test_health_and_seeded_catalog_smoke(e2e_client: AsyncClient):
    """Verify /health and seeded catalog endpoints respond 200 with expected records."""
    health_resp = await e2e_client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "healthy"

    hotels_resp = await e2e_client.get("/api/v1/hotels")
    assert hotels_resp.status_code == 200
    hotels_data = hotels_resp.json()["data"]
    assert len(hotels_data) >= 2

    resorts_resp = await e2e_client.get("/api/v1/resorts")
    assert resorts_resp.status_code == 200
    resorts_data = resorts_resp.json()["data"]
    assert len(resorts_data) >= 2

    guides_resp = await e2e_client.get("/api/v1/guides")
    assert guides_resp.status_code == 200
    guides_data = guides_resp.json()["data"]
    assert len(guides_data) >= 3


async def test_per_test_db_isolation_part1_write(
    e2e_db_session: AsyncSession, e2e_db_path: Path
):
    """Create a unique user in test 1's isolated DB copy and commit."""
    assert "plane.db" not in str(e2e_db_path)
    assert e2e_db_path.exists()

    user = await create_test_user(
        e2e_db_session,
        email="smoke.isolation.canary@example.com",
        full_name="Isolation Canary",
    )
    assert user.email == "smoke.isolation.canary@example.com"


async def test_per_test_db_isolation_part2_clean_state(e2e_db_session: AsyncSession):
    """Verify user committed in part 1 does NOT exist in part 2's fresh isolated DB."""
    res = await e2e_db_session.execute(
        select(User).where(User.email == "smoke.isolation.canary@example.com")
    )
    assert res.scalar_one_or_none() is None


async def test_role_auth_helpers_smoke(
    e2e_client: AsyncClient,
    admin_headers: dict[str, str],
    vendor_headers: dict[str, str],
    resort_vendor_headers: dict[str, str],
    dhaka_vendor_headers: dict[str, str],
    customer_headers: dict[str, str],
    guide_headers: dict[str, str],
):
    """Verify seeded login fixtures and mint_token_headers authenticate via /auth/me."""
    expected_roles = [
        (admin_headers, "ADMIN", SEEDED_USERS["admin"]["email"]),
        (vendor_headers, "VENDOR", SEEDED_USERS["hotel_vendor"]["email"]),
        (resort_vendor_headers, "VENDOR", SEEDED_USERS["resort_vendor"]["email"]),
        (dhaka_vendor_headers, "VENDOR", SEEDED_USERS["dhaka_vendor"]["email"]),
        (customer_headers, "CUSTOMER", SEEDED_USERS["customer"]["email"]),
        (guide_headers, "GUIDE", SEEDED_USERS["guide"]["email"]),
        (
            mint_token_headers(SEEDED_USERS["customer"]["id"]),
            "CUSTOMER",
            SEEDED_USERS["customer"]["email"],
        ),
    ]
    for headers, expected_role, expected_email in expected_roles:
        me_resp = await e2e_client.get("/api/v1/auth/me", headers=headers)
        assert me_resp.status_code == 200
        payload = me_resp.json()["data"]
        assert payload["role"] == expected_role
        assert payload["email"] == expected_email


async def test_web_portal_routes_and_html_inspector_smoke(
    e2e_client: AsyncClient, web_portal_dir: Path
):
    """Verify static web portal routes return 200 with security headers and HTML inspector parses DOM."""
    assert (web_portal_dir / "index.html").is_file()

    for route in ["/", "/consumer", "/vendor", "/admin"]:
        resp = await e2e_client.get(route)
        assert resp.status_code == 200, f"Expected 200 on {route}, got {resp.status_code}"
        assert "text/html" in resp.headers.get("content-type", "")
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"

    svg_resp = await e2e_client.get("/assets/logo_light.svg")
    assert svg_resp.status_code == 200
    assert "svg" in svg_resp.headers.get("content-type", "").lower()

    consumer_html = read_portal_file("consumer/index.html")
    inspector = PortalHTMLInspector()
    inspector.feed(consumer_html)
    inspector.close()

    assert len(inspector.ids) > 10
    assert len(inspector.inline_scripts) == 0
    assert "/assets/js/consumer.js" in consumer_html
    assert extract_dom_ids(consumer_html) == inspector.ids
    assert extract_inline_scripts(consumer_html) == inspector.inline_scripts


async def test_entity_factories_smoke(e2e_db_session: AsyncSession):
    """Verify all async ORM factory helpers build valid linked records cleanly."""
    customer = await create_test_user(
        e2e_db_session,
        email="factory.customer@example.com",
        role=UserRole.CUSTOMER,
    )
    vendor_user = await create_test_user(
        e2e_db_session,
        email="factory.vendor@example.com",
        role=UserRole.VENDOR,
    )
    vendor_profile = await create_test_vendor_profile(
        e2e_db_session,
        vendor_user.id,
        business_name="Factory Resort Ltd",
        is_verified=True,
    )
    resort = await create_test_property(
        e2e_db_session,
        vendor_profile.id,
        property_type=PropertyType.RESORT,
        name="Factory Sanctuary Resort",
    )
    room = await create_test_room_type(
        e2e_db_session,
        resort.id,
        name="Factory Villa",
        base_price_per_night=Decimal("320.00"),
    )
    check_in = date.today() + timedelta(days=10)
    check_out = check_in + timedelta(days=2)
    allocs = await create_test_allocations(
        e2e_db_session, room.id, check_in, days=2, total_allocated=3
    )
    assert len(allocs) == 2

    guide = await create_test_guide(
        e2e_db_session,
        vendor_id=vendor_profile.id,
        resort_ids=[resort.id],
        daily_rate=Decimal("150.00"),
    )
    guide_avails = await create_test_guide_availability(
        e2e_db_session, guide.id, check_in, days=2
    )
    assert len(guide_avails) == 2

    reservation = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=customer.id,
        property_id=resort.id,
        room_type_id=room.id,
        check_in_date=check_in,
        check_out_date=check_out,
        booking_type=BookingType.RESORT_WITH_GUIDE,
        status=BookingStatus.CONFIRMED,
        payment_status=PaymentStatus.PAID,
        guide_id=guide.id,
        guide_service_date=check_in,
    )
    assert reservation.reservation_code.startswith("OTA-E2E-")
    assert reservation.total_amount > Decimal("0.00")

    review = await create_test_review(
        e2e_db_session,
        reservation_id=reservation.id,
        user_id=customer.id,
        target_type=ReviewTargetType.PROPERTY,
        property_id=resort.id,
        rating=5,
    )
    assert review.rating == 5
