"""Tests verifying strict database isolation so tests never touch backend/plane.db."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import engine as app_engine
from app.core.security import get_password_hash
from app.models.user import User, UserRole

BACKEND_DIR = Path(__file__).resolve().parent.parent
PLANE_DB_PATH = BACKEND_DIR / "plane.db"
EXPECTED_PLANE_DB_SIZE = 1_851_392
EXPECTED_PLANE_DB_SHA256 = (
    "C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379"
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def test_settings_and_engine_never_target_plane_db():
    """Settings and app engine must bind to isolated in-memory test DB, never plane.db."""
    assert settings.ENVIRONMENT == "testing"
    assert settings.DATABASE_URL == "sqlite+aiosqlite:///:memory:"
    assert "plane.db" not in settings.DATABASE_URL.lower()
    assert "plane.db" not in str(app_engine.url).lower()


def test_plane_db_baseline_integrity():
    """Verify backend/plane.db exists and matches baseline byte size and SHA-256."""
    assert PLANE_DB_PATH.exists(), f"Missing baseline DB at {PLANE_DB_PATH}"
    stat = PLANE_DB_PATH.stat()
    assert stat.st_size == EXPECTED_PLANE_DB_SIZE
    assert _sha256_file(PLANE_DB_PATH) == EXPECTED_PLANE_DB_SHA256


@pytest.mark.asyncio
async def test_db_session_uses_isolated_memory_db_part1_write(db_session: AsyncSession):
    """Writing inside db_session uses an isolated in-memory SQLite DB."""
    assert "plane.db" not in str(db_session.bind.url).lower()
    assert ":memory:" in str(db_session.bind.url).lower()

    canary = User(
        email="isolation.canary.m1@example.com",
        password_hash=get_password_hash("IsolationPass123!"),
        full_name="M1 Isolation Canary",
        role=UserRole.CUSTOMER,
        is_active=True,
        is_verified=True,
    )
    db_session.add(canary)
    await db_session.commit()

    res = await db_session.execute(
        select(User).where(User.email == "isolation.canary.m1@example.com")
    )
    assert res.scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_db_session_uses_isolated_memory_db_part2_clean_slate(db_session: AsyncSession):
    """Per-function db_session starts fresh and never leaks prior test writes."""
    res = await db_session.execute(
        select(User).where(User.email == "isolation.canary.m1@example.com")
    )
    assert res.scalar_one_or_none() is None


def test_pre_import_guard_raises_if_app_loaded_early():
    """Importing tests.conftest when app.core.config is already loaded must fail fast."""
    code = (
        "import sys; sys.path.insert(0, r'" + str(BACKEND_DIR) + "'); "
        "import app.core.config; "
        "import tests.conftest"
    )
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "RuntimeError" in proc.stderr
    assert "app.core.config" in proc.stderr
