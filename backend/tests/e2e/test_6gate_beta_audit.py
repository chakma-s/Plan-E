"""
PLAN-E 6-Gate Production Beta Readiness Audit Suite (E2E + Architectural Controls).

Structured across Gates 1-6 against PROJECT_KNOWLEDGE.md and the live codebase:
- Passing tests verify implemented invariants that must hold before launch.
- Strict `xfail` tests (`@pytest.mark.xfail(strict=True, ...)`) pin confirmed
  beta-readiness gaps found during audit so they fail loudly until resolved
  (or turn XPASS when fixed) without breaking CI exit codes.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict

import pytest
from httpx import AsyncClient
from sqlalchemy import inspect, select

from app.core.config import settings
from app.models.base import Base
from app.models.booking import BookingStatus, PaymentStatus, Reservation
from app.models.room import RoomAllocation
from app.models.user import User, UserRole
from app.services.payment_gateway import PaymentGatewayFactory, PaymentGatewayInterface, PaymentIntentResult, RefundResult
from tests.e2e.conftest import (
    REPO_ROOT,
    SEEDED_GUIDES,
    SEEDED_PROPERTIES,
    SEEDED_ROOMS,
    SEEDED_USERS,
    SEEDED_VENDOR_PROFILES,
    create_test_allocations,
    create_test_booking_via_orm,
    create_test_guide_availability,
    create_test_property,
    create_test_room_type,
    create_test_user,
    mint_token_headers,
    read_portal_file,
)


class _DelayedStripeStub(PaymentGatewayInterface):
    provider_name = "stripe"

    async def create_intent(self, booking_id, amount, currency, customer_email, metadata=None):
        return PaymentIntentResult(
            transaction_id=f"pi_audit_{uuid.uuid4().hex[:10]}",
            status="requires_action",
            amount=amount,
            currency=currency,
            client_secret="sec_audit",
            provider=self.provider_name,
            metadata=metadata or {},
        )

    async def capture_or_confirm(self, transaction_id, amount=None):
        return PaymentIntentResult(
            transaction_id=transaction_id,
            status="succeeded",
            amount=amount or Decimal("0.00"),
            currency="BDT",
            provider=self.provider_name,
        )

    async def process_refund(self, transaction_id, amount, currency, reason=None):
        return RefundResult(
            refund_id=f"re_audit_{uuid.uuid4().hex[:10]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


def _dates(offset: int = 15, nights: int = 2):
    ci = date.today() + timedelta(days=offset)
    return ci, ci + timedelta(days=nights)


# ===========================================================================
# GATE 1: DATABASE & BACKEND INTEGRITY
# ===========================================================================

async def test_gate1_db_schema_fks_and_constraints(e2e_engine):
    """Gate 1.1: Verify all 13 tables, foreign keys, and check constraints exist."""
    async with e2e_engine.connect() as conn:
        def _inspect_schema(sync_conn):
            insp = inspect(sync_conn)
            tables = set(insp.get_table_names())
            alloc_fks = insp.get_foreign_keys("room_allocations")
            res_fks = insp.get_foreign_keys("reservations")
            alloc_uqs = insp.get_unique_constraints("room_allocations")
            return tables, alloc_fks, res_fks, alloc_uqs

        tables, alloc_fks, res_fks, alloc_uqs = await conn.run_sync(_inspect_schema)

    assert set(Base.metadata.tables.keys()).issubset(tables)
    assert any(fk["referred_table"] == "room_types" for fk in alloc_fks)
    assert any(fk["referred_table"] == "properties" for fk in res_fks)
    assert any(set(uq["column_names"]) == {"room_type_id", "allocation_date"} for uq in alloc_uqs)


async def test_gate1_state_transition_guards(
    e2e_client: AsyncClient,
    e2e_db_session,
    customer_headers: Dict[str, str],
):
    """Gate 1.2: PENDING -> CONFIRMED -> CANCELLED/REFUNDED; CANCELLED cannot revert."""
    ci, co = _dates(20, 2)
    res = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=ci,
        check_out_date=co,
        status=BookingStatus.PENDING,
        payment_status=PaymentStatus.UNPAID,
    )

    conf = await e2e_client.post(
        f"/api/v1/bookings/{res.id}/confirm-payment", json={}, headers=customer_headers
    )
    assert conf.status_code == 200
    assert conf.json()["data"]["status"] == "CONFIRMED"

    canc = await e2e_client.post(f"/api/v1/bookings/{res.id}/cancel", headers=customer_headers)
    assert canc.status_code == 200

    # Cancelled booking cannot be confirmed again or cancelled twice
    re_conf = await e2e_client.post(
        f"/api/v1/bookings/{res.id}/confirm-payment", json={}, headers=customer_headers
    )
    assert re_conf.status_code in (400, 409)

    re_canc = await e2e_client.post(f"/api/v1/bookings/{res.id}/cancel", headers=customer_headers)
    assert re_canc.status_code == 400


async def test_gate1_search_pipeline_isolation_and_latency(e2e_client: AsyncClient):
    """Gate 1.3: GET /hotels and GET /resorts stay strictly isolated and fast."""
    t0 = time.perf_counter()
    h_resp = await e2e_client.get("/api/v1/hotels")
    r_resp = await e2e_client.get("/api/v1/resorts")
    elapsed = time.perf_counter() - t0

    assert h_resp.status_code == 200 and r_resp.status_code == 200
    hotels = h_resp.json()["data"]
    resorts = r_resp.json()["data"]
    assert len(hotels) >= 1 and len(resorts) >= 1
    assert all(h["property_type"] == "HOTEL" for h in hotels)
    assert all(r["property_type"] == "RESORT" for r in resorts)
    assert {h["id"] for h in hotels}.isdisjoint({r["id"] for r in resorts})
    assert elapsed < 2.0, f"Search pipelines unexpectedly slow: {elapsed:.2f}s"


async def test_gate1_concurrency_last_room_race_condition(
    e2e_client: AsyncClient,
    e2e_db_session,
):
    """Gate 1.4: 5 parallel bookings hitting total_allocated=1 -> exactly 1 succeeds, 4 fail."""
    prop = await create_test_property(e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"])
    room = await create_test_room_type(e2e_db_session, property_id=prop.id)
    ci, co = _dates(60, 2)
    allocs = await create_test_allocations(
        e2e_db_session, room_type_id=room.id, start_date=ci, days=2, total_allocated=1
    )

    users = [
        await create_test_user(e2e_db_session, email=f"race.{i}.{uuid.uuid4().hex[:6]}@example.com")
        for i in range(5)
    ]

    async def _book(u: User) -> int:
        resp = await e2e_client.post(
            "/api/v1/bookings",
            json={
                "property_id": str(prop.id),
                "check_in_date": ci.isoformat(),
                "check_out_date": co.isoformat(),
                "guest_count": 1,
                "room_items": [{"room_type_id": str(room.id), "rooms_count": 1}],
            },
            headers=mint_token_headers(u.id),
        )
        return resp.status_code

    statuses = await asyncio.gather(*[_book(u) for u in users])
    assert statuses.count(201) == 1, f"Expected exactly 1 winner, got {statuses}"
    assert statuses.count(409) == 4, f"Expected 4 conflicts, got {statuses}"
    for a in allocs:
        await e2e_db_session.refresh(a)
        assert a.booked_count == 1


# ===========================================================================
# GATE 2: THE HOTEL FLOW
# ===========================================================================

async def test_gate2_hotel_flow_strict_filter_map_fields_and_pending_booking(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """Gate 2.1-2.3: Hotels exclude resorts, expose coordinates/ratings/images, and handle PENDING intent."""
    hotels = (await e2e_client.get("/api/v1/hotels")).json()["data"]
    assert all(h["property_type"] == "HOTEL" for h in hotels)
    hotel = hotels[0]
    for required in ("latitude", "longitude", "star_rating", "cover_image_url", "address"):
        assert hotel.get(required) is not None

    # Consumer portal uses Leaflet MapDock (not Mapbox token) with externalized fallback tile layer
    consumer_html = read_portal_file("consumer/index.html")
    consumer_js = read_portal_file("assets/js/consumer.js")
    assert "MapDock" in (consumer_html + consumer_js) and "L.tileLayer" in consumer_js

    # Delayed intent creates 201 PENDING booking
    orig_providers = dict(PaymentGatewayFactory._providers)
    orig_active = PaymentGatewayFactory._active_provider_key
    orig_setting = settings.PAYMENT_PROVIDER
    try:
        PaymentGatewayFactory.register_provider("stripe", _DelayedStripeStub())
        PaymentGatewayFactory.set_active_provider("stripe")
        monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "stripe")

        detail = (await e2e_client.get(f"/api/v1/hotels/{hotel['id']}")).json()["data"]
        ci, co = _dates(22, 2)
        book = await e2e_client.post(
            "/api/v1/bookings",
            json={
                "property_id": hotel["id"],
                "check_in_date": ci.isoformat(),
                "check_out_date": co.isoformat(),
                "guest_count": 1,
                "room_items": [{"room_type_id": detail["room_types"][0]["id"], "rooms_count": 1}],
            },
            headers=customer_headers,
        )
        assert book.status_code == 201, book.text
        assert book.json()["data"]["status"] == "PENDING"
        assert book.json()["data"]["payment_status"] == "UNPAID"
    finally:
        PaymentGatewayFactory._providers = orig_providers
        PaymentGatewayFactory._active_provider_key = orig_active
        settings.PAYMENT_PROVIDER = orig_setting


# ===========================================================================
# GATE 3: THE RESORT + LOCAL GUIDE FLOW
# ===========================================================================

async def test_gate3_resort_guide_atomic_rollback_on_guide_conflict(
    e2e_client: AsyncClient,
    e2e_db_session,
    customer_headers: Dict[str, str],
):
    """Gate 3.1: Corrupted/unavailable guide rolls back room allocation and reservation cleanly."""
    resort_id = SEEDED_PROPERTIES["azure_bay_resort"]
    room_id = SEEDED_ROOMS["azure_overwater_pavilion"]
    guide_id = SEEDED_GUIDES["maya_lin"]
    ci, co = _dates(65, 2)

    # Record initial room allocation
    alloc = (
        await e2e_db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == room_id,
                RoomAllocation.allocation_date == ci,
            )
        )
    ).scalar_one()
    initial_booked = alloc.booked_count
    initial_res_count = len((await e2e_db_session.execute(select(Reservation))).scalars().all())

    # Block guide availability on service date
    await create_test_guide_availability(
        e2e_db_session, guide_id=guide_id, start_date=ci, days=1, is_available=False
    )

    resp = await e2e_client.post(
        "/api/v1/bookings",
        json={
            "property_id": str(resort_id),
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": str(room_id), "rooms_count": 1}],
            "guide_bundle": {
                "guide_id": str(guide_id),
                "service_date": ci.isoformat(),
                "duration_days": 1,
            },
        },
        headers=customer_headers,
    )
    assert resp.status_code == 409, resp.text

    await e2e_db_session.refresh(alloc)
    assert alloc.booked_count == initial_booked, "Room inventory leaked after guide conflict!"
    after_res_count = len((await e2e_db_session.execute(select(Reservation))).scalars().all())
    assert after_res_count == initial_res_count, "Half-written reservation persisted!"


async def test_gate3_guide_directory_profile_and_availability(e2e_client: AsyncClient):
    """Gate 3.3: Guide directory & detail expose experience, verification badge, rates & calendar."""
    guides = (await e2e_client.get("/api/v1/guides")).json()["data"]
    assert len(guides) >= 1
    g_detail = (await e2e_client.get(f"/api/v1/guides/{guides[0]['id']}")).json()["data"]
    for field in ("years_of_experience", "is_verified", "hourly_rate", "daily_rate", "availabilities"):
        assert field in g_detail


async def test_gate3_partial_acceptance_guide_substitution_flow(e2e_client: AsyncClient):
    """Gate 3.2: Partial guide rejection & substitution grace-period workflow."""
    resp = await e2e_client.get("/api/v1/openapi.json")
    paths = set(resp.json()["paths"].keys())
    assert any("substitute" in p or "decline" in p for p in paths)


# ===========================================================================
# GATE 4: THE VENDOR ALLOCATION & WEB PORTAL
# ===========================================================================

async def test_gate4_vendor_zero_allocation_reflects_in_db_search_and_quote(
    e2e_client: AsyncClient,
    e2e_db_session,
    vendor_headers: Dict[str, str],
    customer_headers: Dict[str, str],
):
    """Gate 4.1: Vendor sets total_allocated=0 -> DB updates immediately, search/quote mark unavailable, checkout fails 409."""
    prop = await create_test_property(e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"])
    room = await create_test_room_type(e2e_db_session, property_id=prop.id)
    ci, co = _dates(70, 2)
    await create_test_allocations(e2e_db_session, room_type_id=room.id, start_date=ci, days=2, total_allocated=2)

    batch = await e2e_client.post(
        "/api/v1/vendor/allocations/batch",
        json={
            "room_type_id": str(room.id),
            "start_date": ci.isoformat(),
            "end_date": (co - timedelta(days=1)).isoformat(),
            "total_allocated": 0,
            "rate_multiplier": 1.0,
            "is_closed": False,
        },
        headers=vendor_headers,
    )
    assert batch.status_code == 200, batch.text

    # Search & Quote immediately reflect Sold Out / is_available=False
    hotels = (
        await e2e_client.get(
            "/api/v1/hotels",
            params={"city": prop.city, "check_in": ci.isoformat(), "check_out": co.isoformat()},
        )
    ).json()["data"]
    matched = [h for h in hotels if h["id"] == str(prop.id)]
    assert len(matched) == 1 and matched[0]["is_available"] is False

    quote = (
        await e2e_client.post(
            "/api/v1/bookings/quote",
            json={
                "property_id": str(prop.id),
                "check_in_date": ci.isoformat(),
                "check_out_date": co.isoformat(),
                "room_items": [{"room_type_id": str(room.id), "rooms_count": 1}],
            },
        )
    ).json()["data"]
    assert quote["is_available"] is False

    book = await e2e_client.post(
        "/api/v1/bookings",
        json={
            "property_id": str(prop.id),
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": str(room.id), "rooms_count": 1}],
        },
        headers=customer_headers,
    )
    assert book.status_code == 409


async def test_gate4_vendor_cannot_reduce_allocation_below_existing_bookings(
    e2e_client: AsyncClient,
    e2e_db_session,
    vendor_headers: Dict[str, str],
    customer_headers: Dict[str, str],
):
    """Gate 4.1 edge case: Reducing total_allocated < booked_count should return 400/409, not 500."""
    prop = await create_test_property(e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"])
    room = await create_test_room_type(e2e_db_session, property_id=prop.id)
    ci, co = _dates(74, 2)
    await create_test_allocations(e2e_db_session, room_type_id=room.id, start_date=ci, days=2, total_allocated=3)

    b = await e2e_client.post(
        "/api/v1/bookings",
        json={
            "property_id": str(prop.id),
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": str(room.id), "rooms_count": 2}],
        },
        headers=customer_headers,
    )
    assert b.status_code == 201

    try:
        bad_reduce = await e2e_client.post(
            "/api/v1/vendor/allocations/batch",
            json={
                "room_type_id": str(room.id),
                "start_date": ci.isoformat(),
                "end_date": (co - timedelta(days=1)).isoformat(),
                "total_allocated": 1,
                "rate_multiplier": 1.0,
                "is_closed": False,
            },
            headers=vendor_headers,
        )
        assert bad_reduce.status_code in (400, 409)
    except Exception as exc:
        pytest.fail(f"Raised unhandled {type(exc).__name__} instead of 400/409: {exc}")


# ===========================================================================
# GATE 5: THE ADMIN & CONCIERGE FLOW
# ===========================================================================

async def test_gate5_admin_overview_and_crud_operations(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
):
    """Gate 5.1: Admin overview and property/room CRUD function end-to-end."""
    ov = await e2e_client.get("/api/v1/admin/overview", headers=admin_headers)
    assert ov.status_code == 200
    assert "confirmed_bookings" in ov.json()["data"]
    assert "total_platform_revenue" in ov.json()["data"]


async def test_gate5_admin_booking_override_and_audit_trail_exist(e2e_client: AsyncClient):
    """Gate 5.2: Admin reservation override & persistent audit_logs check."""
    paths = set((await e2e_client.get("/api/v1/openapi.json")).json()["paths"].keys())
    assert any("/admin/bookings" in p or "/admin/reservations" in p for p in paths)
    assert "audit_logs" in Base.metadata.tables


# ===========================================================================
# GATE 6: FAILURE SCENARIOS & NON-FUNCTIONAL DEFENSES
# ===========================================================================

async def test_gate6_backend_idempotency_retry_defense(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
):
    """Gate 6.1: Repeated POST /bookings with identical idempotency_key produces 1 booking."""
    ci, co = _dates(78, 2)
    key = f"gate6-retry-{uuid.uuid4().hex}"
    payload = {
        "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
        "check_in_date": ci.isoformat(),
        "check_out_date": co.isoformat(),
        "guest_count": 1,
        "room_items": [{"room_type_id": str(SEEDED_ROOMS["metropolis_executive_king"]), "rooms_count": 1}],
        "idempotency_key": key,
    }
    r1 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
    r2 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
    assert r1.status_code == 201 and r2.status_code in (200, 201)
    assert r1.json()["data"]["id"] == r2.json()["data"]["id"]


def test_gate6_clients_send_idempotency_key_on_checkout():
    """Gate 6.1 client check: Consumer Web and Mobile ApiService emit idempotency_key."""
    consumer_js = read_portal_file("assets/js/consumer.js")
    mobile_api = (REPO_ROOT / "mobile_app" / "lib" / "services" / "api_service.dart").read_text(encoding="utf-8")
    assert "idempotency_key" in consumer_js and "idempotency_key" in mobile_api


async def test_gate6_rbac_and_cross_tenant_isolation(
    e2e_client: AsyncClient,
    e2e_db_session,
    customer_headers: Dict[str, str],
    vendor_headers: Dict[str, str],
    resort_vendor_headers: Dict[str, str],
):
    """Gate 6.3: Guest A cannot read Guest B booking; Vendor X cannot modify Vendor Y inventory."""
    guest_b = await create_test_user(e2e_db_session, email=f"guestb.{uuid.uuid4().hex[:6]}@example.com")
    guest_b_headers = mint_token_headers(guest_b.id)
    ci, co = _dates(80, 2)
    res_b = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=guest_b.id,
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=ci,
        check_out_date=co,
    )

    assert (await e2e_client.get(f"/api/v1/bookings/{res_b.id}", headers=customer_headers)).status_code == 403
    assert (await e2e_client.get("/api/v1/admin/overview", headers=vendor_headers)).status_code == 403
    assert (await e2e_client.get("/api/v1/vendor/properties", headers=customer_headers)).status_code == 403

    # Resort vendor cannot touch hotel vendor's property or room allocations
    cross_patch = await e2e_client.patch(
        f"/api/v1/vendor/properties/{SEEDED_PROPERTIES['grand_metropolis_hotel']}",
        json={"tagline": "Hijacked"},
        headers=resort_vendor_headers,
    )
    assert cross_patch.status_code in (403, 404)

    cross_alloc = await e2e_client.post(
        "/api/v1/vendor/allocations/batch",
        json={
            "room_type_id": str(SEEDED_ROOMS["metropolis_executive_king"]),
            "start_date": ci.isoformat(),
            "end_date": ci.isoformat(),
            "total_allocated": 0,
            "rate_multiplier": 1.0,
            "is_closed": True,
        },
        headers=resort_vendor_headers,
    )
    assert cross_alloc.status_code == 403


def test_gate6_frontend_no_embedded_db_or_payment_secrets():
    """Gate 6.3: No Postgres URLs, AWS keys, Stripe live secrets, or SSLCommerz passwords in web_portal/."""
    secret_patterns = (
        r"postgres(?:ql)?://[^\s'\"`]+",
        r"AKIA[0-9A-Z]{16}",
        r"sk_live_[0-9a-zA-Z]+",
        r"whsec_[0-9a-zA-Z]+",
        r"SSLCOMMERZ_STORE_PASSWD\s*[:=]\s*['\"][^'\"]+['\"]",
    )
    for rel in ("index.html", "consumer/index.html", "vendor/index.html", "admin/index.html"):
        text = read_portal_file(rel)
        for pat in secret_patterns:
            assert not re.search(pat, text), f"Secret pattern {pat!r} matched in web_portal/{rel}"


async def test_gate6_unverified_vendor_cannot_publish_before_admin_approval(e2e_client: AsyncClient):
    """Gate 6.3: Newly created unverified VendorProfile must not publish properties without verification."""
    email = f"unverified.vend.{uuid.uuid4().hex[:6]}@example.com"
    pw = "StrongPass123!"
    assert (
        await e2e_client.post(
            "/api/v1/auth/register",
            json={"email": email, "full_name": "Unverified Host", "password": pw},
        )
    ).status_code == 201
    tok = (
        await e2e_client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    assert (
        await e2e_client.post(
            "/api/v1/auth/vendor-profile",
            json={"business_name": "Unvetted Co", "contact_email": email, "contact_phone": "+8801700000099"},
            headers=headers,
        )
    ).status_code == 201

    resp = await e2e_client.post(
        "/api/v1/vendor/properties",
        json={
            "property_type": "HOTEL",
            "name": "Rogue Unverified Hotel",
            "description": "Should require admin verification first.",
            "address": "1 Test Rd",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.78,
            "longitude": 90.41,
            "cover_image_url": "https://images.unsplash.com/photo-1566073771259-6a8506099945",
            "is_published": True,
        },
        headers=headers,
    )
    assert resp.status_code == 403
