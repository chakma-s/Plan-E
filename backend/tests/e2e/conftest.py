"""
Self-contained E2E test harness for PLAN-E Phase 1 (backend/ and web_portal/).

Isolation Guarantees:
1. Overrides DATABASE_URL to an isolated SQLite DB BEFORE importing any app.* modules,
   never touching backend/plane.db.
2. Uses distinct fixture names (e2e_engine, e2e_db_session, e2e_client) so parent
   backend/tests/conftest.py's undisposed StaticPool engine is never triggered.
3. Verifies backend/plane.db SHA-256 before and after the E2E test session.
4. Copies a session-scoped pre-seeded SQLite template per test function and disposes
   every NullPool async engine cleanly so pytest exits with code 0 (zero hangs).
5. Uses a per-request AsyncSession override in e2e_client for true concurrency safety.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
import uuid
from datetime import date, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# 1. Pre-Import Environment & Path Isolation (MUST run before any `app.*` import)
# ---------------------------------------------------------------------------
E2E_DIR = Path(__file__).resolve().parent
BACKEND_DIR = E2E_DIR.parent.parent
REPO_ROOT = BACKEND_DIR.parent
WEB_PORTAL_DIR = REPO_ROOT / "web_portal"
PLANE_DB_PATH = BACKEND_DIR / "plane.db"
EXPECTED_PLANE_DB_SHA256 = (
    "C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379"
)

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Guarantee app.core.config / app.core.database never bind to plane.db
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["ENVIRONMENT"] = "testing"
os.environ["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "e2e-test-secret-key-not-for-production-32bytes"
)
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "120")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

# Import all ORM models (including OTPVerification in app.models.user) before Base.metadata.create_all
import app.models  # noqa: E402, F401
import app.models.user  # noqa: E402, F401
from app.core.config import settings  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.core.rate_limit import RateLimitMiddleware  # noqa: E402
from app.core.regional_policy import RegionalPolicyManager  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.main import app  # noqa: E402
from app.models.base import Base  # noqa: E402
from app.models.booking import (  # noqa: E402
    BookingStatus,
    BookingType,
    GuideBookingItem,
    PaymentStatus,
    Reservation,
    RoomBookingItem,
)
from app.models.guide import (  # noqa: E402
    GuideAvailability,
    LocalGuide,
    ResortGuideAssociation,
)
from app.models.property import Property, PropertyType  # noqa: E402
from app.models.review import Review, ReviewTargetType  # noqa: E402
from app.models.room import RoomAllocation, RoomType  # noqa: E402
from app.models.user import OTPVerification, User, UserRole, VendorProfile  # noqa: E402
from app.seed_data import init_db  # noqa: E402

assert "plane.db" not in settings.DATABASE_URL, (
    f"E2E isolation breach: settings.DATABASE_URL resolved to {settings.DATABASE_URL}"
)


# ---------------------------------------------------------------------------
# 2. Deterministic Seed Constants (Matching app/seed_data.py)
# ---------------------------------------------------------------------------
SEEDED_PASSWORD = "Password123!"

SEEDED_USERS: Dict[str, Dict[str, Any]] = {
    "admin": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000001"),
        "email": "admin@plane-travel.com",
        "role": UserRole.ADMIN,
    },
    "hotel_vendor": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000002"),
        "email": "host@grandmetropolis.com",
        "role": UserRole.VENDOR,
    },
    "resort_vendor": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000003"),
        "email": "host@azurebayresort.com",
        "role": UserRole.VENDOR,
    },
    "customer": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000006"),
        "email": "john.doe@example.com",
        "role": UserRole.CUSTOMER,
    },
    "dhaka_vendor": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000010"),
        "email": "vendor.dhaka@heritagepalace.com",
        "role": UserRole.VENDOR,
    },
    "guide": {
        "id": uuid.UUID("a0000000-0000-0000-0000-000000000015"),
        "email": "guide.tariq@travelguides.com",
        "role": UserRole.GUIDE,
    },
}

SEEDED_VENDOR_PROFILES: Dict[str, uuid.UUID] = {
    "hotel_vendor": uuid.UUID("b0000000-0000-0000-0000-000000000001"),
    "resort_vendor": uuid.UUID("b0000000-0000-0000-0000-000000000002"),
    "dhaka_vendor": uuid.UUID("b0000000-0000-0000-0000-000000000010"),
}

SEEDED_PROPERTIES: Dict[str, uuid.UUID] = {
    "grand_metropolis_hotel": uuid.UUID("c0000000-0000-0000-0000-000000000001"),
    "azure_bay_resort": uuid.UUID("c0000000-0000-0000-0000-000000000002"),
    "heritage_palace_hotel": uuid.UUID("c0000000-0000-0000-0000-000000000011"),
    "padma_riverside_resort": uuid.UUID("c0000000-0000-0000-0000-000000000012"),
}

SEEDED_ROOMS: Dict[str, uuid.UUID] = {
    "metropolis_executive_king": uuid.UUID("d0000000-0000-0000-0000-000000000001"),
    "metropolis_skyline_suite": uuid.UUID("d0000000-0000-0000-0000-000000000002"),
    "azure_overwater_pavilion": uuid.UUID("d0000000-0000-0000-0000-000000000003"),
    "azure_beachfront_villa": uuid.UUID("d0000000-0000-0000-0000-000000000004"),
    "heritage_premiere_room": uuid.UUID("d0000000-0000-0000-0000-000000000011"),
    "heritage_maharaja_suite": uuid.UUID("d0000000-0000-0000-0000-000000000012"),
    "padma_valley_chalet": uuid.UUID("d0000000-0000-0000-0000-000000000013"),
    "padma_cliff_villa": uuid.UUID("d0000000-0000-0000-0000-000000000014"),
}

SEEDED_GUIDES: Dict[str, uuid.UUID] = {
    "kai_tanaka": uuid.UUID("e0000000-0000-0000-0000-000000000001"),
    "maya_lin": uuid.UUID("e0000000-0000-0000-0000-000000000002"),
    "tariqul_islam": uuid.UUID("e0000000-0000-0000-0000-000000000011"),
}


# ---------------------------------------------------------------------------
# 3. plane.db SHA-256 Guard
# ---------------------------------------------------------------------------
def compute_sha256(path: Path) -> str:
    """Compute uppercase SHA-256 hex digest of a file."""
    if not path.exists():
        raise AssertionError(f"Required file does not exist: {path}")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


@pytest.fixture(scope="session", autouse=True)
def verify_plane_db_untouched():
    """Verify backend/plane.db is unaltered before and after the E2E test session."""
    before_hash = compute_sha256(PLANE_DB_PATH)
    assert before_hash == EXPECTED_PLANE_DB_SHA256, (
        f"backend/plane.db SHA-256 mismatch BEFORE E2E session: "
        f"expected {EXPECTED_PLANE_DB_SHA256}, got {before_hash}"
    )
    yield before_hash
    after_hash = compute_sha256(PLANE_DB_PATH)
    assert after_hash == EXPECTED_PLANE_DB_SHA256, (
        f"backend/plane.db was MODIFIED during E2E session! "
        f"expected {EXPECTED_PLANE_DB_SHA256}, got {after_hash}"
    )


# ---------------------------------------------------------------------------
# 4. Isolated Temp SQLite Template + Per-Test DB Engine & ASGI Client
# ---------------------------------------------------------------------------
async def _build_template_db(tpl_path: Path) -> None:
    tpl_engine = create_async_engine(
        f"sqlite+aiosqlite:///{tpl_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )
    try:
        async with tpl_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        tpl_session_maker = async_sessionmaker(
            bind=tpl_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autocommit=False,
            autoflush=False,
        )
        async with tpl_session_maker() as session:
            await init_db(session)
    finally:
        await tpl_engine.dispose()


@pytest.fixture(scope="session")
def e2e_template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create and seed a reusable SQLite template DB once per E2E session."""
    tpl_dir = tmp_path_factory.mktemp("e2e_template")
    tpl_path = tpl_dir / "template.db"
    asyncio.run(_build_template_db(tpl_path))
    return tpl_path


@pytest.fixture(scope="function")
def e2e_db_path(tmp_path: Path, e2e_template_db: Path) -> Path:
    """Copy the pre-seeded template DB into a fresh per-test file."""
    dst = tmp_path / "e2e_test.db"
    shutil.copy2(e2e_template_db, dst)
    return dst


@pytest_asyncio.fixture(scope="function")
async def e2e_engine(e2e_db_path: Path) -> AsyncGenerator[AsyncEngine, None]:
    """Per-test NullPool SQLite async engine, explicitly disposed on teardown."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{e2e_db_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture(scope="function")
def e2e_session_factory(
    e2e_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to the per-test isolated SQLite engine."""
    return async_sessionmaker(
        bind=e2e_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )


@pytest_asyncio.fixture(scope="function")
async def e2e_db_session(
    e2e_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Direct AsyncSession for test-side ORM setup & state assertions."""
    async with e2e_session_factory() as session:
        try:
            yield session
        finally:
            await session.close()


@pytest_asyncio.fixture(scope="function")
async def e2e_client(
    e2e_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    """
    ASGI AsyncClient overriding app's get_db with a fresh AsyncSession per request.
    Supports concurrent asyncio.gather requests cleanly without session sharing bugs.
    """

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with e2e_session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 5. Global Middleware & Policy State Reset (Per-Test Autouse)
# ---------------------------------------------------------------------------
def get_rate_limit_middleware() -> Optional[RateLimitMiddleware]:
    """Walk app.middleware_stack (building it if needed) to locate RateLimitMiddleware."""
    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    curr: Any = app.middleware_stack
    while curr is not None:
        if isinstance(curr, RateLimitMiddleware):
            return curr
        curr = getattr(curr, "app", None)
    return None


@pytest.fixture(scope="function", autouse=True)
def _reset_global_app_state():
    """Clear in-memory rate-limit counters and regional overrides before & after each test."""
    rl = get_rate_limit_middleware()
    if rl is not None:
        rl.limiter._clients.clear()
        rl.limiter.requests_per_minute = settings.RATE_LIMIT_PER_MINUTE
        if rl.auth_limiter is not None:
            rl.auth_limiter._clients.clear()
            rl.auth_limiter.requests_per_minute = settings.AUTH_RATE_LIMIT_PER_MINUTE
    RegionalPolicyManager._active_region_override = None

    yield

    rl_after = get_rate_limit_middleware()
    if rl_after is not None:
        rl_after.limiter._clients.clear()
        rl_after.limiter.requests_per_minute = settings.RATE_LIMIT_PER_MINUTE
        if rl_after.auth_limiter is not None:
            rl_after.auth_limiter._clients.clear()
            rl_after.auth_limiter.requests_per_minute = settings.AUTH_RATE_LIMIT_PER_MINUTE
    RegionalPolicyManager._active_region_override = None


# ---------------------------------------------------------------------------
# 6. Auth & Header Helpers
# ---------------------------------------------------------------------------
async def auth_headers_for(
    client: AsyncClient,
    email: str,
    password: str = SEEDED_PASSWORD,
) -> Dict[str, str]:
    """Authenticate via POST /api/v1/auth/login and return Bearer headers."""
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, (
        f"Login failed for {email}: status={resp.status_code}, body={resp.text}"
    )
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def mint_token_headers(user_id: uuid.UUID | str) -> Dict[str, str]:
    """Mint a signed HS256 Bearer header directly for a given user UUID."""
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(scope="function")
async def admin_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["admin"]["email"])


@pytest_asyncio.fixture(scope="function")
async def vendor_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["hotel_vendor"]["email"])


@pytest_asyncio.fixture(scope="function")
async def resort_vendor_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["resort_vendor"]["email"])


@pytest_asyncio.fixture(scope="function")
async def dhaka_vendor_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["dhaka_vendor"]["email"])


@pytest_asyncio.fixture(scope="function")
async def customer_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["customer"]["email"])


@pytest_asyncio.fixture(scope="function")
async def guide_headers(e2e_client: AsyncClient) -> Dict[str, str]:
    return await auth_headers_for(e2e_client, SEEDED_USERS["guide"]["email"])


# ---------------------------------------------------------------------------
# 7. Deterministic Async Entity Factory Helpers (for M2-M4 Tests)
# ---------------------------------------------------------------------------
async def create_test_user(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    password: str = SEEDED_PASSWORD,
    full_name: str = "E2E Test User",
    phone_number: Optional[str] = "+880-1700-000001",
    role: UserRole = UserRole.CUSTOMER,
    is_active: bool = True,
    is_verified: bool = True,
    commit: bool = True,
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=(email or f"e2e.user.{uuid.uuid4().hex[:10]}@example.com").lower(),
        password_hash=get_password_hash(password),
        full_name=full_name,
        phone_number=phone_number,
        role=role,
        is_active=is_active,
        is_verified=is_verified,
    )
    session.add(user)
    if commit:
        await session.commit()
        await session.refresh(user)
    else:
        await session.flush()
    return user


async def create_test_vendor_profile(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    business_name: str = "E2E Hospitality Group",
    tax_id: Optional[str] = "BD-BIN-E2E-0001",
    contact_email: Optional[str] = None,
    contact_phone: str = "+880-1711-999888",
    is_verified: bool = True,
    commit: bool = True,
) -> VendorProfile:
    profile = VendorProfile(
        id=uuid.uuid4(),
        user_id=user_id,
        business_name=business_name,
        tax_id=tax_id,
        contact_email=contact_email or f"vendor.{uuid.uuid4().hex[:8]}@example.com",
        contact_phone=contact_phone,
        is_verified=is_verified,
    )
    session.add(profile)
    if commit:
        await session.commit()
        await session.refresh(profile)
    else:
        await session.flush()
    return profile


async def create_test_property(
    session: AsyncSession,
    vendor_id: uuid.UUID,
    *,
    property_type: PropertyType = PropertyType.HOTEL,
    name: Optional[str] = None,
    slug: Optional[str] = None,
    description: str = "E2E test property description for verification.",
    tagline: Optional[str] = "Verified E2E Property",
    address: str = "100 Gulshan Avenue",
    city: str = "Dhaka",
    state: Optional[str] = "Dhaka Division",
    country: str = "Bangladesh",
    postal_code: Optional[str] = "1212",
    latitude: Decimal = Decimal("23.7800000"),
    longitude: Decimal = Decimal("90.4100000"),
    star_rating: Decimal = Decimal("4.5"),
    cover_image_url: str = "https://images.unsplash.com/photo-1566073771259-6a8506099945",
    gallery_images: Optional[List[str]] = None,
    amenities: Optional[List[str]] = None,
    is_published: bool = True,
    commit: bool = True,
) -> Property:
    uid_short = uuid.uuid4().hex[:8]
    prop = Property(
        id=uuid.uuid4(),
        vendor_id=vendor_id,
        property_type=property_type,
        name=name or f"E2E {property_type.value.title()} {uid_short}",
        slug=slug or f"e2e-{property_type.value.lower()}-{uid_short}",
        description=description,
        tagline=tagline,
        address=address,
        city=city,
        state=state,
        country=country,
        postal_code=postal_code,
        latitude=latitude,
        longitude=longitude,
        star_rating=star_rating,
        cover_image_url=cover_image_url,
        gallery_images=gallery_images
        if gallery_images is not None
        else ["https://images.unsplash.com/photo-1582719478250-c89cae4dc85b"],
        amenities=amenities if amenities is not None else ["Fast Fiber WiFi", "24/7 Check-in"],
        is_published=is_published,
    )
    session.add(prop)
    if commit:
        await session.commit()
        await session.refresh(prop)
    else:
        await session.flush()
    return prop


async def create_test_room_type(
    session: AsyncSession,
    property_id: uuid.UUID,
    *,
    name: Optional[str] = None,
    description: Optional[str] = "Comfortable E2E test room.",
    max_occupancy: int = 2,
    bed_configuration: str = "1 King Bed",
    base_price_per_night: Decimal = Decimal("200.00"),
    amenities: Optional[List[str]] = None,
    images: Optional[List[str]] = None,
    is_active: bool = True,
    commit: bool = True,
) -> RoomType:
    room = RoomType(
        id=uuid.uuid4(),
        property_id=property_id,
        name=name or f"E2E Room {uuid.uuid4().hex[:6]}",
        description=description,
        max_occupancy=max_occupancy,
        bed_configuration=bed_configuration,
        base_price_per_night=base_price_per_night,
        amenities=amenities if amenities is not None else ["WiFi", "Rain Shower"],
        images=images
        if images is not None
        else ["https://images.unsplash.com/photo-1618773928121-c32242e63f39"],
        is_active=is_active,
    )
    session.add(room)
    if commit:
        await session.commit()
        await session.refresh(room)
    else:
        await session.flush()
    return room


async def create_test_allocations(
    session: AsyncSession,
    room_type_id: uuid.UUID,
    start_date: date,
    days: int = 1,
    *,
    total_allocated: int = 5,
    booked_count: int = 0,
    rate_multiplier: Decimal = Decimal("1.00"),
    is_closed: bool = False,
    commit: bool = True,
) -> List[RoomAllocation]:
    """Create or update daily RoomAllocation rows for [start_date, start_date + days)."""
    created_or_updated: List[RoomAllocation] = []
    for offset in range(days):
        target_d = start_date + timedelta(days=offset)
        existing_res = await session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == room_type_id,
                RoomAllocation.allocation_date == target_d,
            )
        )
        alloc = existing_res.scalar_one_or_none()
        if alloc is None:
            alloc = RoomAllocation(
                room_type_id=room_type_id,
                allocation_date=target_d,
                total_allocated=total_allocated,
                booked_count=booked_count,
                rate_multiplier=rate_multiplier,
                is_closed=is_closed,
            )
            session.add(alloc)
        else:
            alloc.total_allocated = total_allocated
            alloc.booked_count = booked_count
            alloc.rate_multiplier = rate_multiplier
            alloc.is_closed = is_closed
        created_or_updated.append(alloc)

    if commit:
        await session.commit()
        for alloc in created_or_updated:
            await session.refresh(alloc)
    else:
        await session.flush()
    return created_or_updated


async def create_test_guide(
    session: AsyncSession,
    *,
    vendor_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
    full_name: Optional[str] = None,
    headline: str = "Certified E2E Expedition Leader",
    bio: str = "Experienced local guide for E2E verification scenarios.",
    profile_photo_url: str = "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d",
    languages: Optional[List[str]] = None,
    years_of_experience: int = 5,
    license_number: Optional[str] = None,
    hourly_rate: Decimal = Decimal("30.00"),
    daily_rate: Decimal = Decimal("180.00"),
    specialties: Optional[List[str]] = None,
    is_verified: bool = True,
    is_active: bool = True,
    resort_ids: Optional[List[uuid.UUID]] = None,
    commit: bool = True,
) -> LocalGuide:
    uid_short = uuid.uuid4().hex[:6].upper()
    guide = LocalGuide(
        id=uuid.uuid4(),
        user_id=user_id,
        vendor_id=vendor_id,
        full_name=full_name or f"E2E Guide {uid_short}",
        headline=headline,
        bio=bio,
        profile_photo_url=profile_photo_url,
        languages=languages if languages is not None else ["English", "Bangla"],
        years_of_experience=years_of_experience,
        license_number=license_number or f"BD-E2E-{uid_short}",
        hourly_rate=hourly_rate,
        daily_rate=daily_rate,
        specialties=specialties if specialties is not None else ["Heritage Walks"],
        is_verified=is_verified,
        is_active=is_active,
    )
    session.add(guide)
    await session.flush()

    if resort_ids:
        for idx, r_id in enumerate(resort_ids):
            session.add(
                ResortGuideAssociation(
                    resort_id=r_id,
                    guide_id=guide.id,
                    is_primary=(idx == 0),
                )
            )

    if commit:
        await session.commit()
        await session.refresh(guide)
    else:
        await session.flush()
    return guide


async def create_test_guide_availability(
    session: AsyncSession,
    guide_id: uuid.UUID,
    start_date: date,
    days: int = 1,
    *,
    is_available: bool = True,
    is_booked: bool = False,
    commit: bool = True,
) -> List[GuideAvailability]:
    """Create or update daily GuideAvailability rows for [start_date, start_date + days)."""
    rows: List[GuideAvailability] = []
    for offset in range(days):
        target_d = start_date + timedelta(days=offset)
        existing_res = await session.execute(
            select(GuideAvailability).where(
                GuideAvailability.guide_id == guide_id,
                GuideAvailability.availability_date == target_d,
            )
        )
        avail = existing_res.scalar_one_or_none()
        if avail is None:
            avail = GuideAvailability(
                guide_id=guide_id,
                availability_date=target_d,
                is_available=is_available,
                is_booked=is_booked,
            )
            session.add(avail)
        else:
            avail.is_available = is_available
            avail.is_booked = is_booked
        rows.append(avail)

    if commit:
        await session.commit()
        for row in rows:
            await session.refresh(row)
    else:
        await session.flush()
    return rows


async def create_test_booking_via_orm(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    property_id: uuid.UUID,
    room_type_id: uuid.UUID,
    check_in_date: date,
    check_out_date: date,
    rooms_count: int = 1,
    guest_count: int = 2,
    booking_type: BookingType = BookingType.HOTEL_ONLY,
    status: BookingStatus = BookingStatus.CONFIRMED,
    payment_status: PaymentStatus = PaymentStatus.PAID,
    guide_id: Optional[uuid.UUID] = None,
    guide_service_date: Optional[date] = None,
    guide_duration_days: int = 1,
    region_code: str = "BD",
    special_requests: Optional[str] = None,
    special_requirements: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    commit: bool = True,
) -> Reservation:
    """Create a Reservation (+ RoomBookingItem + optional GuideBookingItem) directly via ORM."""
    total_nights = (check_out_date - check_in_date).days
    assert total_nights > 0, "check_out_date must be after check_in_date"

    room_res = await session.execute(
        select(RoomType).where(RoomType.id == room_type_id)
    )
    room_type = room_res.scalar_one()
    price_per_night = Decimal(str(room_type.base_price_per_night))
    room_subtotal = (price_per_night * total_nights * rooms_count).quantize(
        Decimal("0.01")
    )

    guide_subtotal = Decimal("0.00")
    guide_daily_rate = Decimal("0.00")
    if guide_id is not None:
        guide_res = await session.execute(
            select(LocalGuide).where(LocalGuide.id == guide_id)
        )
        guide_obj = guide_res.scalar_one()
        guide_daily_rate = Decimal(str(guide_obj.daily_rate))
        guide_subtotal = (guide_daily_rate * guide_duration_days).quantize(
            Decimal("0.01")
        )

    policy = RegionalPolicyManager.get_policy(region_code)
    totals = RegionalPolicyManager.calculate_totals(
        room_subtotal, guide_subtotal, region_code=region_code
    )

    reservation = Reservation(
        id=uuid.uuid4(),
        reservation_code=f"OTA-E2E-{uuid.uuid4().hex[:6].upper()}",
        user_id=user_id,
        property_id=property_id,
        booking_type=booking_type,
        status=status,
        payment_status=payment_status,
        idempotency_key=idempotency_key,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        total_nights=total_nights,
        guest_count=guest_count,
        room_subtotal=totals["room_subtotal"],
        guide_subtotal=totals["guide_subtotal"],
        platform_fee=totals["platform_fee"],
        tax_amount=totals["tax_amount"],
        total_amount=totals["total_amount"],
        currency=policy.currency,
        special_requests=special_requests,
    )
    session.add(reservation)
    await session.flush()

    session.add(
        RoomBookingItem(
            id=uuid.uuid4(),
            reservation_id=reservation.id,
            room_type_id=room_type_id,
            rooms_count=rooms_count,
            price_per_night=price_per_night,
            total_price=room_subtotal,
        )
    )

    if guide_id is not None:
        session.add(
            GuideBookingItem(
                id=uuid.uuid4(),
                reservation_id=reservation.id,
                guide_id=guide_id,
                service_date=guide_service_date or check_in_date,
                duration_days=guide_duration_days,
                daily_rate=guide_daily_rate,
                total_guide_fee=guide_subtotal,
                special_requirements=special_requirements,
            )
        )

    if commit:
        await session.commit()
        await session.refresh(reservation)
    else:
        await session.flush()
    return reservation


async def create_test_review(
    session: AsyncSession,
    *,
    reservation_id: uuid.UUID,
    user_id: uuid.UUID,
    target_type: ReviewTargetType = ReviewTargetType.PROPERTY,
    property_id: Optional[uuid.UUID] = None,
    guide_id: Optional[uuid.UUID] = None,
    rating: int = 5,
    comment: Optional[str] = "Great experience during E2E test.",
    commit: bool = True,
) -> Review:
    review = Review(
        id=uuid.uuid4(),
        reservation_id=reservation_id,
        user_id=user_id,
        target_type=target_type,
        property_id=property_id,
        guide_id=guide_id,
        rating=rating,
        comment=comment,
    )
    session.add(review)
    if commit:
        await session.commit()
        await session.refresh(review)
    else:
        await session.flush()
    return review


# ---------------------------------------------------------------------------
# 8. Web Portal Static Inspection Helpers (Stdlib html.parser, Zero Node/BS4)
# ---------------------------------------------------------------------------
class PortalHTMLInspector(HTMLParser):
    """Stdlib HTML parser extracting DOM IDs, inline/external scripts, links, and form inputs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.ids: Set[str] = set()
        self.inline_scripts: List[str] = []
        self.external_scripts: List[str] = []
        self.links: List[str] = []
        self.inputs: List[Dict[str, Optional[str]]] = []
        self.forms: List[Dict[str, Optional[str]]] = []
        self._in_script = False
        self._script_chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        elem_id = attr_map.get("id")
        if elem_id:
            self.ids.add(elem_id)

        tag_lower = tag.lower()
        if tag_lower == "script":
            src = attr_map.get("src")
            if src:
                self.external_scripts.append(src)
            else:
                self._in_script = True
                self._script_chunks = []
        elif tag_lower == "a" and attr_map.get("href"):
            self.links.append(attr_map["href"] or "")
        elif tag_lower == "input":
            self.inputs.append(attr_map)
        elif tag_lower == "form":
            self.forms.append(attr_map)

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self.inline_scripts.append("".join(self._script_chunks))
            self._in_script = False
            self._script_chunks = []


def extract_dom_ids(html_text: str) -> Set[str]:
    """Return all DOM element `id` values declared in an HTML document."""
    inspector = PortalHTMLInspector()
    inspector.feed(html_text)
    inspector.close()
    return inspector.ids


def extract_inline_scripts(html_text: str) -> List[str]:
    """Return all inline `<script>` body strings from an HTML document."""
    inspector = PortalHTMLInspector()
    inspector.feed(html_text)
    inspector.close()
    return inspector.inline_scripts


def read_portal_file(relative_path: str) -> str:
    """Read a UTF-8 file relative to `web_portal/`."""
    target = WEB_PORTAL_DIR / relative_path
    assert target.exists(), f"Missing web_portal file: {target}"
    return target.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def web_portal_dir() -> Path:
    """Return the verified `web_portal/` directory path."""
    assert WEB_PORTAL_DIR.is_dir(), f"web_portal directory missing: {WEB_PORTAL_DIR}"
    return WEB_PORTAL_DIR
