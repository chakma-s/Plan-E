"""Regression tests for bootstrap_admin CLI helper and SEED_ADMIN_EMAIL override."""

from __future__ import annotations

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models.user import User, UserRole
from app.scripts import bootstrap_admin as bootstrap_mod


@pytest.mark.asyncio
async def test_bootstrap_admin_creates_and_promotes_admin_and_can_login(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    class _SessionCM:
        async def __aenter__(self):
            return db_session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(bootstrap_mod, "AsyncSessionLocal", lambda: _SessionCM())

    # 1. Create a brand new admin user using password_hash cleanly
    await bootstrap_mod.bootstrap_admin(
        email="onlyplaneadmin@gmail.com",
        password="AdminStrongPass2026!",
        full_name="Plan-E Admin",
    )
    created = (
        await db_session.execute(select(User).where(User.email == "onlyplaneadmin@gmail.com"))
    ).scalar_one_or_none()
    assert created is not None
    assert created.role == UserRole.ADMIN
    assert created.is_active is True
    assert created.is_verified is True

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "onlyplaneadmin@gmail.com", "password": "AdminStrongPass2026!"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["data"]["user"]["role"] == "ADMIN"

    # 2. Promote an existing CUSTOMER user to ADMIN and rotate password
    cust = User(
        email="promote.me@gmail.com",
        password_hash=get_password_hash("OldCustomerPass123!"),
        full_name="Promote Me",
        role=UserRole.CUSTOMER,
        is_active=True,
        is_verified=False,
    )
    db_session.add(cust)
    await db_session.commit()

    await bootstrap_mod.bootstrap_admin(
        email="promote.me@gmail.com",
        password="PromotedAdminPass2026!",
        full_name="Promoted Admin",
    )
    await db_session.refresh(cust)
    assert cust.role == UserRole.ADMIN
    assert cust.is_verified is True
    assert cust.token_version >= 1
