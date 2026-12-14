import asyncio
import inspect
import logging
import os
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func, text
from sqlalchemy.exc import SQLAlchemyError

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import engine, AsyncSessionLocal, get_db
from app.models.base import Base
from app.models.property import Property
from app.seed_data import init_db
from app.seed_500_users import seed_500_user_ecosystem
from app.api.v1.api import api_router
from app.services.booking_service import BookingService
from app.services.notification_service import NotificationService
from app.core.regional_policy import RegionalPolicyManager

# Path to Web Portal static UI assets
BASE_DIR = Path(__file__).resolve().parent.parent.parent
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
PORTAL_DIR = (
    BASE_DIR / "web_portal"
    if (BASE_DIR / "web_portal").exists()
    else _BACKEND_ROOT / "web_portal"
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application startup lifecycle:
    In non-production (or when AUTO_SEED_DEMO_DATA=True), ensures tables exist and seeds demo data.
    In production by default, Alembic owns schema migrations and demo seeding is suppressed.
    Configures notification providers and starts the background reservation hold-expiry loop.
    """
    env_normalized = (settings.ENVIRONMENT or "").strip().lower()
    is_production = env_normalized == "production"

    NotificationService.configure_from_settings(settings)
    if (
        is_production
        and not getattr(settings, "SMTP_HOST", None)
        and not getattr(settings, "ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD", False)
    ):
        logging.getLogger("plane.notifications").warning(
            "PRODUCTION ALERT: ConsoleNotificationProvider is active because SMTP_HOST is not configured."
        )

    local_envs = {"development", "local", "testing"}
    if env_normalized in local_envs and (settings.AUTO_SEED_DEMO_DATA or env_normalized == "development"):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with AsyncSessionLocal() as session:
            # Check if database is already populated
            res = await session.execute(select(func.count(Property.id)))
            count = res.scalar() or 0
            if count == 0:
                print("📦 Initializing database with seed data & 500-user ecosystem...")
                await init_db(session)
                await seed_500_user_ecosystem(session)
                print("✅ Database successfully seeded and ready!")

    if env_normalized != "testing":
        try:
            async with AsyncSessionLocal() as policy_session:
                await RegionalPolicyManager.load_persisted_region(db=policy_session)
        except Exception as exc:
            logging.getLogger("plane.compliance").debug("Skipping startup regional policy load: %s", exc)

    hold_expiry_task: asyncio.Task | None = None
    if env_normalized != "testing":
        async def _hold_expiry_loop() -> None:
            interval = max(1, int(getattr(settings, "HOLD_EXPIRY_SWEEP_INTERVAL_SECONDS", 60) or 60))
            while True:
                await asyncio.sleep(interval)
                try:
                    async with AsyncSessionLocal() as db_session:
                        if hasattr(BookingService, "expire_stale_pending_reservations"):
                            expired_count = await BookingService.expire_stale_pending_reservations(db_session)
                            if expired_count:
                                logging.getLogger("plane.booking").info(
                                    "Expired %s stale pending reservation hold(s).",
                                    expired_count,
                                )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logging.getLogger("plane.booking").warning(
                        "Hold expiry sweep error: %s", exc
                    )

        hold_expiry_task = asyncio.create_task(_hold_expiry_loop())

    try:
        yield
    finally:
        if hold_expiry_task is not None:
            hold_expiry_task.cancel()
            try:
                await hold_expiry_task
            except asyncio.CancelledError:
                pass


_is_prod_runtime = (settings.ENVIRONMENT or "").strip().lower() == "production"
_disable_docs = _is_prod_runtime and getattr(settings, "DISABLE_DOCS_IN_PROD", True)

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=None if _disable_docs else f"{settings.API_V1_STR}/openapi.json",
    docs_url=None if _disable_docs else f"{settings.API_V1_STR}/docs",
    redoc_url=None if _disable_docs else f"{settings.API_V1_STR}/redoc",
    lifespan=lifespan,
    description="""
    ## High-Performance OTA Travel Ecosystem Backend
    
    ### Architecture Highlights:
    * **Dual-Path User Journey:** Strict UI/UX and query pipeline separation between **Hotels** (Fast, transactional short stays) and **Resorts** (Immersive vacation planning).
    * **Local Guide Bundling:** First-class feature for Resort bookings to bundle certified local tour guides with identity, rates, languages, and calendar exclusivity.
    * **Vendor Allocation Model:** Fixed room allocations with atomic row-level concurrency locking (`SELECT FOR UPDATE`) to prevent overbooking with zero external dependency latency.
    * **Mapbox Spatial Indexing:** Optimized bounding-box queries for interactive vector map rendering.
    """,
)

def resolve_cors_config(environment: str, configured_origins: list[str]) -> tuple[list[str], bool]:
    """Enforce explicit CORS allowlist in every environment; never allow '*' or 'null' with credentials."""
    safe_origins = [
        origin.strip()
        for origin in configured_origins
        if origin and origin.strip() not in ("*", "null")
    ]
    return safe_origins, bool(safe_origins)


# CORS Configuration
_cors_origins, _cors_credentials = resolve_cors_config(
    settings.ENVIRONMENT, settings.BACKEND_CORS_ORIGINS
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global Anti-Scraping & Rate Limiting Middleware
from app.core.rate_limit import RateLimitMiddleware
_effective_auth_limit = min(settings.AUTH_RATE_LIMIT_PER_MINUTE, settings.RATE_LIMIT_PER_MINUTE)
app.add_middleware(
    RateLimitMiddleware,
    requests_per_minute=settings.RATE_LIMIT_PER_MINUTE,
    auth_requests_per_minute=_effective_auth_limit,
    trust_proxy_headers=settings.TRUST_PROXY_HEADERS,
    trusted_proxy_ips=settings.TRUSTED_PROXY_IPS,
    redis_url=settings.REDIS_URL,
)


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError):
    logging.getLogger("plane.db").error(f"Database error on {request.url.path}: {type(exc).__name__}")
    return JSONResponse(
        status_code=500,
        content={"status": "error", "detail": "An internal database error occurred."},
    )


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Inject production hardening security headers into every response."""
    response = await call_next(request)
    path = request.url.path
    is_docs_path = path.startswith(f"{settings.API_V1_STR}/docs") or path.startswith(f"{settings.API_V1_STR}/redoc")
    is_asset_path = path.startswith("/assets")

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-XSS-Protection"] = "0"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if not is_asset_path:
        response.headers.setdefault("Cache-Control", "no-store")

    if is_docs_path:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; "
            "frame-ancestors 'self'; base-uri 'self'; object-src 'none'"
        )
    else:
        connect_sources = (
            "'self' https://*.basemaps.cartocdn.com"
            if _is_prod_runtime
            else "'self' http://127.0.0.1:8000 http://localhost:8000 https://*.basemaps.cartocdn.com"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "font-src 'self'; "
            "img-src 'self' data: blob: https://images.unsplash.com https://*.basemaps.cartocdn.com https://tile.openstreetmap.org https://a.tile.openstreetmap.org https://b.tile.openstreetmap.org https://c.tile.openstreetmap.org; "
            f"connect-src {connect_sources}; "
            "frame-ancestors 'self'; base-uri 'self'; object-src 'none'"
        )
    if (settings.ENVIRONMENT or "").strip().lower() == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# Include API Router
app.include_router(api_router, prefix=settings.API_V1_STR)

# Mount Canonical Brand & Static Assets only (no redundant /static shadow route for portals)
if PORTAL_DIR.exists():
    assets_dir = PORTAL_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")



# -----------------------------------------------------------------------------
# Direct Browser UI Routes (Zero-Config Immediate Preview)
# -----------------------------------------------------------------------------
@app.get("/", tags=["Web Interfaces"])
async def root_launchpad():
    """Master Ecosystem Hub & Launchpad."""
    index_path = PORTAL_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"service": settings.PROJECT_NAME, "version": settings.VERSION, "docs": f"{settings.API_V1_STR}/docs"}


@app.get("/consumer", tags=["Web Interfaces"])
async def traveler_app():
    """Traveler Experience Web App Simulator (Hotels, Resorts & Guide Bundles)."""
    p = PORTAL_DIR / "consumer" / "index.html"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Portal not found")
    return FileResponse(str(p))


@app.get("/vendor", tags=["Web Interfaces"])
async def vendor_portal():
    """Vendor Management Portal (Allocation Matrix & Guide Roster)."""
    p = PORTAL_DIR / "vendor" / "index.html"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Portal not found")
    return FileResponse(str(p))


@app.get("/admin", tags=["Web Interfaces"])
async def admin_dashboard():
    """Internal Admin Operations Dashboard (Telemetry & Guide Vetting)."""
    p = PORTAL_DIR / "admin" / "index.html"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Portal not found")
    return FileResponse(str(p))


@app.get("/health", tags=["Health & Status"])
async def health_check():
    provider = app.dependency_overrides.get(get_db, get_db)
    resource = None
    is_agen = False
    try:
        resource = provider()
        is_agen = inspect.isasyncgen(resource)
        if is_agen:
            db = await anext(resource)
        elif inspect.isawaitable(resource):
            db = await resource
        else:
            db = resource
        await db.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "database": "connected",
        }
    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "disconnected",
            },
        )
    finally:
        if is_agen and resource is not None:
            await resource.aclose()
