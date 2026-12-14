"""Targeted security regression tests for the 2026-12-08 audit remediations."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import time
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.models.booking import BookingStatus, BookingType, PaymentStatus, Reservation
from app.models.guide import LocalGuide
from app.models.user import UserRole
from app.services.payment_gateway import (
    PaymentGatewayFactory,
    PaymentGatewayInterface,
    PaymentIntentResult,
    RefundResult,
)


REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class _RefundCountingGateway(PaymentGatewayInterface):
    provider_name = "refund_counter"

    def __init__(self) -> None:
        self.refund_calls = 0

    async def create_intent(self, booking_id, amount, currency, customer_email, metadata=None):
        return PaymentIntentResult(
            transaction_id=f"tx_{uuid.uuid4().hex[:10]}",
            status="succeeded",
            amount=amount,
            currency=currency,
            provider=self.provider_name,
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
        await asyncio.sleep(0.05)
        self.refund_calls += 1
        return RefundResult(
            refund_id=f"re_{self.refund_calls}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


@pytest.mark.asyncio
async def test_cors_blocks_arbitrary_and_null_origins(client: AsyncClient):
    for bad_origin in ("https://evil.example", "null"):
        resp = await client.options(
            "/api/v1/hotels",
            headers={
                "Origin": bad_origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.headers.get("access-control-allow-origin") != bad_origin


@pytest.mark.asyncio
async def test_otp_default_hint_hidden_and_admin_recovery_replay_blocked(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    # Default: dev_code_hint must be None even in testing
    send_res = await client.post(
        "/api/v1/auth/otp/send",
        json={"target": "admin@plane-travel.com", "purpose": "recovery"},
    )
    assert send_res.status_code == 200
    assert send_res.json()["data"]["dev_code_hint"] is None

    # Even with EXPOSE_DEV_OTP_HINT enabled, recovery without new_password and privileged OTP login are blocked
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    send2 = await client.post(
        "/api/v1/auth/otp/send",
        json={"target": "admin@plane-travel.com", "purpose": "recovery"},
    )
    code = send2.json()["data"]["dev_code_hint"]
    assert code

    # Omitting new_password must fail with 400
    no_pw = await client.post(
        "/api/v1/auth/otp/verify",
        json={"target": "admin@plane-travel.com", "otp_code": code, "purpose": "recovery"},
    )
    assert no_pw.status_code == 400

    # With new_password, ADMIN OTP recovery must still be rejected with 403
    admin_rec = await client.post(
        "/api/v1/auth/otp/verify",
        json={
            "target": "admin@plane-travel.com",
            "otp_code": code,
            "purpose": "recovery",
            "new_password": "NewAdminPassword99!",
        },
    )
    assert admin_rec.status_code == 403


@pytest.mark.asyncio
async def test_concurrent_cancel_triggers_single_refund_and_blocks_post_checkin_cancel(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "john.doe@example.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    hotel = (await client.get("/api/v1/hotels")).json()["data"][0]
    detail = (await client.get(f"/api/v1/hotels/{hotel['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]

    gw = _RefundCountingGateway()
    saved_providers = dict(PaymentGatewayFactory._providers)
    saved_active = PaymentGatewayFactory._active_provider_key
    try:
        PaymentGatewayFactory.register_provider("refund_counter", gw)
        PaymentGatewayFactory.set_active_provider("refund_counter")
        monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "refund_counter")

        ci = (date.today() + timedelta(days=30)).isoformat()
        co = (date.today() + timedelta(days=32)).isoformat()
        book = await client.post(
            "/api/v1/bookings",
            json={
                "property_id": hotel["id"],
                "check_in_date": ci,
                "check_out_date": co,
                "guest_count": 1,
                "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            },
            headers=headers,
        )
        assert book.status_code == 201
        res_id = book.json()["data"]["id"]

        # Concurrent cancellations must invoke refund at most once
        r1, r2 = await asyncio.gather(
            client.post(f"/api/v1/bookings/{res_id}/cancel", headers=headers),
            client.post(f"/api/v1/bookings/{res_id}/cancel", headers=headers),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses[0] == 200
        assert statuses[1] in (400, 409)
        assert gw.refund_calls == 1

        # Past/today check_in_date cancellation by traveler must be blocked
        user_id = uuid.UUID(book.json()["data"]["user_id"])
        past_res = Reservation(
            reservation_code=f"OTA-PAST-{uuid.uuid4().hex[:6]}",
            user_id=user_id,
            property_id=uuid.UUID(hotel["id"]),
            booking_type=BookingType.HOTEL_ONLY,
            status=BookingStatus.CONFIRMED,
            payment_status=PaymentStatus.PAID,
            payment_provider="refund_counter",
            total_nights=2,
            guest_count=1,
            check_in_date=date.today() - timedelta(days=3),
            check_out_date=date.today() - timedelta(days=1),
            room_subtotal=Decimal("200.00"),
            guide_subtotal=Decimal("0.00"),
            platform_fee=Decimal("9.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("209.00"),
            currency="BDT",
        )
        db_session.add(past_res)
        await db_session.commit()
        await db_session.refresh(past_res)

        past_cancel = await client.post(f"/api/v1/bookings/{past_res.id}/cancel", headers=headers)
        assert past_cancel.status_code == 400
    finally:
        PaymentGatewayFactory._providers = saved_providers
        PaymentGatewayFactory._active_provider_key = saved_active


@pytest.mark.asyncio
async def test_client_region_header_cannot_arbitrage_quote_or_pending_review_blocked(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    hotel = (await client.get("/api/v1/hotels")).json()["data"][0]
    detail = (await client.get(f"/api/v1/hotels/{hotel['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]
    ci = (date.today() + timedelta(days=15)).isoformat()
    co = (date.today() + timedelta(days=17)).isoformat()

    q_bd = await client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": hotel["id"],
            "check_in_date": ci,
            "check_out_date": co,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "region_code": "GLOBAL",
        },
        headers={"X-Region-Code": "US"},
    )
    q_us = await client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": hotel["id"],
            "check_in_date": ci,
            "check_out_date": co,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "region_code": "BD",
        },
        headers={"CF-IPCountry": "US"},
    )
    assert q_bd.status_code == 200 and q_us.status_code == 200
    assert q_bd.json()["data"]["total_amount"] == q_us.json()["data"]["total_amount"]
    assert q_bd.json()["data"]["platform_fee_percentage"] == 4.5

    # Search > 90 nights and SQL wildcard '%' escaping
    dos_search = await client.get(
        "/api/v1/hotels",
        params={"check_in": ci, "check_out": (date.today() + timedelta(days=200)).isoformat()},
    )
    assert dos_search.status_code in (400, 422)

    wildcard_search = await client.get("/api/v1/hotels", params={"city": "%%%"})
    assert wildcard_search.status_code == 200
    assert wildcard_search.json()["data"] == []

    # Unpaid PENDING booking must not accept reviews
    tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "john.doe@example.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    class _PendingGw(PaymentGatewayInterface):
        provider_name = "pending_rev"

        async def create_intent(self, booking_id, amount, currency, customer_email, metadata=None):
            return PaymentIntentResult(
                transaction_id=f"tx_{uuid.uuid4().hex[:8]}",
                status="pending",
                amount=amount,
                currency=currency,
                provider=self.provider_name,
            )

        async def capture_or_confirm(self, transaction_id, amount=None):
            return PaymentIntentResult(transaction_id=transaction_id, status="pending", amount=amount or Decimal("0"), currency="BDT", provider=self.provider_name)

        async def process_refund(self, transaction_id, amount, currency, reason=None):
            return RefundResult(refund_id="re_1", transaction_id=transaction_id, amount=amount, currency=currency, status="succeeded", provider=self.provider_name)

    saved_providers = dict(PaymentGatewayFactory._providers)
    saved_active = PaymentGatewayFactory._active_provider_key
    try:
        PaymentGatewayFactory.register_provider("pending_rev", _PendingGw())
        PaymentGatewayFactory.set_active_provider("pending_rev")
        monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "pending_rev")
        b = await client.post(
            "/api/v1/bookings",
            json={
                "property_id": hotel["id"],
                "check_in_date": (date.today() + timedelta(days=22)).isoformat(),
                "check_out_date": (date.today() + timedelta(days=24)).isoformat(),
                "guest_count": 1,
                "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            },
            headers=headers,
        )
        assert b.status_code == 201
        rev = await client.post(
            "/api/v1/reviews",
            json={"reservation_id": b.json()["data"]["id"], "rating": 5, "comment": "Unpaid test"},
            headers=headers,
        )
        assert rev.status_code == 400
    finally:
        PaymentGatewayFactory._providers = saved_providers
        PaymentGatewayFactory._active_provider_key = saved_active


@pytest.mark.asyncio
async def test_link_guide_to_resort_enforces_ownership_and_verification(client: AsyncClient, db_session):
    hotel_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "host@grandmetropolis.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    resort_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "host@azurebayresort.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    h_headers = {"Authorization": f"Bearer {hotel_tok}"}
    r_headers = {"Authorization": f"Bearer {resort_tok}"}

    resorts = (await client.get("/api/v1/resorts")).json()["data"]
    azure_id = next(r["id"] for r in resorts if r["name"] == "Azure Bay Oceanfront Resort & Sanctuary")

    # Resort vendor creates an unverified guide
    g_res = await client.post(
        "/api/v1/guides",
        json={
            "full_name": "Unverified Owned Guide",
            "headline": "Stage 2",
            "bio": "Bio",
            "profile_photo_url": "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d",
        },
        headers=r_headers,
    )
    assert g_res.status_code == 200
    unverified_gid = g_res.json()["data"]["id"]

    # Linking missing guide -> 404
    miss_link = await client.post(
        f"/api/v1/vendor/resorts/{azure_id}/guides/{uuid.uuid4()}",
        headers=r_headers,
    )
    assert miss_link.status_code == 404

    # Linking unverified own guide -> 400
    unver_link = await client.post(
        f"/api/v1/vendor/resorts/{azure_id}/guides/{unverified_gid}",
        headers=r_headers,
    )
    assert unver_link.status_code == 400

    # Linking another vendor's guide -> 403
    hotel_g = await client.post(
        "/api/v1/guides",
        json={
            "full_name": "Other Vendor Guide",
            "headline": "Stage 2",
            "bio": "Bio",
            "profile_photo_url": "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d",
        },
        headers=h_headers,
    )
    assert hotel_g.status_code == 200
    cross_link = await client.post(
        f"/api/v1/vendor/resorts/{azure_id}/guides/{hotel_g.json()['data']['id']}",
        headers=r_headers,
    )
    assert cross_link.status_code == 403


def test_schema_sql_and_portal_xss_parity():
    schema_sql = (REPO_ROOT / "backend" / "sql" / "schema.sql").read_text(encoding="utf-8")
    for expected in (
        "token_version INT NOT NULL DEFAULT 0",
        "CREATE TABLE IF NOT EXISTS otp_verifications",
        "expires_at TIMESTAMPTZ",
        "CONSTRAINT uq_reservations_user_idempotency UNIQUE (user_id, idempotency_key)",
        "CREATE TABLE IF NOT EXISTS regional_policy_overrides",
        "CREATE TABLE IF NOT EXISTS audit_logs",
    ):
        assert expected in schema_sql, f"Missing in schema.sql: {expected}"

    consumer_js = (REPO_ROOT / "web_portal" / "assets" / "js" / "consumer.js").read_text(encoding="utf-8")
    assert "escapeHtml(r.description" in consumer_js
    assert "safePaymentRedirectUrl" in consumer_js
    assert "Client Secret:" not in consumer_js

    admin_js = (REPO_ROOT / "web_portal" / "assets" / "js" / "admin.js").read_text(encoding="utf-8")
    assert 'value="${escapeHtml(r.name)}"' in admin_js
    assert 'value="${escapeHtml(r.bed_configuration)}"' in admin_js


@pytest.mark.asyncio
async def test_strict_csp_and_per_portal_httponly_cookie_csrf_isolation(client: AsyncClient):
    portal_resp = await client.get("/consumer")
    assert portal_resp.status_code == 200
    csp = portal_resp.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "'unsafe-inline'" not in csp
    assert "'unsafe-eval'" not in csp

    # Simultaneous portal logins stay isolated by per-portal cookie name
    c_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "john.doe@example.com", "password": "Password123!"},
        headers={"X-Portal-Context": "consumer"},
    )
    assert c_login.status_code == 200
    assert "plane_consumer_session" in c_login.cookies
    assert "plane_consumer_csrf" in c_login.cookies

    a_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@plane-travel.com", "password": "Password123!"},
        headers={"X-Portal-Context": "admin"},
    )
    assert a_login.status_code == 200
    assert "plane_admin_session" in a_login.cookies
    assert "plane_admin_csrf" in a_login.cookies

    # Consumer me succeeds with consumer cookie while admin cookie also present
    c_me = await client.get("/api/v1/auth/me", headers={"X-Portal-Context": "consumer"})
    assert c_me.status_code == 200
    assert c_me.json()["data"]["email"] == "john.doe@example.com"

    # Admin me succeeds independently with admin cookie
    a_me = await client.get("/api/v1/auth/me", headers={"X-Portal-Context": "admin"})
    assert a_me.status_code == 200
    assert a_me.json()["data"]["email"] == "admin@plane-travel.com"

    # Cookie mutation without matching X-CSRF-Token must be rejected with 403
    no_csrf = await client.put(
        "/api/v1/compliance/policy",
        json={"region_code": "EU"},
        headers={"X-Portal-Context": "admin"},
    )
    assert no_csrf.status_code == 403

    # Cookie mutation WITH matching X-CSRF-Token succeeds cleanly
    csrf_val = client.cookies.get("plane_admin_csrf")
    with_csrf = await client.put(
        "/api/v1/compliance/policy",
        json={"region_code": "EU"},
        headers={"X-Portal-Context": "admin", "X-CSRF-Token": csrf_val},
    )
    assert with_csrf.status_code == 200
    assert with_csrf.json()["data"]["region_code"] == "EU"


@pytest.mark.asyncio
async def test_admin_booking_override_audit_log_and_guide_substitution(
    client: AsyncClient,
    db_session,
):
    from app.models.guide import GuideAvailability, ResortGuideAssociation

    admin_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@plane-travel.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    user_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "john.doe@example.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    resort_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "host@azurebayresort.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]

    a_hdrs = {"Authorization": f"Bearer {admin_tok}"}
    u_hdrs = {"Authorization": f"Bearer {user_tok}"}
    r_hdrs = {"Authorization": f"Bearer {resort_tok}"}

    resorts = (await client.get("/api/v1/resorts")).json()["data"]
    resort_id = next(r["id"] for r in resorts if r["name"] == "Azure Bay Oceanfront Resort & Sanctuary")
    r_detail = (await client.get(f"/api/v1/resorts/{resort_id}")).json()["data"]
    room_id = r_detail["room_types"][0]["id"]
    orig_guide_id = r_detail["associated_guides"][0]["id"]

    # Create + verify + link a backup guide on the same service date
    backup_g = await client.post(
        "/api/v1/guides",
        json={
            "full_name": "Backup Replacement Guide",
            "headline": "Substitute",
            "bio": "Certified backup guide",
            "profile_photo_url": "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d",
        },
        headers=r_hdrs,
    )
    assert backup_g.status_code == 200
    backup_gid = backup_g.json()["data"]["id"]
    assert (
        await client.patch(f"/api/v1/admin/guides/{backup_gid}/verify?is_verified=true", headers=a_hdrs)
    ).status_code == 200
    assert (
        await client.post(f"/api/v1/vendor/resorts/{resort_id}/guides/{backup_gid}", headers=r_hdrs)
    ).status_code == 200

    svc_date = date.today() + timedelta(days=10)
    existing_avail = (
        await db_session.execute(
            select(GuideAvailability).where(
                GuideAvailability.guide_id == uuid.UUID(backup_gid),
                GuideAvailability.availability_date == svc_date,
            )
        )
    ).scalar_one_or_none()
    if existing_avail is None:
        db_session.add(
            GuideAvailability(
                guide_id=uuid.UUID(backup_gid),
                availability_date=svc_date,
                is_available=True,
                is_booked=False,
            )
        )
        await db_session.commit()

    # Book resort + original guide
    book = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": svc_date.isoformat(),
            "check_out_date": (svc_date + timedelta(days=2)).isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "guide_bundle": {"guide_id": orig_guide_id, "service_date": svc_date.isoformat(), "duration_days": 1},
        },
        headers=u_hdrs,
    )
    assert book.status_code == 201
    res_id = book.json()["data"]["id"]

    # Resort declines guide -> substitution pending grace period; room booking stays CONFIRMED
    dec = await client.post(
        f"/api/v1/bookings/{res_id}/guide/decline",
        json={"reason": "Guide unwell", "grace_period_hours": 12},
        headers=r_hdrs,
    )
    assert dec.status_code == 200
    assert dec.json()["data"]["status"] == "CONFIRMED"
    assert dec.json()["data"]["guide_item"]["guide_status"] == "SUBSTITUTION_PENDING"

    # Traveler or vendor substitutes replacement guide cleanly
    sub = await client.post(
        f"/api/v1/bookings/{res_id}/guide/substitute",
        json={"replacement_guide_id": backup_gid, "reason": "Confirmed replacement"},
        headers=u_hdrs,
    )
    assert sub.status_code == 200
    assert sub.json()["data"]["guide_item"]["guide_id"] == backup_gid
    assert sub.json()["data"]["guide_item"]["guide_status"] == "ASSIGNED"

    # Admin lists bookings + overrides status with audit trail
    listed = await client.get("/api/v1/admin/bookings", headers=a_hdrs)
    assert listed.status_code == 200
    assert any(row["id"] == res_id for row in listed.json()["data"])

    ovr = await client.post(
        f"/api/v1/admin/bookings/{res_id}/override",
        json={"status": "COMPLETED", "reason": "VIP early check-out audit verified"},
        headers=a_hdrs,
    )
    assert ovr.status_code == 200
    audit_id = ovr.json()["data"]["audit_log_id"]
    assert ovr.json()["data"]["reservation"]["status"] == "COMPLETED"

    logs = await client.get("/api/v1/admin/audit-logs?action=BOOKING_OVERRIDE", headers=a_hdrs)
    assert logs.status_code == 200
    assert any(item["id"] == audit_id for item in logs.json()["data"])
