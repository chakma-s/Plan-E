"""Comprehensive tests for SSLCommerz v4 checkout/callbacks, BDT currency lock, missing RoomAllocation 409 rejection, and hold TTL expiry."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.models.booking import (
    BookingStatus,
    BookingType,
    GuideBookingItem,
    PaymentStatus,
    Reservation,
    RoomBookingItem,
)
from app.models.guide import GuideAvailability, LocalGuide, ResortGuideAssociation
from app.models.property import Property, PropertyType
from app.models.room import RoomAllocation, RoomType
from app.models.user import User, VendorProfile
from app.services.booking_service import BookingService
from app.services.notification_service import BaseNotificationProvider, NotificationPayload, NotificationService
from app.services.payment_gateway import (
    PaymentGatewayFactory,
    PaymentGatewayInterface,
    PaymentIntentResult,
    RefundResult,
    SSLCommerzPaymentGateway,
)


@pytest.fixture(autouse=True)
def restore_globals():
    saved_providers = dict(PaymentGatewayFactory._providers)
    saved_active = PaymentGatewayFactory._active_provider_key
    saved_notif = NotificationService._provider
    yield
    PaymentGatewayFactory._providers = saved_providers
    PaymentGatewayFactory._active_provider_key = saved_active
    NotificationService._provider = saved_notif


class _RecordingNotifier(BaseNotificationProvider):
    def __init__(self) -> None:
        self.emails: List[NotificationPayload] = []
        self.sms: List[tuple[str, str]] = []

    async def send_email(self, payload: NotificationPayload) -> bool:
        self.emails.append(payload)
        return True

    async def send_sms(self, phone: str, message: str) -> bool:
        self.sms.append((phone, message))
        return True


class _LiveCapableSSLCommerzStub(PaymentGatewayInterface):
    provider_name = "sslcommerz"

    def __init__(
        self,
        *,
        live: bool = True,
        val_id_tran_id: Optional[str] = None,
        val_id_status: str = "succeeded",
        val_id_amount: Optional[Decimal] = None,
        val_id_currency: str = "BDT",
        capture_status: str = "succeeded",
        capture_amount: Optional[Decimal] = None,
    ) -> None:
        self._live = live
        self.val_id_tran_id = val_id_tran_id
        self.val_id_status = val_id_status
        self.val_id_amount = val_id_amount
        self.val_id_currency = val_id_currency
        self.capture_status = capture_status
        self.capture_amount = capture_amount
        self.val_id_calls: List[str] = []
        self.capture_calls: List[str] = []

    def _uses_live_http(self) -> bool:
        return self._live

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        tx_id = f"sslcz_test_{uuid.uuid4().hex[:10]}"
        return PaymentIntentResult(
            transaction_id=tx_id,
            status="pending",
            amount=amount,
            currency=currency,
            redirect_url=f"https://sandbox.sslcommerz.com/pay/{tx_id}",
            client_secret=f"sec_{tx_id}",
            provider=self.provider_name,
            metadata=metadata or {},
        )

    async def validate_by_val_id(self, val_id: str, amount: Optional[Decimal] = None) -> PaymentIntentResult:
        self.val_id_calls.append(val_id)
        return PaymentIntentResult(
            transaction_id=self.val_id_tran_id or "",
            status=self.val_id_status,
            amount=self.val_id_amount if self.val_id_amount is not None else (amount or Decimal("0.00")),
            currency=self.val_id_currency,
            provider=self.provider_name,
        )

    async def capture_or_confirm(self, transaction_id: str, amount: Optional[Decimal] = None) -> PaymentIntentResult:
        self.capture_calls.append(transaction_id)
        return PaymentIntentResult(
            transaction_id=transaction_id,
            status=self.capture_status,
            amount=self.capture_amount if self.capture_amount is not None else (amount or Decimal("0.00")),
            currency="BDT",
            provider=self.provider_name,
        )

    async def process_refund(
        self,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        reason: Optional[str] = None,
    ) -> RefundResult:
        return RefundResult(
            refund_id=f"sslcz_ref_{uuid.uuid4().hex[:8]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


def _sign_sslcommerz_ipn(payload: Dict[str, Any], store_passwd: str) -> Dict[str, Any]:
    keys = ["tran_id", "amount", "currency"]
    hash_map = {k: str(payload.get(k, "")) for k in keys}
    hash_map["store_passwd"] = hashlib.md5(store_passwd.encode("utf-8")).hexdigest()
    ordered = "&".join(f"{k}={hash_map[k]}" for k in sorted(hash_map.keys()))
    signed = dict(payload)
    signed["verify_key"] = ",".join(keys)
    signed["verify_sign"] = hashlib.md5(ordered.encode("utf-8")).hexdigest()
    return signed


async def _login_customer(client: AsyncClient) -> Dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "john.doe@example.com", "password": "Password123!"},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


async def _get_resort_and_guide(client: AsyncClient):
    resorts = (await client.get("/api/v1/resorts")).json()["data"]
    azure = next(r for r in resorts if r["name"] == "Azure Bay Oceanfront Resort & Sanctuary")
    detail = (await client.get(f"/api/v1/resorts/{azure['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]
    guide_id = detail["associated_guides"][0]["id"]
    return azure["id"], room_id, guide_id


# ---------------------------------------------------------------------------
# 1. SSLCommerz v4 create_intent & validate_by_val_id
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sslcommerz_create_intent_includes_v4_fields_and_metadata_overrides(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: Dict[str, Any] = {}

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None, **kwargs):
            captured["url"] = url
            captured["data"] = dict(data or {})
            return httpx.Response(
                200,
                json={"status": "SUCCESS", "GatewayPageURL": "https://sandbox.sslcommerz.com/gw/session123"},
            )

    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_ID", "test_store")
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "test_passwd")
    monkeypatch.setattr(settings, "SSLCOMMERZ_SANDBOX", True)
    monkeypatch.setattr(settings, "APP_PUBLIC_BASE_URL", "https://plane.example.com/")
    monkeypatch.setattr(httpx, "AsyncClient", _MockAsyncClient)

    gw = SSLCommerzPaymentGateway()
    res = await gw.create_intent(
        booking_id="OTA-2026-TEST",
        amount=Decimal("1250.50"),
        currency="bdt",
        customer_email="traveler@example.com",
        metadata={
            "customer_name": "Rahim Uddin",
            "customer_phone": "+8801812345678",
            "customer_city": "Chattogram",
        },
    )

    assert res.status == "pending"
    assert res.redirect_url == "https://sandbox.sslcommerz.com/gw/session123"
    assert captured["url"] == "https://sandbox.sslcommerz.com/gwprocess/v4/api.php"
    form = captured["data"]
    assert form["store_id"] == "test_store"
    assert form["total_amount"] == "1250.50"
    assert form["currency"] == "BDT"
    assert form["success_url"] == "https://plane.example.com/api/v1/bookings/callbacks/sslcommerz/success"
    assert form["fail_url"] == "https://plane.example.com/api/v1/bookings/callbacks/sslcommerz/fail"
    assert form["cancel_url"] == "https://plane.example.com/api/v1/bookings/callbacks/sslcommerz/cancel"
    assert form["ipn_url"] == "https://plane.example.com/api/v1/bookings/webhooks/sslcommerz"
    assert form["cus_name"] == "Rahim Uddin"
    assert form["cus_email"] == "traveler@example.com"
    assert form["cus_phone"] == "+8801812345678"
    assert form["cus_city"] == "Chattogram"
    assert form["cus_add1"] == "Dhaka"
    assert form["cus_country"] == "Bangladesh"


@pytest.mark.asyncio
async def test_sslcommerz_validate_by_val_id_live_and_mock(monkeypatch: pytest.MonkeyPatch):
    gw = SSLCommerzPaymentGateway()

    # Non-live mock mode
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_ID", None)
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", None)
    mock_res = await gw.validate_by_val_id("VAL-MOCK-1", Decimal("500.00"))
    assert mock_res.status == "succeeded"
    assert mock_res.amount == Decimal("500.00")

    # Live mode VALIDATED + INVALID responses
    called: Dict[str, Any] = {}

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None, **kwargs):
            called["url"] = url
            called["params"] = dict(params or {})
            if params["val_id"] == "VAL-OK":
                return httpx.Response(
                    200,
                    json={
                        "status": "VALIDATED",
                        "tran_id": "sslcz_abc123",
                        "amount": "999.00",
                        "currency_type": "BDT",
                    },
                )
            return httpx.Response(
                200,
                json={"status": "FAILED", "tran_id": "sslcz_abc123", "currency_type": "BDT"},
            )

    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_ID", "store_1")
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "pass_1")
    monkeypatch.setattr(settings, "SSLCOMMERZ_SANDBOX", True)
    monkeypatch.setattr(httpx, "AsyncClient", _MockAsyncClient)

    ok_res = await gw.validate_by_val_id("VAL-OK", Decimal("999.00"))
    assert called["url"] == "https://sandbox.sslcommerz.com/validator/api/validationserverAPI.php"
    assert called["params"]["val_id"] == "VAL-OK"
    assert ok_res.status == "succeeded"
    assert ok_res.transaction_id == "sslcz_abc123"
    assert ok_res.amount == Decimal("999.00")
    assert ok_res.currency == "BDT"

    fail_res = await gw.validate_by_val_id("VAL-BAD", Decimal("999.00"))
    assert fail_res.status == "pending"


# ---------------------------------------------------------------------------
# 2. Browser Callbacks (GET non-mutating, POST success/fail/cancel & security)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sslcommerz_get_callbacks_do_not_mutate_db_and_reject_invalid_outcome(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    headers = await _login_customer(client)
    resort_id, room_id, _ = await _get_resort_and_guide(client)

    stub = _LiveCapableSSLCommerzStub(live=False)
    PaymentGatewayFactory.register_provider("sslcommerz", stub)
    PaymentGatewayFactory.set_active_provider("sslcommerz")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sslcommerz")

    ci = (date.today() + timedelta(days=12)).isoformat()
    co = (date.today() + timedelta(days=14)).isoformat()
    book = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci,
            "check_out_date": co,
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers=headers,
    )
    assert book.status_code == 201
    created = book.json()["data"]
    tx_id = created["payment_transaction_id"]

    # GET success/fail/cancel redirect 303 without mutating PENDING/UNPAID state
    for outcome, expected_mapped in (("success", "success"), ("fail", "failed"), ("cancel", "cancelled")):
        resp = await client.get(
            f"/api/v1/bookings/callbacks/sslcommerz/{outcome}",
            params={"tran_id": tx_id},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/consumer?booking_status={expected_mapped}&code={tx_id}"

    db_session.expire_all()
    row = (await db_session.execute(select(Reservation).where(Reservation.id == uuid.UUID(created["id"])))).scalar_one()
    assert row.status == BookingStatus.PENDING
    assert row.payment_status == PaymentStatus.UNPAID

    bad = await client.get("/api/v1/bookings/callbacks/sslcommerz/bogus", follow_redirects=False)
    assert bad.status_code == 400
    bad_post = await client.post("/api/v1/bookings/callbacks/sslcommerz/bogus", data={"tran_id": tx_id})
    assert bad_post.status_code == 400


@pytest.mark.asyncio
async def test_sslcommerz_post_success_callback_confirms_clears_ttl_and_notifies_vendor_and_guide(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    headers = await _login_customer(client)
    resort_id, room_id, guide_id = await _get_resort_and_guide(client)

    notifier = _RecordingNotifier()
    NotificationService.set_provider(notifier)

    stub = _LiveCapableSSLCommerzStub(live=True)
    PaymentGatewayFactory.register_provider("sslcommerz", stub)
    PaymentGatewayFactory.set_active_provider("sslcommerz")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sslcommerz")
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "secret_store_pw")

    ci = (date.today() + timedelta(days=15)).isoformat()
    co = (date.today() + timedelta(days=17)).isoformat()
    book = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci,
            "check_out_date": co,
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "guide_bundle": {
                "guide_id": guide_id,
                "service_date": ci,
                "duration_days": 1,
            },
        },
        headers=headers,
    )
    assert book.status_code == 201
    created = book.json()["data"]
    assert created["status"] == "PENDING"
    assert created["expires_at"] is not None
    assert created["payment_redirect_url"].startswith("https://sandbox.sslcommerz.com/pay/")
    assert len(notifier.emails) == 0  # Pending reservations must NOT dispatch confirmation emails

    tx_id = created["payment_transaction_id"]
    stub.val_id_tran_id = tx_id
    stub.val_id_amount = Decimal(str(created["total_amount"]))

    # Tampered verify_sign must NOT confirm and must redirect 303 to failed
    bad_payload = _sign_sslcommerz_ipn(
        {"tran_id": tx_id, "val_id": "VAL-999", "amount": str(created["total_amount"]), "currency": "BDT"},
        "wrong_pw",
    )
    tampered_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/success",
        data=bad_payload,
        follow_redirects=False,
    )
    assert tampered_resp.status_code == 303
    assert tampered_resp.headers["location"] == f"/consumer?booking_status=failed&code={created['reservation_code']}"

    # Ownership check: val_id resolving to a DIFFERENT tran_id must be rejected cleanly
    stub.val_id_tran_id = "sslcz_other_reservation_tx"
    signed_payload = _sign_sslcommerz_ipn(
        {"tran_id": tx_id, "val_id": "VAL-OTHER", "amount": str(created["total_amount"]), "currency": "BDT"},
        "secret_store_pw",
    )
    mismatch_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/success",
        data=signed_payload,
        follow_redirects=False,
    )
    assert mismatch_resp.status_code == 303
    assert mismatch_resp.headers["location"] == f"/consumer?booking_status=failed&code={created['reservation_code']}"

    # Valid val_id + signature confirms reservation, clears expires_at, dispatches traveler + vendor + guide emails
    stub.val_id_tran_id = tx_id
    ok_payload = _sign_sslcommerz_ipn(
        {"tran_id": tx_id, "val_id": "VAL-VALID-1", "amount": str(created["total_amount"]), "currency": "BDT"},
        "secret_store_pw",
    )
    ok_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/success",
        data=ok_payload,
        follow_redirects=False,
    )
    assert ok_resp.status_code == 303
    assert ok_resp.headers["location"] == f"/consumer?booking_status=success&code={created['reservation_code']}"
    assert "VAL-VALID-1" in stub.val_id_calls

    db_session.expire_all()
    row = (await db_session.execute(select(Reservation).where(Reservation.id == uuid.UUID(created["id"])))).scalar_one()
    assert row.status == BookingStatus.CONFIRMED
    assert row.payment_status == PaymentStatus.PAID
    assert row.expires_at is None

    recipients = {mail.recipient for mail in notifier.emails}
    assert "john.doe@example.com" in recipients
    assert any("New Booking Alert" in mail.subject for mail in notifier.emails)
    assert any("Guide Expedition Booked" in mail.subject for mail in notifier.emails)

    # Idempotent replay on already CONFIRMED booking
    replay_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/success",
        data=ok_payload,
        follow_redirects=False,
    )
    assert replay_resp.status_code == 303
    assert replay_resp.headers["location"] == f"/consumer?booking_status=success&code={created['reservation_code']}"

    # Subsequent /fail callback on already CONFIRMED booking must NEVER cancel it
    fail_on_confirmed = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/fail",
        json={"tran_id": tx_id},
        follow_redirects=False,
    )
    assert fail_on_confirmed.status_code == 303
    db_session.expire_all()
    row_after = (await db_session.execute(select(Reservation).where(Reservation.id == uuid.UUID(created["id"])))).scalar_one()
    assert row_after.status == BookingStatus.CONFIRMED
    assert row_after.payment_status == PaymentStatus.PAID


@pytest.mark.asyncio
async def test_sslcommerz_post_fail_and_cancel_restore_inventory_and_guard_live_succeeded(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    headers = await _login_customer(client)
    resort_id, room_id, guide_id = await _get_resort_and_guide(client)

    stub = _LiveCapableSSLCommerzStub(live=True, capture_status="pending")
    PaymentGatewayFactory.register_provider("sslcommerz", stub)
    PaymentGatewayFactory.set_active_provider("sslcommerz")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sslcommerz")
    monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", "secret_store_pw")

    ci = date.today() + timedelta(days=25)
    co = ci + timedelta(days=2)

    alloc_before = (
        await db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == uuid.UUID(room_id),
                RoomAllocation.allocation_date == ci,
            )
        )
    ).scalar_one()
    initial_booked = alloc_before.booked_count

    book = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "guide_bundle": {
                "guide_id": guide_id,
                "service_date": ci.isoformat(),
                "duration_days": 1,
            },
        },
        headers=headers,
    )
    assert book.status_code == 201
    created = book.json()["data"]
    tx_id = created["payment_transaction_id"]

    # Unsigned /cancel callback must fail closed and NOT mutate state
    unsigned_cancel = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/cancel",
        data={"tran_id": tx_id},
        follow_redirects=False,
    )
    assert unsigned_cancel.status_code == 303
    assert unsigned_cancel.headers["location"] == f"/consumer?booking_status=failed&code={created['reservation_code']}"

    # If live S2S reports succeeded, signed /cancel must NOT cancel the reservation
    stub.capture_status = "succeeded"
    signed_cancel = _sign_sslcommerz_ipn(
        {"tran_id": tx_id, "amount": str(created["total_amount"]), "currency": "BDT"},
        "secret_store_pw",
    )
    blocked_cancel = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/cancel",
        data=signed_cancel,
        follow_redirects=False,
    )
    assert blocked_cancel.status_code == 303
    assert blocked_cancel.headers["location"] == f"/consumer?booking_status=success&code={created['reservation_code']}"
    db_session.expire_all()
    still_pending = (await db_session.execute(select(Reservation).where(Reservation.id == uuid.UUID(created["id"])))).scalar_one()
    assert still_pending.status == BookingStatus.PENDING

    # When live S2S reports non-succeeded, signed /cancel cancels and restores RoomAllocation + GuideAvailability
    stub.capture_status = "pending"
    cancel_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/cancel",
        data=signed_cancel,
        follow_redirects=False,
    )
    assert cancel_resp.status_code == 303
    assert cancel_resp.headers["location"] == f"/consumer?booking_status=cancelled&code={created['reservation_code']}"

    db_session.expire_all()
    res_row = (await db_session.execute(select(Reservation).where(Reservation.id == uuid.UUID(created["id"])))).scalar_one()
    assert res_row.status == BookingStatus.CANCELLED
    assert res_row.payment_status == PaymentStatus.FAILED
    assert res_row.expires_at is None

    alloc_after = (
        await db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == uuid.UUID(room_id),
                RoomAllocation.allocation_date == ci,
            )
        )
    ).scalar_one()
    assert alloc_after.booked_count == initial_booked

    guide_av = (
        await db_session.execute(
            select(GuideAvailability).where(
                GuideAvailability.guide_id == uuid.UUID(guide_id),
                GuideAvailability.availability_date == ci,
            )
        )
    ).scalar_one()
    assert guide_av.is_booked is False

    # Unknown tran_id redirects safely to unknown
    unknown_resp = await client.post(
        "/api/v1/bookings/callbacks/sslcommerz/fail",
        data={"tran_id": "nonexistent_tx"},
        follow_redirects=False,
    )
    assert unknown_resp.status_code == 303
    assert unknown_resp.headers["location"] == "/consumer?booking_status=failed&code=unknown"


# ---------------------------------------------------------------------------
# 3. Strict BDT Currency Lock (with region-aware compliance disclosures)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_checkout_currency_strictly_locked_to_bdt_across_foreign_regions(client: AsyncClient):
    headers = await _login_customer(client)
    resort_id, room_id, _ = await _get_resort_and_guide(client)
    ci = (date.today() + timedelta(days=35)).isoformat()
    co = (date.today() + timedelta(days=37)).isoformat()

    # Billing for a Bangladesh property is derived strictly server-side in BD/BDT (client headers ignored)
    for region in ("US", "EU", "GB", "IN", "AE"):
        # Compliance policy still exposes region-specific currency/disclosures
        pol_resp = await client.get("/api/v1/compliance/policy", headers={"X-Region-Code": region})
        assert pol_resp.status_code == 200
        assert pol_resp.json()["data"]["region_code"] == region

        # Quote and checkout always bill strictly from server-side property jurisdiction in BDT
        quote_resp = await client.post(
            "/api/v1/bookings/quote",
            json={
                "property_id": resort_id,
                "check_in_date": ci,
                "check_out_date": co,
                "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            },
            headers={"X-Region-Code": region},
        )
        assert quote_resp.status_code == 200
        assert quote_resp.json()["data"]["currency"] == "BDT"
        assert quote_resp.json()["data"]["platform_fee_percentage"] == 4.5

    book_resp = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci,
            "check_out_date": co,
            "guest_count": 1,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers={**headers, "X-Region-Code": "US"},
    )
    assert book_resp.status_code == 201
    assert book_resp.json()["data"]["currency"] == "BDT"

    # BD preset keeps BD inclusive tax rules in BDT
    bd_quote = await client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": resort_id,
            "check_in_date": ci,
            "check_out_date": co,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert bd_quote.status_code == 200
    assert bd_quote.json()["data"]["currency"] == "BDT"
    assert bd_quote.json()["data"]["platform_fee_percentage"] == 4.5


# ---------------------------------------------------------------------------
# 4. Missing RoomAllocation Rejection (Search, Quote, Checkout)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_room_allocation_marks_unavailable_and_rejects_checkout_409(
    client: AsyncClient, db_session
):
    headers = await _login_customer(client)
    vendor = (await db_session.execute(select(VendorProfile).limit(1))).scalar_one()

    prop = Property(
        vendor_id=vendor.id,
        property_type=PropertyType.HOTEL,
        name="Unallocated Test Hotel",
        slug=f"unallocated-hotel-{uuid.uuid4().hex[:8]}",
        description="Hotel without allocations on far dates",
        address="100 Gulshan Ave",
        city="Dhaka",
        country="Bangladesh",
        latitude=Decimal("23.7900"),
        longitude=Decimal("90.4100"),
        cover_image_url="https://images.unsplash.com/photo-1566073771259-6a8506099945",
        is_published=True,
    )
    db_session.add(prop)
    await db_session.flush()

    rt = RoomType(
        property_id=prop.id,
        name="Unallocated Suite",
        description="Suite",
        max_occupancy=2,
        base_price_per_night=Decimal("5000.00"),
        is_active=True,
    )
    db_session.add(rt)
    await db_session.commit()

    ci = date.today() + timedelta(days=40)
    co = ci + timedelta(days=2)

    # Search returns property with is_available=False (no 10-room fallback)
    search_resp = await client.get(
        "/api/v1/hotels",
        params={"city": "Dhaka", "check_in": ci.isoformat(), "check_out": co.isoformat()},
    )
    assert search_resp.status_code == 200
    matched = [h for h in search_resp.json()["data"] if h["id"] == str(prop.id)]
    assert len(matched) == 1
    assert matched[0]["is_available"] is False

    # Quote marks is_available=False
    quote_resp = await client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(prop.id),
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "room_items": [{"room_type_id": str(rt.id), "rooms_count": 1}],
        },
    )
    assert quote_resp.status_code == 200
    q_data = quote_resp.json()["data"]
    assert q_data["is_available"] is False
    assert "No vendor room allocation exists" in (q_data["unavailability_reason"] or "")

    # Checkout strictly rejects with 409 Conflict
    book_resp = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": str(prop.id),
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": str(rt.id), "rooms_count": 1}],
        },
        headers=headers,
    )
    assert book_resp.status_code == 409
    assert "No vendor room allocation exists" in book_resp.json()["detail"]


# ---------------------------------------------------------------------------
# 5. Hold TTL Expiry, Transient Response Fields & Expired Hold Confirmation Guard
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hold_ttl_expiry_worker_and_transient_create_fields(
    client: AsyncClient, db_session, monkeypatch: pytest.MonkeyPatch
):
    headers = await _login_customer(client)
    resort_id, room_id, guide_id = await _get_resort_and_guide(client)

    stub = _LiveCapableSSLCommerzStub(live=False)
    PaymentGatewayFactory.register_provider("sslcommerz", stub)
    PaymentGatewayFactory.set_active_provider("sslcommerz")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sslcommerz")

    ci = date.today() + timedelta(days=45)
    co = ci + timedelta(days=2)

    alloc_before = (
        await db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == uuid.UUID(room_id),
                RoomAllocation.allocation_date == ci,
            )
        )
    ).scalar_one()
    initial_booked = alloc_before.booked_count

    idem_key = f"ttl-test-{uuid.uuid4().hex[:8]}"
    create_resp = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "guide_bundle": {
                "guide_id": guide_id,
                "service_date": ci.isoformat(),
                "duration_days": 1,
            },
            "idempotency_key": idem_key,
        },
        headers=headers,
    )
    assert create_resp.status_code == 201
    created = create_resp.json()["data"]
    assert created["expires_at"] is not None
    assert created["payment_redirect_url"] is not None
    assert created["payment_client_secret"] is not None

    # GET /bookings/{id}, GET /my-reservations, and idempotent replay MUST NOT return transient checkout secrets/URLs
    get_resp = await client.get(f"/api/v1/bookings/{created['id']}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["payment_redirect_url"] is None
    assert get_resp.json()["data"]["payment_client_secret"] is None

    replay_resp = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "guest_count": 2,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            "idempotency_key": idem_key,
        },
        headers=headers,
    )
    assert replay_resp.status_code == 201
    assert replay_resp.json()["data"]["id"] == created["id"]
    assert replay_resp.json()["data"]["payment_redirect_url"] is None
    assert replay_resp.json()["data"]["payment_client_secret"] is None

    # Backdate expires_at to simulate expired hold
    res_id = uuid.UUID(created["id"])
    row = (await db_session.execute(select(Reservation).where(Reservation.id == res_id))).scalar_one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()

    # confirm_payment MUST reject expired hold with 409 Conflict
    expired_conf = await client.post(
        f"/api/v1/bookings/{created['id']}/confirm-payment",
        json={},
        headers=headers,
    )
    assert expired_conf.status_code == 409
    assert "expired" in expired_conf.json()["detail"].lower()

    # Create a second unexpired PENDING reservation to verify sweeper does NOT touch active holds
    ci2 = date.today() + timedelta(days=50)
    co2 = ci2 + timedelta(days=1)
    active_resp = await client.post(
        "/api/v1/bookings",
        json={
            "property_id": resort_id,
            "check_in_date": ci2.isoformat(),
            "check_out_date": co2.isoformat(),
            "guest_count": 1,
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers=headers,
    )
    assert active_resp.status_code == 201
    active_id = uuid.UUID(active_resp.json()["data"]["id"])

    # Run expiry sweeper -> expires stale reservation, restores room & guide inventory, leaves active hold PENDING
    expired_count = await BookingService.expire_stale_pending_reservations(db_session)
    assert expired_count == 1

    db_session.expire_all()
    expired_row = (await db_session.execute(select(Reservation).where(Reservation.id == res_id))).scalar_one()
    assert expired_row.status == BookingStatus.CANCELLED
    assert expired_row.payment_status == PaymentStatus.FAILED
    assert expired_row.expires_at is None

    active_row = (await db_session.execute(select(Reservation).where(Reservation.id == active_id))).scalar_one()
    assert active_row.status == BookingStatus.PENDING
    assert active_row.payment_status == PaymentStatus.UNPAID
    assert active_row.expires_at is not None

    alloc_after = (
        await db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == uuid.UUID(room_id),
                RoomAllocation.allocation_date == ci,
            )
        )
    ).scalar_one()
    assert alloc_after.booked_count == initial_booked

    guide_av = (
        await db_session.execute(
            select(GuideAvailability).where(
                GuideAvailability.guide_id == uuid.UUID(guide_id),
                GuideAvailability.availability_date == ci,
            )
        )
    ).scalar_one()
    assert guide_av.is_booked is False
