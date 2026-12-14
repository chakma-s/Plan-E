"""Security hardening regression tests for auth, payments, webhooks, RBAC, schemas, and GDPR."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
import time
import uuid

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.rate_limit import RateLimitMiddleware
from app.core.security import create_access_token
from app.models.booking import BookingStatus, PaymentStatus, Reservation
from app.models.guide import LocalGuide
from app.models.review import Review
from app.models.user import OTPVerification, User, VendorProfile
from app.services.payment_gateway import (
    PaymentGatewayFactory,
    PaymentGatewayInterface,
    PaymentIntentResult,
    RefundResult,
    SSLCommerzPaymentGateway,
    StripePaymentGateway,
)


class _PendingStripeStub(PaymentGatewayInterface):
    provider_name = "stripe"

    async def create_intent(self, booking_id, amount, currency, customer_email, metadata=None):
        return PaymentIntentResult(
            transaction_id=f"pi_sec_{uuid.uuid4().hex[:10]}",
            status="requires_action",
            amount=amount,
            currency=currency,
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
            refund_id="re_sec_1",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


def _stripe_sig_header(raw: bytes, secret: str, ts: int | None = None) -> str:
    t = str(ts if ts is not None else int(time.time()))
    signed = f"{t}.{raw.decode('utf-8')}".encode("utf-8")
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={t},v1={v1}"


@pytest.mark.asyncio
async def test_logout_and_password_recovery_revoke_prior_jwts(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    email = f"revoker.{uuid.uuid4().hex[:6]}@example.com"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Revoke Test", "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login_res.status_code == 200
    tok1 = login_res.json()["data"]["access_token"]
    h1 = {"Authorization": f"Bearer {tok1}"}

    assert (await client.get("/api/v1/auth/me", headers=h1)).status_code == 200

    # Logout revokes tok1
    out = await client.post("/api/v1/auth/logout", headers=h1)
    assert out.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=h1)).status_code == 401

    # Re-login gives tok2; password recovery revokes tok2
    tok2 = (
        await client.post("/api/v1/auth/login", json={"email": email, "password": "StrongPassword1!"})
    ).json()["data"]["access_token"]
    h2 = {"Authorization": f"Bearer {tok2}"}

    send_otp = await client.post("/api/v1/auth/otp/send", json={"target": email, "purpose": "recovery"})
    assert send_otp.status_code == 200
    otp_code = send_otp.json()["data"]["dev_code_hint"]
    assert otp_code

    # Verify stored OTP in DB is hashed, not plaintext
    otp_row = (
        await db_session.execute(
            select(OTPVerification).where(OTPVerification.target == email).order_by(OTPVerification.created_at.desc())
        )
    ).scalars().first()
    assert otp_row is not None
    assert otp_row.otp_code != otp_code
    assert len(otp_row.otp_code) == 64

    # Weak recovery password rejected (422)
    weak_rec = await client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": otp_code, "purpose": "recovery", "new_password": "short"},
    )
    assert weak_rec.status_code == 422

    # Valid recovery password succeeds and revokes tok2
    ok_rec = await client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": otp_code, "purpose": "recovery", "new_password": "NewStrongPass2!"},
    )
    assert ok_rec.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=h2)).status_code == 401


@pytest.mark.asyncio
async def test_otp_recovery_does_not_enumerate_unknown_accounts(client: AsyncClient):
    res = await client.post(
        "/api/v1/auth/otp/send",
        json={"target": "nonexistent.user.enum@example.com", "purpose": "recovery"},
    )
    assert res.status_code == 200
    assert res.json()["data"]["dev_code_hint"] is None


@pytest.mark.asyncio
async def test_production_blocks_mock_gateway_and_unsigned_webhooks(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(ValueError, match="Mock payment gateway cannot be used in production"):
        PaymentGatewayFactory.get_active_gateway("mock")

    # Mock webhook blocked in production
    mock_wh = await client.post("/api/v1/bookings/webhooks/mock", json={"status": "succeeded"})
    assert mock_wh.status_code == 403

    # Unknown provider rejected
    bad_wh = await client.post("/api/v1/bookings/webhooks/unknown_psp", json={"status": "succeeded"})
    assert bad_wh.status_code == 400

    # Stripe webhook without signature/secret rejected in production
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", None)
    no_sig = await client.post("/api/v1/bookings/webhooks/stripe", json={"status": "succeeded"})
    assert no_sig.status_code == 401

    # Expired Stripe timestamp rejected (replay protection)
    secret = "whsec_test_secret_123456"
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", secret)
    raw = json.dumps({"status": "succeeded"}).encode("utf-8")
    expired_hdr = _stripe_sig_header(raw, secret, ts=int(time.time()) - 900)
    assert StripePaymentGateway.verify_webhook_signature(raw, expired_hdr) is False
    fresh_hdr = _stripe_sig_header(raw, secret)
    assert StripePaymentGateway.verify_webhook_signature(raw, fresh_hdr) is True

    # SSLCommerz IPN without valid verify_sign rejected in production
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "store_secret_pw")
    bad_ssl = await client.post(
        "/api/v1/bookings/webhooks/sslcommerz",
        json={"tran_id": "sslcz_missing", "status": "VALID"},
    )
    assert bad_ssl.status_code == 401


@pytest.mark.asyncio
async def test_webhook_amount_and_tx_mismatch_and_confirm_payment_tx_mismatch(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "john.doe@example.com", "password": "Password123!"},
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    hotel = (await client.get("/api/v1/hotels")).json()["data"][0]
    detail = (await client.get(f"/api/v1/hotels/{hotel['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]

    ci = (date.today() + timedelta(days=30)).isoformat()
    co = (date.today() + timedelta(days=32)).isoformat()

    saved_providers = dict(PaymentGatewayFactory._providers)
    saved_active = PaymentGatewayFactory._active_provider_key
    try:
        PaymentGatewayFactory.register_provider("stripe", _PendingStripeStub())
        PaymentGatewayFactory.set_active_provider("stripe")
        monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "stripe")
        monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", "whsec_unit_test_key")

        book_res = await client.post(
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
        assert book_res.status_code == 201
        created = book_res.json()["data"]
        tx_id = created["payment_transaction_id"]

        # Mismatched transaction_id on confirm-payment must fail (400)
        bad_conf = await client.post(
            f"/api/v1/bookings/{created['id']}/confirm-payment",
            json={"transaction_id": "pi_forged_tx"},
            headers=headers,
        )
        assert bad_conf.status_code == 400

        # Webhook underpaying amount must fail (400)
        underpaid_body = json.dumps(
            {
                "type": "payment_intent.succeeded",
                "transaction_id": tx_id,
                "reservation_id": created["id"],
                "status": "succeeded",
                "data": {
                    "object": {
                        "id": tx_id,
                        "status": "succeeded",
                        "amount_received": 100,
                        "currency": created["currency"].lower(),
                    }
                },
            }
        ).encode("utf-8")
        wh_under = await client.post(
            "/api/v1/bookings/webhooks/stripe",
            content=underpaid_body,
            headers={"stripe-signature": _stripe_sig_header(underpaid_body, "whsec_unit_test_key")},
        )
        assert wh_under.status_code == 400

        # Webhook with mismatched transaction_id for reservation_id must fail (400)
        mismatch_body = json.dumps(
            {
                "transaction_id": "pi_wrong_tx",
                "reservation_id": created["id"],
                "status": "succeeded",
            }
        ).encode("utf-8")
        wh_mismatch = await client.post(
            "/api/v1/bookings/webhooks/stripe",
            content=mismatch_body,
            headers={"stripe-signature": _stripe_sig_header(mismatch_body, "whsec_unit_test_key")},
        )
        assert wh_mismatch.status_code == 400
    finally:
        PaymentGatewayFactory._providers = saved_providers
        PaymentGatewayFactory._active_provider_key = saved_active


@pytest.mark.asyncio
async def test_patch_guide_blocks_cross_vendor_resort_association(client: AsyncClient):
    hotel_vendor_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "host@grandmetropolis.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    hv_headers = {"Authorization": f"Bearer {hotel_vendor_tok}"}

    resorts = (await client.get("/api/v1/resorts")).json()["data"]
    azure_resort = next(r for r in resorts if r["name"] == "Azure Bay Oceanfront Resort & Sanctuary")

    # Hotel vendor creates a guide (without resort_id)
    create_g = await client.post(
        "/api/v1/guides",
        json={
            "full_name": "Cross Vendor Test Guide",
            "headline": "Test Headline",
            "bio": "Test Bio",
            "profile_photo_url": "https://images.unsplash.com/photo-1500648767791-00dcc994a43e",
        },
        headers=hv_headers,
    )
    assert create_g.status_code == 200
    guide_id = create_g.json()["data"]["id"]

    # Hotel vendor tries PATCH to attach guide to Azure Bay Resort (owned by Elena) -> 403
    patch_g = await client.patch(
        f"/api/v1/guides/{guide_id}",
        json={"resort_id": azure_resort["id"]},
        headers=hv_headers,
    )
    assert patch_g.status_code == 403


@pytest.mark.asyncio
async def test_booking_validation_blocks_dos_dates_overoccupancy_and_xss_urls(client: AsyncClient):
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

    # Past check-in rejected
    past_res = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": hotel["id"],
            "check_in_date": (date.today() - timedelta(days=2)).isoformat(),
            "check_out_date": date.today().isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers=headers,
    )
    assert past_res.status_code == 400

    # > 90 nights DoS range rejected
    long_res = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": hotel["id"],
            "check_in_date": (date.today() + timedelta(days=1)).isoformat(),
            "check_out_date": (date.today() + timedelta(days=200)).isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers=headers,
    )
    assert long_res.status_code in (400, 422)

    # Guest count exceeding room occupancy rejected
    over_occ = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": hotel["id"],
            "check_in_date": (date.today() + timedelta(days=10)).isoformat(),
            "check_out_date": (date.today() + timedelta(days=12)).isoformat(),
            "guest_count": 99,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers=headers,
    )
    assert over_occ.status_code in (400, 422)

    # Admin creating room with negative price or javascript: URL rejected (422)
    admin_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@plane-travel.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    a_headers = {"Authorization": f"Bearer {admin_tok}"}

    neg_room = await client.post(
        f"/api/v1/admin/properties/{hotel['id']}/rooms",
        json={"name": "Bad Room", "base_price_per_night": -100},
        headers=a_headers,
    )
    assert neg_room.status_code == 422

    xss_prop = await client.post(
        "/api/v1/admin/properties",
        json={
            "property_type": "HOTEL",
            "name": "XSS Hotel",
            "description": "Test",
            "address": "1 Road",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.78,
            "longitude": 90.41,
            "cover_image_url": "javascript:alert(1)",
        },
        headers=a_headers,
    )
    assert xss_prop.status_code == 422


@pytest.mark.asyncio
async def test_gdpr_anonymize_scrubs_vendor_reservation_review_and_otp(
    client: AsyncClient, db_session
):
    email = f"gdpr.full.{uuid.uuid4().hex[:6]}@example.com"
    await client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Full PII User", "password": "StrongPassword1!", "phone_number": "+8801700112233"},
    )
    tok = (
        await client.post("/api/v1/auth/login", json={"email": email, "password": "StrongPassword1!"})
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    # Create OTP record & vendor profile & booking & review
    await client.post("/api/v1/auth/otp/send", json={"target": email, "purpose": "login"})
    await client.post(
        "/api/v1/auth/vendor-profile",
        json={
            "business_name": "Secret Vendor LLC",
            "tax_id": "TIN-998877",
            "contact_email": email,
            "contact_phone": "+8801700112233",
        },
        headers=headers,
    )

    hotel = (await client.get("/api/v1/hotels")).json()["data"][0]
    detail = (await client.get(f"/api/v1/hotels/{hotel['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]
    b_res = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": hotel["id"],
            "check_in_date": (date.today() + timedelta(days=40)).isoformat(),
            "check_out_date": (date.today() + timedelta(days=42)).isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "special_requests": "My passport number is AB123456",
        },
        headers=headers,
    )
    assert b_res.status_code == 201
    res_id = uuid.UUID(b_res.json()["data"]["id"])

    rev_res = await client.post(
        "/api/v1/reviews",
        json={"reservation_id": str(res_id), "rating": 5, "comment": "Call me at 555-0199"},
        headers=headers,
    )
    assert rev_res.status_code == 200

    bad_anon = await client.post(
        "/api/v1/compliance/anonymize-my-account",
        json={"password": "WrongPassword!"},
        headers=headers,
    )
    assert bad_anon.status_code == 403

    anon = await client.post(
        "/api/v1/compliance/anonymize-my-account",
        json={"password": "StrongPassword1!"},
        headers=headers,
    )
    assert anon.status_code == 200
    user_id = uuid.UUID(anon.json()["data"]["user_id"])

    # Token revoked / deactivated immediately
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code in (401, 403)

    db_session.expire_all()
    user_row = (await db_session.execute(select(User).where(User.id == user_id))).scalar_one()
    assert user_row.password_hash == "ANONYMIZED"
    vp_row = (await db_session.execute(select(VendorProfile).where(VendorProfile.user_id == user_id))).scalar_one()
    assert vp_row.business_name == "Anonymized Vendor"
    assert vp_row.tax_id is None
    assert vp_row.contact_phone == "REDACTED"
    res_row = (await db_session.execute(select(Reservation).where(Reservation.id == res_id))).scalar_one()
    assert res_row.special_requests is None
    rev_row = (await db_session.execute(select(Review).where(Review.reservation_id == res_id))).scalar_one()
    assert rev_row.comment is None
    otp_left = (await db_session.execute(select(OTPVerification).where(OTPVerification.target == email))).scalars().all()
    assert otp_left == []


@pytest.mark.asyncio
async def test_auth_rate_limiter_enforces_strict_auth_bucket():
    mini = FastAPI()
    mini.add_middleware(
        RateLimitMiddleware,
        requests_per_minute=100,
        auth_requests_per_minute=2,
        trust_proxy_headers=False,
    )

    @mini.post("/api/v1/auth/login")
    async def login_ep():
        return {"ok": True}

    transport = ASGITransport(app=mini)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        assert (await ac.post("/api/v1/auth/login")).status_code == 200
        assert (await ac.post("/api/v1/auth/login")).status_code == 200
        # Spoofing CF-Connecting-IP when trust_proxy_headers=False must NOT bypass limit
        blocked = await ac.post("/api/v1/auth/login", headers={"CF-Connecting-IP": "198.51.100.77"})
        assert blocked.status_code == 429
