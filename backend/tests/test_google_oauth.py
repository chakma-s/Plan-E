"""Tests for Google OAuth 2.0 server-side redirect login, state binding, and role safety."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash
from app.models.user import User, UserRole
from app.services.auth_service import AuthService


def _extract_location(resp) -> tuple[str, dict[str, list[str]]]:
    loc = resp.headers.get("location", "")
    parsed = urlparse(loc)
    return parsed.path, parse_qs(parsed.query)


@pytest.mark.asyncio
async def test_google_oauth_unconfigured_reports_false_and_redirects_cleanly(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", None)
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", None)

    prov_res = await client.get("/api/v1/auth/oauth/providers")
    assert prov_res.status_code == 200
    assert prov_res.json()["data"]["google"] is False

    login_res = await client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    assert login_res.status_code == 302
    path, qs = _extract_location(login_res)
    assert path == "/consumer"
    assert qs.get("auth_error") == ["google_not_configured"]


@pytest.mark.asyncio
async def test_google_oauth_login_redirect_and_end_to_end_new_user_signup(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "test-google-secret")

    prov_res = await client.get("/api/v1/auth/oauth/providers")
    assert prov_res.status_code == 200
    assert prov_res.json()["data"]["google"] is True

    login_res = await client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    assert login_res.status_code == 302

    loc = login_res.headers["location"]
    assert loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    parsed = urlparse(loc)
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["test-google-client-id.apps.googleusercontent.com"]
    assert qs["redirect_uri"] == ["http://test/api/v1/auth/oauth/google/callback"]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == ["openid email profile"]
    state_token = qs["state"][0]
    oauth_nonce = login_res.cookies["plane_oauth_state"]

    async def fake_fetch_userinfo(code: str, redirect_uri: str) -> dict:
        assert code == "auth-code-123"
        assert redirect_uri == "http://test/api/v1/auth/oauth/google/callback"
        return {
            "sub": "google-sub-999",
            "email": "MyGmailTraveler@Gmail.com",
            "email_verified": True,
            "name": "Gmail Traveler",
        }

    monkeypatch.setattr(AuthService, "fetch_google_userinfo", staticmethod(fake_fetch_userinfo))

    client.cookies.set("plane_oauth_state", oauth_nonce)
    cb_res = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"code": "auth-code-123", "state": state_token},
        follow_redirects=False,
    )
    assert cb_res.status_code == 302
    path, cb_qs = _extract_location(cb_res)
    assert path == "/consumer"
    assert cb_qs.get("auth_status") == ["google_success"]
    assert "plane_consumer_session" in cb_res.cookies
    assert "plane_consumer_csrf" in cb_res.cookies

    # Consumer portal session cookie must hydrate /auth/me
    client.cookies.clear()
    client.cookies.set("plane_consumer_session", cb_res.cookies["plane_consumer_session"])
    me_res = await client.get(
        "/api/v1/auth/me",
        headers={"X-Portal-Context": "consumer"},
    )
    assert me_res.status_code == 200
    me_data = me_res.json()["data"]
    assert me_data["email"] == "mygmailtraveler@gmail.com"
    assert me_data["role"] == "CUSTOMER"
    assert me_data["is_verified"] is True

    created_user = (
        await db_session.execute(select(User).where(User.email == "mygmailtraveler@gmail.com"))
    ).scalar_one_or_none()
    assert created_user is not None
    assert created_user.role == UserRole.CUSTOMER


@pytest.mark.asyncio
async def test_google_oauth_callback_rejects_missing_or_mismatched_state(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "test-client")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "test-secret")

    called = False

    async def should_not_run(code: str, redirect_uri: str) -> dict:
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(AuthService, "fetch_google_userinfo", staticmethod(should_not_run))

    login_res = await client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    state_token = parse_qs(urlparse(login_res.headers["location"]).query)["state"][0]

    # Missing state cookie -> CSRF rejection
    client.cookies.clear()
    res_no_cookie = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"code": "abc", "state": state_token},
        follow_redirects=False,
    )
    assert res_no_cookie.status_code == 302
    assert _extract_location(res_no_cookie)[1]["auth_error"] == ["google_state_invalid"]
    assert "plane_consumer_session" not in res_no_cookie.cookies
    assert called is False

    # Wrong nonce cookie -> CSRF rejection
    client.cookies.clear()
    client.cookies.set("plane_oauth_state", "wrong-nonce")
    res_wrong_cookie = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"code": "abc", "state": state_token},
        follow_redirects=False,
    )
    assert res_wrong_cookie.status_code == 302
    assert _extract_location(res_wrong_cookie)[1]["auth_error"] == ["google_state_invalid"]
    assert "plane_consumer_session" not in res_wrong_cookie.cookies
    assert called is False


@pytest.mark.asyncio
async def test_google_oauth_blocks_unverified_email_and_privileged_roles(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "test-client")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "test-secret")

    admin_user = User(
        email="ops-admin-oauth@gmail.com",
        password_hash=get_password_hash("StrongAdminPass123!"),
        full_name="Ops Admin",
        role=UserRole.ADMIN,
        is_active=True,
        is_verified=True,
    )
    db_session.add(admin_user)
    await db_session.commit()

    # 1. Unverified email rejected
    login1 = await client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    state1 = parse_qs(urlparse(login1.headers["location"]).query)["state"][0]

    async def unverified_userinfo(code: str, redirect_uri: str) -> dict:
        return {"email": "spoofed@gmail.com", "email_verified": False, "name": "Spoofer"}

    monkeypatch.setattr(AuthService, "fetch_google_userinfo", staticmethod(unverified_userinfo))
    client.cookies.set("plane_oauth_state", login1.cookies["plane_oauth_state"])
    res1 = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"code": "c1", "state": state1},
        follow_redirects=False,
    )
    assert _extract_location(res1)[1]["auth_error"] == ["google_email_unverified"]
    assert "plane_consumer_session" not in res1.cookies

    # 2. Privileged ADMIN email rejected via consumer OAuth
    login2 = await client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    state2 = parse_qs(urlparse(login2.headers["location"]).query)["state"][0]

    async def admin_userinfo(code: str, redirect_uri: str) -> dict:
        return {"email": "ops-admin-oauth@gmail.com", "email_verified": True, "name": "Ops Admin"}

    monkeypatch.setattr(AuthService, "fetch_google_userinfo", staticmethod(admin_userinfo))
    client.cookies.set("plane_oauth_state", login2.cookies["plane_oauth_state"])
    res2 = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"code": "c2", "state": state2},
        follow_redirects=False,
    )
    assert _extract_location(res2)[1]["auth_error"] == ["google_privileged_account"]
    assert "plane_consumer_session" not in res2.cookies

    # 3. Cancelled OAuth consent handled gracefully
    res_cancel = await client.get(
        "/api/v1/auth/oauth/google/callback",
        params={"error": "access_denied"},
        follow_redirects=False,
    )
    assert _extract_location(res_cancel)[1]["auth_error"] == ["google_cancelled"]
