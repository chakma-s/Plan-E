"""
Plan-E: Automated Transactional Communications & Notification Engine.

Multi-channel and multi-provider architecture:
- Channels: Email, SMS, Webhook
- Providers: Console/Log (dev), SMTP (standard RFC email), Webhook (WhatsApp/SMS gateway)
- Compliant with international anti-spam (CAN-SPAM, GDPR Article 6(1)(b) transactional necessity)
"""

import asyncio
import html
import logging
import smtplib
from abc import ABC, abstractmethod
from datetime import datetime
from email.message import EmailMessage
from typing import Dict, Any, Optional

import httpx

logger = logging.getLogger("plane.notifications")


class NotificationPayload:
    def __init__(
        self,
        recipient: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.recipient = recipient
        self.subject = subject
        self.body_text = body_text
        self.body_html = body_html or f"<pre style=\"font-family:sans-serif;white-space:pre-wrap\">{html.escape(body_text)}</pre>"
        self.metadata = metadata or {}
        self.timestamp = datetime.utcnow().isoformat()


class BaseNotificationProvider(ABC):
    @abstractmethod
    async def send_email(self, payload: NotificationPayload) -> bool:
        pass

    @abstractmethod
    async def send_sms(self, phone: str, message: str) -> bool:
        pass


class ConsoleNotificationProvider(BaseNotificationProvider):
    """
    Standard provider that logs formatted notifications to console/application logs.
    Ideal for development, staging, and zero-cost local execution.
    """

    async def send_email(self, payload: NotificationPayload) -> bool:
        print("\n" + "=" * 65)
        print(f"📧 [TRANSACTIONAL EMAIL SENT] To: {payload.recipient}")
        print(f"📌 Subject: {payload.subject}")
        print("-" * 65)
        print(payload.body_text)
        print("=" * 65 + "\n")
        return True

    async def send_sms(self, phone: str, message: str) -> bool:
        print("\n" + "=" * 65)
        print(f"📱 [TRANSACTIONAL SMS DISPATCHED] To: {phone}")
        print(f"💬 Message: {message}")
        print("=" * 65 + "\n")
        return True


class SMTPNotificationProvider(BaseNotificationProvider):
    """Transactional email provider using stdlib smtplib.SMTP with TLS."""

    def __init__(
        self,
        host: str,
        port: int = 587,
        username: Optional[str] = None,
        password: Optional[str] = None,
        from_email: str = "noreply@plan-e.travel",
        use_tls: bool = True,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.from_email = from_email
        self.use_tls = use_tls

    async def send_email(self, payload: NotificationPayload) -> bool:
        msg = EmailMessage()
        msg["Subject"] = payload.subject
        msg["From"] = self.from_email
        msg["To"] = payload.recipient
        msg.set_content(payload.body_text)
        if payload.body_html:
            msg.add_alternative(payload.body_html, subtype="html")

        def _deliver() -> None:
            with smtplib.SMTP(self.host, self.port, timeout=15) as server:
                server.ehlo()
                if self.use_tls:
                    server.starttls()
                    server.ehlo()
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(msg)

        try:
            await asyncio.to_thread(_deliver)
            return True
        except Exception as exc:
            logger.error("SMTP email delivery failed for %s: %s", payload.recipient, exc)
            return False

    async def send_sms(self, phone: str, message: str) -> bool:
        logger.warning("SMTPNotificationProvider does not support SMS delivery.")
        return False


class WebhookSMSProvider(BaseNotificationProvider):
    """Transactional SMS provider dispatching JSON payloads to an HTTP webhook."""

    def __init__(self, webhook_url: str, api_key: Optional[str] = None) -> None:
        self.webhook_url = webhook_url
        self.api_key = api_key

    async def send_email(self, payload: NotificationPayload) -> bool:
        logger.warning("WebhookSMSProvider does not support email delivery.")
        return False

    async def send_sms(self, phone: str, message: str) -> bool:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    self.webhook_url,
                    json={"to": phone, "message": message},
                    headers=headers,
                )
            if 200 <= resp.status_code < 300:
                return True
            logger.warning(
                "SMS webhook returned HTTP %s for %s", resp.status_code, phone
            )
            return False
        except Exception as exc:
            logger.error("SMS webhook delivery failed for %s: %s", phone, exc)
            return False


class CompositeNotificationProvider(BaseNotificationProvider):
    """Routes email and SMS channels to independent providers."""

    def __init__(
        self,
        email_provider: Optional[BaseNotificationProvider] = None,
        sms_provider: Optional[BaseNotificationProvider] = None,
    ) -> None:
        self.email_provider = email_provider or ConsoleNotificationProvider()
        self.sms_provider = sms_provider or ConsoleNotificationProvider()

    async def send_email(self, payload: NotificationPayload) -> bool:
        return await self.email_provider.send_email(payload)

    async def send_sms(self, phone: str, message: str) -> bool:
        return await self.sms_provider.send_sms(phone, message)


class NotificationService:
    """Singleton coordinator for dispatching system communications."""

    _provider: BaseNotificationProvider = ConsoleNotificationProvider()

    @classmethod
    def set_provider(cls, provider: BaseNotificationProvider):
        cls._provider = provider

    @classmethod
    def configure_from_settings(cls, cfg: Any = None) -> BaseNotificationProvider:
        if cfg is None:
            from app.core.config import settings as cfg

        smtp_host = getattr(cfg, "SMTP_HOST", None)
        sms_webhook_url = getattr(cfg, "SMS_WEBHOOK_URL", None)

        if not smtp_host and not sms_webhook_url:
            provider: BaseNotificationProvider = ConsoleNotificationProvider()
        else:
            email_provider: BaseNotificationProvider = (
                SMTPNotificationProvider(
                    host=smtp_host,
                    port=getattr(cfg, "SMTP_PORT", 587),
                    username=getattr(cfg, "SMTP_USER", None),
                    password=getattr(cfg, "SMTP_PASSWORD", None),
                    from_email=getattr(cfg, "SMTP_FROM_EMAIL", "noreply@plan-e.travel"),
                    use_tls=getattr(cfg, "SMTP_USE_TLS", True),
                )
                if smtp_host
                else ConsoleNotificationProvider()
            )
            sms_provider: BaseNotificationProvider = (
                WebhookSMSProvider(
                    webhook_url=sms_webhook_url,
                    api_key=getattr(cfg, "SMS_API_KEY", None),
                )
                if sms_webhook_url
                else ConsoleNotificationProvider()
            )
            provider = CompositeNotificationProvider(
                email_provider=email_provider,
                sms_provider=sms_provider,
            )

        cls.set_provider(provider)
        return provider

    @classmethod
    async def dispatch_booking_confirmation(
        cls,
        reservation_code: str,
        traveler_email: str,
        traveler_name: str,
        property_name: str,
        check_in_date: str,
        check_out_date: str,
        total_nights: int,
        total_amount: float,
        currency: str = "BDT",
        guide_name: Optional[str] = None,
    ) -> bool:
        """Send immediate booking voucher confirmation to traveler."""
        guide_block = f"\n🧭 Bundled Certified Local Guide: {guide_name}\n(Your guide has been notified and reserved exclusively for your dates.)" if guide_name else ""
        body = (
            f"Dear {traveler_name},\n\n"
            f"Your reservation with Plan-E is officially CONFIRMED!\n\n"
            f"═══════════════════════════════════════════════════════\n"
            f"🔖 Booking Reference Code: {reservation_code}\n"
            f"🏨 Property: {property_name}\n"
            f"📅 Check-In:  {check_in_date}\n"
            f"📅 Check-Out: {check_out_date} ({total_nights} Nights)\n"
            f"💳 Total Charged: {total_amount:.2f} {currency}\n"
            f"{guide_block}\n"
            f"═══════════════════════════════════════════════════════\n\n"
            f"Show this booking code upon arrival. Have a wonderful trip!\n"
            f"— The Plan-E Travel Team"
        )
        body_html = (
            f"<p>Dear {html.escape(traveler_name)},</p>"
            f"<p>Your reservation with Plan-E is officially <strong>CONFIRMED</strong>.</p>"
            f"<ul>"
            f"<li><strong>Reference:</strong> {html.escape(reservation_code)}</li>"
            f"<li><strong>Property:</strong> {html.escape(property_name)}</li>"
            f"<li><strong>Dates:</strong> {html.escape(check_in_date)} to {html.escape(check_out_date)} ({int(total_nights)} Nights)</li>"
            f"<li><strong>Total Charged:</strong> {total_amount:.2f} {html.escape(currency)}</li>"
            + (f"<li><strong>Local Guide:</strong> {html.escape(guide_name)}</li>" if guide_name else "")
            + f"</ul>"
        )
        payload = NotificationPayload(
            recipient=traveler_email,
            subject=f"Reservation Confirmed: {reservation_code} - {property_name}",
            body_text=body,
            body_html=body_html,
            metadata={"reservation_code": reservation_code, "type": "booking_confirmation"},
        )
        return await cls._provider.send_email(payload)

    @classmethod
    async def dispatch_cancellation_confirmation(
        cls,
        reservation_code: str,
        traveler_email: str,
        traveler_name: str,
        property_name: str,
        refund_amount: float,
        currency: str = "BDT",
    ) -> bool:
        """Send cancellation and refund advice notice to traveler."""
        body = (
            f"Dear {traveler_name},\n\n"
            f"Your reservation {reservation_code} at {property_name} has been CANCELLED.\n\n"
            f"═══════════════════════════════════════════════════════\n"
            f"🔖 Reference Code: {reservation_code}\n"
            f"💰 Refund Initiated: {refund_amount:.2f} {currency}\n"
            f"═══════════════════════════════════════════════════════\n\n"
            f"All room inventory and calendar bookings have been released.\n"
            f"Thank you for using Plan-E."
        )
        body_html = (
            f"<p>Dear {html.escape(traveler_name)},</p>"
            f"<p>Your reservation <strong>{html.escape(reservation_code)}</strong> at {html.escape(property_name)} has been cancelled.</p>"
            f"<p>Refund initiated: <strong>{refund_amount:.2f} {html.escape(currency)}</strong>.</p>"
        )
        payload = NotificationPayload(
            recipient=traveler_email,
            subject=f"Reservation Cancelled: {reservation_code}",
            body_text=body,
            body_html=body_html,
            metadata={"reservation_code": reservation_code, "type": "booking_cancellation"},
        )
        return await cls._provider.send_email(payload)

    @classmethod
    async def dispatch_vendor_alert(
        cls,
        vendor_email: str,
        property_name: str,
        reservation_code: str,
        guest_count: int,
        check_in_date: str,
        check_out_date: str,
    ) -> bool:
        """Notify property host of a confirmed reservation."""
        body = (
            f"Hello Host,\n\n"
            f"A new guest reservation has been confirmed for {property_name}.\n\n"
            f"• Booking Code: {reservation_code}\n"
            f"• Dates: {check_in_date} to {check_out_date}\n"
            f"• Guests: {guest_count}\n\n"
            f"Room allocation count has been updated in your Vendor Portal."
        )
        body_html = (
            f"<p>Hello Host,</p>"
            f"<p>New reservation <strong>{html.escape(reservation_code)}</strong> confirmed for {html.escape(property_name)}.</p>"
            f"<p>Dates: {html.escape(check_in_date)} to {html.escape(check_out_date)} ({int(guest_count)} guests).</p>"
        )
        payload = NotificationPayload(
            recipient=vendor_email,
            subject=f"New Booking Alert: {reservation_code} ({property_name})",
            body_text=body,
            body_html=body_html,
        )
        return await cls._provider.send_email(payload)

    @classmethod
    async def dispatch_guide_alert(
        cls,
        guide_email: str,
        guide_name: str,
        reservation_code: str,
        service_date: str,
        duration_days: int,
        property_name: str,
    ) -> bool:
        """Notify certified local guide of a booked expedition."""
        body = (
            f"Hello {guide_name},\n\n"
            f"You have been bundled and booked for a local experience at {property_name}!\n\n"
            f"• Reservation Reference: {reservation_code}\n"
            f"• Date: {service_date} ({duration_days} Day(s))\n\n"
            f"Your calendar availability has been locked for this reservation."
        )
        body_html = (
            f"<p>Hello {html.escape(guide_name)},</p>"
            f"<p>You have been booked for a local experience at {html.escape(property_name)}.</p>"
            f"<p>Reference: <strong>{html.escape(reservation_code)}</strong> — {html.escape(service_date)} ({int(duration_days)} day(s)).</p>"
        )
        payload = NotificationPayload(
            recipient=guide_email,
            subject=f"Guide Expedition Booked: {reservation_code}",
            body_text=body,
            body_html=body_html,
        )
        return await cls._provider.send_email(payload)

    @classmethod
    async def dispatch_otp(
        cls,
        target: str,
        channel: str,
        otp_code: str,
        purpose: str = "authentication",
    ) -> bool:
        """Dispatch 6-digit OTP verification code via Email or SMS."""
        if channel == "email":
            body = (
                f"Your Plan-E Verification Code is: {otp_code}\n\n"
                f"Enter this 6-digit code to complete your {purpose}.\n"
                f"This code will expire in 10 minutes.\n\n"
                f"If you did not request this code, please disregard this email.\n\n"
                f"— The Plan-E Security Team"
            )
            payload = NotificationPayload(
                recipient=target,
                subject=f"Plan-E Verification Code: {otp_code}",
                body_text=body,
                metadata={"otp": otp_code, "purpose": purpose},
            )
            return await cls._provider.send_email(payload)
        else:
            message = f"Your Plan-E verification code is {otp_code}. Valid for 10 minutes. Do not share this code."
            return await cls._provider.send_sms(target, message)

