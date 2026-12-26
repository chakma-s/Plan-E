"""Tests for Bangladesh operator phone normalization and consumer portal placeholder/social OAuth UI wiring."""

from __future__ import annotations

from pathlib import Path

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User
from app.services.auth_service import AuthService

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_normalize_phone_bangladesh_operator_formats():
    # Local 013-019 (11 digits) and 8801... normalize to canonical +8801...
    assert AuthService.normalize_phone("01712345678") == "+8801712345678"
    assert AuthService.normalize_phone("01812-345678") == "+8801812345678"
    assert AuthService.normalize_phone("8801912345678") == "+8801912345678"
    assert AuthService.normalize_phone("+880 1312 345678") == "+8801312345678"
    # Non-BD international numbers stay intact
    assert AuthService.normalize_phone("+1 555 123 4567") == "+15551234567"
    assert AuthService.normalize_phone(None) is None


def test_consumer_portal_uses_bangladesh_phone_placeholder_and_social_badges():
    html = (REPO_ROOT / "web_portal" / "consumer" / "index.html").read_text(encoding="utf-8")
    assert "+8801712345678" in html
    assert "+919876543210" not in html
    assert 'id="socialAppleBtn"' in html
    assert 'id="socialGoogleBtn"' in html

    js = (REPO_ROOT / "web_portal" / "assets" / "js" / "consumer.js").read_text(encoding="utf-8")
    assert "syncSocialLoginButtons" in js


@pytest.mark.asyncio
async def test_register_and_otp_match_across_bangladesh_local_and_e164_phone(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)

    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "bd.traveler@example.com",
            "password": "Password123!",
            "full_name": "BD Traveler",
            "phone_number": "01712345678",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["data"]["phone_number"] == "+8801712345678"

    # Duplicate registration with +880 format must be rejected consistently
    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "bd.traveler2@example.com",
            "password": "Password123!",
            "full_name": "BD Traveler 2",
            "phone_number": "+8801712345678",
        },
    )
    assert dup.status_code == 400

    # OTP send with +880 format and verify with local 017 format must match same user
    send_res = await client.post(
        "/api/v1/auth/otp/send",
        json={"target": "+8801712345678", "purpose": "login"},
    )
    assert send_res.status_code == 200
    send_data = send_res.json()["data"]
    assert send_data["target"] == "+8801712345678"
    code = send_data["dev_code_hint"]
    assert code and len(code) == 6

    verify_res = await client.post(
        "/api/v1/auth/otp/verify",
        json={"target": "01712345678", "otp_code": code, "purpose": "login"},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["data"]["user"]["email"] == "bd.traveler@example.com"

    users = (await db_session.execute(select(User).where(User.phone_number == "+8801712345678"))).scalars().all()
    assert len(users) == 1
