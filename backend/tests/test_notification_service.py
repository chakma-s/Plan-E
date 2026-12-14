"""Unit tests for app/services/notification_service.py."""

from datetime import datetime
from typing import List, Tuple

import pytest

from app.services.notification_service import (
    BaseNotificationProvider,
    ConsoleNotificationProvider,
    NotificationPayload,
    NotificationService,
)


@pytest.fixture(autouse=True)
def restore_notification_provider():
    saved = NotificationService._provider
    yield
    NotificationService._provider = saved


class _RecordingProvider(BaseNotificationProvider):
    def __init__(self) -> None:
        self.emails: List[NotificationPayload] = []
        self.sms_messages: List[Tuple[str, str]] = []

    async def send_email(self, payload: NotificationPayload) -> bool:
        self.emails.append(payload)
        return True

    async def send_sms(self, phone: str, message: str) -> bool:
        self.sms_messages.append((phone, message))
        return True


def test_notification_payload_defaults():
    p_default = NotificationPayload(
        recipient="a@example.com",
        subject="Hello",
        body_text="Plain body <script>alert(1)</script>",
    )
    assert p_default.body_html.startswith("<pre ")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in p_default.body_html
    assert "<script>" not in p_default.body_html
    assert p_default.metadata == {}
    datetime.fromisoformat(p_default.timestamp)

    p_custom = NotificationPayload(
        recipient="b@example.com",
        subject="Hi",
        body_text="Plain",
        body_html="<p>HTML</p>",
        metadata={"k": "v"},
    )
    assert p_custom.body_html == "<p>HTML</p>"
    assert p_custom.metadata == {"k": "v"}


@pytest.mark.asyncio
async def test_dispatch_booking_confirmation_with_and_without_guide():
    rec = _RecordingProvider()
    NotificationService.set_provider(rec)

    ok_with_guide = await NotificationService.dispatch_booking_confirmation(
        reservation_code="OTA-101",
        traveler_email="t1@example.com",
        traveler_name="Alice",
        property_name="Azure Bay Resort",
        check_in_date="2026-12-01",
        check_out_date="2026-12-03",
        total_nights=2,
        total_amount=500.0,
        currency="USD",
        guide_name="Captain Kai Tanaka",
    )
    assert ok_with_guide is True

    ok_no_guide = await NotificationService.dispatch_booking_confirmation(
        reservation_code="OTA-102",
        traveler_email="t2@example.com",
        traveler_name="Bob",
        property_name="Grand Metropolis Hotel",
        check_in_date="2026-12-05",
        check_out_date="2026-12-06",
        total_nights=1,
        total_amount=220.0,
    )
    assert ok_no_guide is True

    assert len(rec.emails) == 2
    e1, e2 = rec.emails
    assert e1.recipient == "t1@example.com"
    assert "OTA-101" in e1.subject
    assert "Captain Kai Tanaka" in e1.body_text
    assert "500.00 USD" in e1.body_text
    assert e1.metadata == {"reservation_code": "OTA-101", "type": "booking_confirmation"}

    assert "Bundled Certified Local Guide" not in e2.body_text
    assert "220.00 BDT" in e2.body_text


@pytest.mark.asyncio
async def test_dispatch_cancellation_vendor_and_guide_alerts():
    rec = _RecordingProvider()
    NotificationService.set_provider(rec)

    assert await NotificationService.dispatch_cancellation_confirmation(
        reservation_code="OTA-201",
        traveler_email="t@example.com",
        traveler_name="Alice",
        property_name="Padma Resort",
        refund_amount=300.0,
        currency="BDT",
    )
    assert await NotificationService.dispatch_vendor_alert(
        vendor_email="vendor@example.com",
        property_name="Padma Resort",
        reservation_code="OTA-201",
        guest_count=3,
        check_in_date="2026-12-10",
        check_out_date="2026-12-12",
    )
    assert await NotificationService.dispatch_guide_alert(
        guide_email="guide@example.com",
        guide_name="Tariqul Islam",
        reservation_code="OTA-201",
        service_date="2026-12-10",
        duration_days=2,
        property_name="Padma Resort",
    )

    assert len(rec.emails) == 3
    cancel_mail, vendor_mail, guide_mail = rec.emails
    assert cancel_mail.metadata == {
        "reservation_code": "OTA-201",
        "type": "booking_cancellation",
    }
    assert "300.00 BDT" in cancel_mail.body_text

    assert vendor_mail.recipient == "vendor@example.com"
    assert "Guests: 3" in vendor_mail.body_text
    assert vendor_mail.metadata == {}

    assert guide_mail.recipient == "guide@example.com"
    assert "2 Day(s)" in guide_mail.body_text
    assert guide_mail.metadata == {}


@pytest.mark.asyncio
async def test_dispatch_otp_email_and_sms_channels():
    rec = _RecordingProvider()
    NotificationService.set_provider(rec)

    assert await NotificationService.dispatch_otp(
        target="user@example.com",
        channel="email",
        otp_code="482910",
        purpose="login",
    )
    assert await NotificationService.dispatch_otp(
        target="+8801700000000",
        channel="sms",
        otp_code="773311",
    )

    assert len(rec.emails) == 1
    assert rec.emails[0].recipient == "user@example.com"
    assert "482910" in rec.emails[0].body_text
    assert rec.emails[0].metadata == {"otp": "482910", "purpose": "login"}

    assert len(rec.sms_messages) == 1
    phone, sms_body = rec.sms_messages[0]
    assert phone == "+8801700000000"
    assert "773311" in sms_body


@pytest.mark.asyncio
async def test_console_notification_provider_writes_stdout(capsys):
    provider = ConsoleNotificationProvider()
    payload = NotificationPayload(
        recipient="console@example.com",
        subject="Console Test",
        body_text="Hello console",
    )
    assert await provider.send_email(payload) is True
    assert await provider.send_sms("+15550001111", "SMS Hello") is True

    captured = capsys.readouterr()
    assert "console@example.com" in captured.out
    assert "Console Test" in captured.out
    assert "+15550001111" in captured.out
    assert "SMS Hello" in captured.out
