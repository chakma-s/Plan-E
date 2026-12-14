"""Unit and integration tests for SMTP/SMS notification providers, configuration, lifespan alerts, and vendor alerts."""

from __future__ import annotations

from datetime import date, timedelta
import asyncio
import inspect
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import AsyncClient

from app.core.config import Settings
from app.main import app, lifespan
from app.services.notification_service import (
    BaseNotificationProvider,
    CompositeNotificationProvider,
    ConsoleNotificationProvider,
    NotificationPayload,
    NotificationService,
    SMTPNotificationProvider,
    WebhookSMSProvider,
)


@pytest.fixture(autouse=True)
def restore_notification_provider():
    saved = NotificationService._provider
    yield
    NotificationService._provider = saved


class _RecordingProvider(BaseNotificationProvider):
    def __init__(self) -> None:
        self.emails: list[NotificationPayload] = []
        self.sms_messages: list[tuple[str, str]] = []

    async def send_email(self, payload: NotificationPayload) -> bool:
        self.emails.append(payload)
        return True

    async def send_sms(self, phone: str, message: str) -> bool:
        self.sms_messages.append((phone, message))
        return True


@pytest.mark.asyncio
async def test_smtp_notification_provider_sends_tls_email_and_handles_errors():
    mock_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_server
    mock_smtp_cm.__exit__.return_value = False

    provider = SMTPNotificationProvider(
        host="smtp.example.com",
        port=587,
        username="mailer@plan-e.travel",
        password="secret-password",
        from_email="noreply@plan-e.travel",
        use_tls=True,
    )
    payload = NotificationPayload(
        recipient="guest@example.com",
        subject="Booking Confirmed",
        body_text="Plain body",
        body_html="<p>HTML body</p>",
    )

    with patch("app.services.notification_service.smtplib.SMTP", return_value=mock_smtp_cm) as smtp_cls:
        ok = await provider.send_email(payload)

    assert ok is True
    smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=15)
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("mailer@plan-e.travel", "secret-password")
    mock_server.send_message.assert_called_once()

    sent_msg = mock_server.send_message.call_args[0][0]
    assert sent_msg["Subject"] == "Booking Confirmed"
    assert sent_msg["From"] == "noreply@plan-e.travel"
    assert sent_msg["To"] == "guest@example.com"
    assert sent_msg.is_multipart()

    with patch("app.services.notification_service.smtplib.SMTP", side_effect=OSError("Connection refused")):
        failed = await provider.send_email(payload)
    assert failed is False


@pytest.mark.asyncio
async def test_smtp_notification_provider_without_tls_or_auth_and_sms_unsupported():
    mock_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_server
    mock_smtp_cm.__exit__.return_value = False

    provider = SMTPNotificationProvider(
        host="localhost",
        port=2525,
        username=None,
        password=None,
        use_tls=False,
    )
    payload = NotificationPayload(
        recipient="guest@example.com",
        subject="No TLS",
        body_text="Plain only",
    )

    with patch("app.services.notification_service.smtplib.SMTP", return_value=mock_smtp_cm):
        ok = await provider.send_email(payload)

    assert ok is True
    mock_server.starttls.assert_not_called()
    mock_server.login.assert_not_called()
    mock_server.send_message.assert_called_once()
    assert await provider.send_sms("+8801700000000", "Hello") is False


@pytest.mark.asyncio
async def test_webhook_sms_provider_posts_payload_and_handles_failures():
    provider = WebhookSMSProvider(
        webhook_url="https://sms.example.com/v1/send",
        api_key="sms-secret-token",
    )
    payload = NotificationPayload(
        recipient="user@example.com",
        subject="Unused",
        body_text="Unused",
    )
    assert await provider.send_email(payload) is False

    mock_client = AsyncMock()
    mock_client.post.return_value = httpx.Response(202, json={"status": "queued"})
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_client
    mock_cm.__aexit__.return_value = False

    with patch("app.services.notification_service.httpx.AsyncClient", return_value=mock_cm) as client_cls:
        ok = await provider.send_sms("+8801711111111", "Your code is 123456")

    assert ok is True
    client_cls.assert_called_once_with(timeout=10.0)
    mock_client.post.assert_awaited_once_with(
        "https://sms.example.com/v1/send",
        json={"to": "+8801711111111", "message": "Your code is 123456"},
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer sms-secret-token",
        },
    )

    mock_client.post.return_value = httpx.Response(500, text="Server error")
    with patch("app.services.notification_service.httpx.AsyncClient", return_value=mock_cm):
        assert await provider.send_sms("+8801711111111", "Retry") is False

    mock_client.post.side_effect = httpx.ConnectError("Network down")
    with patch("app.services.notification_service.httpx.AsyncClient", return_value=mock_cm):
        assert await provider.send_sms("+8801711111111", "Retry 2") is False


@pytest.mark.asyncio
async def test_composite_notification_provider_routes_channels():
    email_rec = _RecordingProvider()
    sms_rec = _RecordingProvider()
    composite = CompositeNotificationProvider(email_provider=email_rec, sms_provider=sms_rec)

    payload = NotificationPayload(
        recipient="traveler@example.com",
        subject="Trip Update",
        body_text="Confirmed",
    )
    assert await composite.send_email(payload) is True
    assert await composite.send_sms("+8801700000001", "OTP 999000") is True

    assert len(email_rec.emails) == 1
    assert len(email_rec.sms_messages) == 0
    assert len(sms_rec.emails) == 0
    assert sms_rec.sms_messages == [("+8801700000001", "OTP 999000")]


def test_configure_from_settings_matrix():
    # 1. Neither SMTP nor SMS configured -> ConsoleNotificationProvider
    cfg_none = SimpleNamespace(SMTP_HOST=None, SMS_WEBHOOK_URL=None)
    p_none = NotificationService.configure_from_settings(cfg_none)
    assert isinstance(p_none, ConsoleNotificationProvider)
    assert NotificationService._provider is p_none

    # 2. Only SMTP configured -> Composite(SMTP, Console)
    cfg_smtp = SimpleNamespace(
        SMTP_HOST="smtp.mailtrap.io",
        SMTP_PORT=2525,
        SMTP_USER="u1",
        SMTP_PASSWORD="p1",
        SMTP_FROM_EMAIL="ops@plan-e.travel",
        SMTP_USE_TLS=False,
        SMS_WEBHOOK_URL=None,
    )
    p_smtp = NotificationService.configure_from_settings(cfg_smtp)
    assert isinstance(p_smtp, CompositeNotificationProvider)
    assert isinstance(p_smtp.email_provider, SMTPNotificationProvider)
    assert p_smtp.email_provider.host == "smtp.mailtrap.io"
    assert p_smtp.email_provider.port == 2525
    assert p_smtp.email_provider.use_tls is False
    assert isinstance(p_smtp.sms_provider, ConsoleNotificationProvider)

    # 3. Only SMS configured -> Composite(Console, WebhookSMS)
    cfg_sms = SimpleNamespace(
        SMTP_HOST=None,
        SMS_WEBHOOK_URL="https://sms.example.com/hook",
        SMS_API_KEY="key-1",
    )
    p_sms = NotificationService.configure_from_settings(cfg_sms)
    assert isinstance(p_sms, CompositeNotificationProvider)
    assert isinstance(p_sms.email_provider, ConsoleNotificationProvider)
    assert isinstance(p_sms.sms_provider, WebhookSMSProvider)
    assert p_sms.sms_provider.webhook_url == "https://sms.example.com/hook"
    assert p_sms.sms_provider.api_key == "key-1"

    # 4. Both SMTP and SMS configured -> Composite(SMTP, WebhookSMS)
    cfg_both = Settings(
        _env_file=None,
        SMTP_HOST="smtp.sendgrid.net",
        SMTP_PORT=587,
        SMTP_USER="apikey",
        SMTP_PASSWORD="sg-password",
        SMTP_FROM_EMAIL="bookings@plan-e.travel",
        SMTP_USE_TLS=True,
        SMS_WEBHOOK_URL="https://sms.example.com/send",
        SMS_API_KEY="sms-key",
    )
    p_both = NotificationService.configure_from_settings(cfg_both)
    assert isinstance(p_both, CompositeNotificationProvider)
    assert isinstance(p_both.email_provider, SMTPNotificationProvider)
    assert isinstance(p_both.sms_provider, WebhookSMSProvider)


@pytest.mark.asyncio
async def test_lifespan_logs_production_console_warning_unless_allowed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    import app.main as main_mod

    monkeypatch.setattr(main_mod.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(main_mod.settings, "AUTO_SEED_DEMO_DATA", False)
    monkeypatch.setattr(main_mod.settings, "SMTP_HOST", None, raising=False)
    monkeypatch.setattr(main_mod.settings, "SMS_WEBHOOK_URL", None, raising=False)
    monkeypatch.setattr(main_mod.settings, "ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD", False, raising=False)
    monkeypatch.setattr(main_mod.settings, "HOLD_EXPIRY_SWEEP_INTERVAL_SECONDS", 60, raising=False)

    caplog.set_level(logging.WARNING, logger="plane.notifications")
    async with lifespan(app):
        pass

    assert any(
        "ConsoleNotificationProvider is active because SMTP_HOST is not configured" in rec.message
        for rec in caplog.records
    )

    caplog.clear()
    monkeypatch.setattr(main_mod.settings, "ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD", True, raising=False)
    async with lifespan(app):
        pass
    assert not any("ConsoleNotificationProvider is active" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_confirmed_booking_dispatches_vendor_alert(client: AsyncClient):
    rec = _RecordingProvider()
    NotificationService.set_provider(rec)

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "john.doe@example.com", "password": "Password123!"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    hotels = (await client.get("/api/v1/hotels")).json()["data"]
    grand = next(h for h in hotels if h["name"] == "The Grand Metropolis Hotel")
    detail = (await client.get(f"/api/v1/hotels/{grand['id']}")).json()["data"]
    room_id = detail["room_types"][0]["id"]

    ci = (date.today() + timedelta(days=20)).isoformat()
    co = (date.today() + timedelta(days=22)).isoformat()

    with patch.object(
        NotificationService,
        "dispatch_vendor_alert",
        wraps=NotificationService.dispatch_vendor_alert,
    ) as vendor_alert_spy:
        resp = await client.post(
            "/api/v1/bookings",
            json={
                "property_id": grand["id"],
                "check_in_date": ci,
                "check_out_date": co,
                "guest_count": 2,
                "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
            },
            headers=headers,
        )

    assert resp.status_code == 201
    data = resp.json()["data"]
    assert data["status"] == "CONFIRMED"

    vendor_alert_spy.assert_awaited_once()
    sig = inspect.signature(NotificationService.dispatch_vendor_alert)
    bound = sig.bind(*vendor_alert_spy.await_args.args, **vendor_alert_spy.await_args.kwargs)
    bound.apply_defaults()
    assert bound.arguments["vendor_email"] == "operations@grandmetropolisdhaka.com"
    assert bound.arguments["property_name"] == "The Grand Metropolis Hotel"
    assert bound.arguments["reservation_code"] == data["reservation_code"]

    recipients = [mail.recipient for mail in rec.emails]
    assert "john.doe@example.com" in recipients
    assert "operations@grandmetropolisdhaka.com" in recipients


@pytest.mark.asyncio
async def test_lifespan_hold_expiry_loop_sleeps_before_first_sweep_and_cancels_cleanly(
    monkeypatch: pytest.MonkeyPatch,
):
    import app.main as main_mod

    monkeypatch.setattr(main_mod.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(main_mod.settings, "AUTO_SEED_DEMO_DATA", False)
    monkeypatch.setattr(main_mod.settings, "ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD", True, raising=False)
    monkeypatch.setattr(main_mod.settings, "HOLD_EXPIRY_SWEEP_INTERVAL_SECONDS", 1, raising=False)

    sweep_calls = 0
    sweep_event = asyncio.Event()

    async def fake_expire(_db):
        nonlocal sweep_calls
        sweep_calls += 1
        sweep_event.set()
        return 1

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", lambda: _DummySessionCtx())
    monkeypatch.setattr(
        main_mod.BookingService,
        "expire_stale_pending_reservations",
        staticmethod(fake_expire),
        raising=False,
    )

    real_sleep = asyncio.sleep
    sleep_intervals: list[float] = []

    async def fast_sleep(delay: float):
        sleep_intervals.append(delay)
        await real_sleep(0.01)

    monkeypatch.setattr(main_mod.asyncio, "sleep", fast_sleep)

    async with lifespan(app):
        await asyncio.wait_for(sweep_event.wait(), timeout=1.0)

    assert sweep_calls >= 1
    assert sleep_intervals[0] == 1

