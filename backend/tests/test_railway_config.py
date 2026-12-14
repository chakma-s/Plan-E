"""Tests for Railway/Docker deployment config, DB URL normalization, CORS, lifespan, and /health."""

from __future__ import annotations

from configparser import ConfigParser
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, settings
from app.core.database import get_db
from app.main import app, lifespan, resolve_cors_config

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


# ---------------------------------------------------------------------------
# 1. DATABASE_URL Normalization & Alembic Escaping
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw_url", "expected_url"),
    [
        (
            "postgres://user:pass@db.railway.internal:5432/railway",
            "postgresql+asyncpg://user:pass@db.railway.internal:5432/railway",
        ),
        (
            "postgresql://user:pass@db.railway.internal:5432/railway",
            "postgresql+asyncpg://user:pass@db.railway.internal:5432/railway",
        ),
        (
            "postgresql+asyncpg://user:pass@db.railway.internal:5432/railway",
            "postgresql+asyncpg://user:pass@db.railway.internal:5432/railway",
        ),
        (
            "sqlite+aiosqlite:///./plane.db",
            "sqlite+aiosqlite:///./plane.db",
        ),
        (
            "sqlite+aiosqlite:///:memory:",
            "sqlite+aiosqlite:///:memory:",
        ),
    ],
)
def test_normalize_database_url_and_settings_validator(raw_url: str, expected_url: str):
    assert Settings.normalize_database_url(raw_url) == expected_url
    cfg = Settings(DATABASE_URL=raw_url)
    assert cfg.DATABASE_URL == expected_url


def test_database_url_env_var_normalization(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://rail:pw@host:5432/appdb")
    cfg = Settings()
    assert cfg.DATABASE_URL == "postgresql+asyncpg://rail:pw@host:5432/appdb"


def test_database_module_normalizes_postgres_url_into_async_engine():
    code = (
        "import sys; sys.path.insert(0, r'" + str(BACKEND_DIR) + "'); "
        "from app.core.database import engine; "
        "print(engine.url.drivername)"
    )
    env = os.environ.copy()
    env["ENVIRONMENT"] = "testing"
    env["DATABASE_URL"] = "postgres://rail:secret@localhost:5432/plane_db"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "postgresql+asyncpg"


def test_alembic_env_normalizes_and_escapes_percent_for_configparser():
    alembic_env_text = (BACKEND_DIR / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "Settings.normalize_database_url" in alembic_env_text
    assert '.replace("%", "%%")' in alembic_env_text

    # Simulate Alembic's ConfigParser set_main_option / get_main_option behavior with %40 in password
    raw_url = "postgres://user:p%40ss@db.railway.internal:5432/railway"
    normalized = Settings.normalize_database_url(raw_url)
    escaped = normalized.replace("%", "%%")

    parser = ConfigParser()
    parser.read(BACKEND_DIR / "alembic.ini", encoding="utf-8")
    parser.set("alembic", "sqlalchemy.url", escaped)
    assert parser.get("alembic", "sqlalchemy.url") == (
        "postgresql+asyncpg://user:p%40ss@db.railway.internal:5432/railway"
    )


# ---------------------------------------------------------------------------
# 2. CORS Parsing, Defaults & Production Wildcard Guard
# ---------------------------------------------------------------------------
def test_cors_origins_parsing_and_default_has_no_wildcard(monkeypatch: pytest.MonkeyPatch):
    default_cfg = Settings(_env_file=None)
    assert "*" not in default_cfg.BACKEND_CORS_ORIGINS

    assert Settings(
        BACKEND_CORS_ORIGINS='["https://app.plane.travel", "https://admin.plane.travel"]'
    ).BACKEND_CORS_ORIGINS == ["https://app.plane.travel", "https://admin.plane.travel"]

    assert Settings(
        BACKEND_CORS_ORIGINS="https://a.com, https://b.com , "
    ).BACKEND_CORS_ORIGINS == ["https://a.com", "https://b.com"]

    assert Settings(BACKEND_CORS_ORIGINS="").BACKEND_CORS_ORIGINS == []
    assert Settings(BACKEND_CORS_ORIGINS=["https://only.com"]).BACKEND_CORS_ORIGINS == [
        "https://only.com"
    ]

    monkeypatch.setenv("BACKEND_CORS_ORIGINS", "https://env1.com, https://env2.com")
    assert Settings().BACKEND_CORS_ORIGINS == ["https://env1.com", "https://env2.com"]

    prod_wc = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="a" * 32,
        BACKEND_CORS_ORIGINS="https://app.plane.travel, *",
    )
    prod_wc.validate_production_security()
    assert prod_wc.BACKEND_CORS_ORIGINS == ["https://app.plane.travel"]


def test_resolve_cors_config_never_pairs_wildcard_with_credentials_in_production():
    origins, allow_creds = resolve_cors_config(
        "production", ["https://plane.travel", "*"]
    )
    assert origins == ["https://plane.travel"]
    assert allow_creds is True
    assert "*" not in origins

    origins_only_star, creds_only_star = resolve_cors_config("production", ["*"])
    assert origins_only_star == []
    assert creds_only_star is False

    origins_empty, creds_empty = resolve_cors_config("production", [])
    assert origins_empty == []
    assert creds_empty is False

    dev_origins, dev_creds = resolve_cors_config("development", ["http://localhost"])
    assert dev_origins == ["http://localhost"]
    assert dev_creds is True

    dev_star, dev_star_creds = resolve_cors_config("development", ["*"])
    assert dev_star == []
    assert dev_star_creds is False


# ---------------------------------------------------------------------------
# 3. New Payment, S3/R2 & Startup Seeding Settings Defaults
# ---------------------------------------------------------------------------
def test_new_payment_s3_and_seeding_settings_defaults():
    cfg = Settings(_env_file=None)
    assert cfg.PAYMENT_PROVIDER == "mock"
    assert cfg.STRIPE_SECRET_KEY is None
    assert cfg.STRIPE_WEBHOOK_SECRET is None
    assert cfg.SSLCOMMERZ_STORE_ID is None
    assert cfg.SSLCOMMERZ_STORE_PASSWD is None
    assert cfg.SSLCOMMERZ_SANDBOX is True
    assert cfg.S3_BUCKET is None
    assert cfg.S3_ENDPOINT_URL is None
    assert cfg.S3_ACCESS_KEY_ID is None
    assert cfg.S3_SECRET_ACCESS_KEY is None
    assert cfg.AUTO_SEED_DEMO_DATA is False


# ---------------------------------------------------------------------------
# 4. Production SECRET_KEY Fail-Fast Subprocess Check
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_secret",
    [
        "super-secret-dev-key-change-in-production",
        "super-secret-jwt-key-for-plane-ota-development-change-in-prod",
        "too-short",
        "",
    ],
)
def test_production_import_fails_fast_on_weak_secret_key(bad_secret: str):
    code = (
        "import sys; sys.path.insert(0, r'" + str(BACKEND_DIR) + "'); "
        "import app.core.config"
    )
    env = os.environ.copy()
    env["ENVIRONMENT"] = "production"
    env["SECRET_KEY"] = bad_secret
    env["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "ValueError" in proc.stderr


def test_production_import_succeeds_with_strong_secret_key():
    code = (
        "import sys; sys.path.insert(0, r'" + str(BACKEND_DIR) + "'); "
        "from app.core.config import settings; "
        "print(settings.ENVIRONMENT)"
    )
    env = os.environ.copy()
    env["ENVIRONMENT"] = "production"
    env["SECRET_KEY"] = "prod-strong-unique-signing-secret-key-at-least-32-chars"
    env["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "production"


# ---------------------------------------------------------------------------
# 5. Lifespan Production Seeding Suppression & AUTO_SEED_DEMO_DATA Behavior
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_lifespan_suppresses_ddl_and_seeding_in_production_by_default(
    monkeypatch: pytest.MonkeyPatch,
):
    import app.main as main_mod

    monkeypatch.setattr(main_mod.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(main_mod.settings, "AUTO_SEED_DEMO_DATA", False)

    init_mock = AsyncMock()
    seed_mock = AsyncMock()
    monkeypatch.setattr(main_mod, "init_db", init_mock)
    monkeypatch.setattr(main_mod, "seed_500_user_ecosystem", seed_mock)

    class _FailIfUsedEngine:
        def begin(self):
            raise AssertionError("engine.begin() must NOT run in production without AUTO_SEED_DEMO_DATA")

    monkeypatch.setattr(main_mod, "engine", _FailIfUsedEngine())

    async with lifespan(app):
        pass

    init_mock.assert_not_awaited()
    seed_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_lifespan_suppresses_demo_seeding_in_production_even_when_auto_seed_enabled(
    monkeypatch: pytest.MonkeyPatch,
):
    import app.main as main_mod

    iso_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    iso_session_factory = async_sessionmaker(
        bind=iso_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    monkeypatch.setattr(main_mod.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(main_mod.settings, "AUTO_SEED_DEMO_DATA", True)
    monkeypatch.setattr(main_mod, "engine", iso_engine)
    monkeypatch.setattr(main_mod, "AsyncSessionLocal", iso_session_factory)

    init_mock = AsyncMock()
    seed_mock = AsyncMock()
    monkeypatch.setattr(main_mod, "init_db", init_mock)
    monkeypatch.setattr(main_mod, "seed_500_user_ecosystem", seed_mock)

    try:
        async with lifespan(app):
            pass
        init_mock.assert_not_awaited()
        seed_mock.assert_not_awaited()
    finally:
        await iso_engine.dispose()


@pytest.mark.asyncio
async def test_health_endpoint_returns_200_when_db_connected(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "healthy",
        "database": "connected",
    }
    assert "environment" not in resp.json()


@pytest.mark.asyncio
async def test_health_endpoint_returns_503_when_db_query_fails():
    closed = False

    class _BrokenSession:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("DB connection lost")

    async def broken_get_db():
        nonlocal closed
        try:
            yield _BrokenSession()
        finally:
            closed = True

    app.dependency_overrides[get_db] = broken_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/health")
        assert resp.status_code == 503
        assert resp.json() == {
            "status": "unhealthy",
            "database": "disconnected",
        }
        assert closed is True
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_health_endpoint_returns_503_when_get_db_fails_before_yield():
    async def unreachable_get_db():
        raise ConnectionRefusedError("Postgres unreachable")
        yield  # pragma: no cover

    app.dependency_overrides[get_db] = unreachable_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/health")
        assert resp.status_code == 503
        assert resp.json() == {
            "status": "unhealthy",
            "database": "disconnected",
        }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_portal_routes_return_404_when_portal_files_missing(
    monkeypatch: pytest.MonkeyPatch,
):
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "PORTAL_DIR", REPO_ROOT / "__nonexistent_portal_dir__")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        for route in ("/consumer", "/vendor", "/admin"):
            resp = await ac.get(route)
            assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 7. Static Packaging Validation (Dockerfiles, railway.toml, Compose, Nginx, .env.example)
# ---------------------------------------------------------------------------
def test_root_dockerfile_bundles_backend_and_web_portal_with_dynamic_port():
    dockerfile = REPO_ROOT / "Dockerfile"
    assert dockerfile.is_file()
    text = dockerfile.read_text(encoding="utf-8")

    assert "COPY backend/requirements.txt" in text
    assert "COPY backend/ /app/" in text
    assert "COPY web_portal/ /web_portal/" in text
    assert "libpq5" in text and "curl" in text
    assert "USER appuser" in text
    assert "${PORT:-8000}" in text

    health_line = [ln for ln in text.splitlines() if ln.strip().startswith("CMD [\"sh\"") and "health" in ln]
    cmd_line = [ln for ln in text.splitlines() if ln.strip().startswith("CMD [\"sh\"") and "uvicorn" in ln]
    assert len(health_line) == 1 and "${PORT:-8000}" in health_line[0]
    assert len(cmd_line) == 1 and "${PORT:-8000}" in cmd_line[0]
    assert "--workers ${WEB_CONCURRENCY:-2}" in cmd_line[0]

    # Verify main.py PORTAL_DIR alignment (/app/app/main.py -> parent^3 / "web_portal" == /web_portal)
    main_text = (BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8")
    assert 'BASE_DIR / "web_portal"' in main_text


def test_backend_dockerfile_preserves_compose_context_and_dynamic_port():
    backend_df = BACKEND_DIR / "Dockerfile"
    assert backend_df.is_file()
    text = backend_df.read_text(encoding="utf-8")

    assert "COPY requirements.txt ." in text
    assert "COPY . /app" in text
    assert "${PORT:-8000}" in text
    assert "--workers ${WEB_CONCURRENCY:-2}" in text
    assert '--port", "8000"' not in text


def test_railway_toml_configuration():
    toml_path = REPO_ROOT / "railway.toml"
    assert toml_path.is_file()
    data = tomllib.loads(toml_path.read_text(encoding="utf-8"))

    assert data["build"]["builder"] == "DOCKERFILE"
    assert data["build"]["dockerfilePath"] == "Dockerfile"
    assert (REPO_ROOT / data["build"]["dockerfilePath"]).is_file()
    assert data["deploy"]["healthcheckPath"] == "/health"
    assert data["deploy"]["restartPolicyType"] in ("ON_FAILURE", "ALWAYS")


def test_root_dockerignore_excludes_dev_db_tests_and_mobile_app():
    ignore_path = REPO_ROOT / ".dockerignore"
    assert ignore_path.is_file()
    lines = [
        ln.strip()
        for ln in ignore_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]

    for required in (
        ".git/",
        ".env",
        "mobile_app/",
        ".agents/",
        "*.db",
        "backend/plane.db",
        "*.sqlite",
        "**/__pycache__/",
        ".pytest_cache/",
        "backend/tests/",
    ):
        assert required in lines, f"Missing {required} in .dockerignore"

    assert "backend/" not in lines
    assert "web_portal/" not in lines


def test_nginx_dockerfile_and_conf_and_docker_compose_integrity():
    nginx_df = (REPO_ROOT / "nginx" / "Dockerfile").read_text(encoding="utf-8")
    assert "../web_portal" not in nginx_df
    assert "COPY nginx/nginx.conf /etc/nginx/nginx.conf" in nginx_df
    for target in (
        "web_portal/index.html",
        "web_portal/consumer",
        "web_portal/vendor",
        "web_portal/admin",
        "web_portal/assets",
    ):
        assert target in nginx_df
    assert "wget" in nginx_df and "127.0.0.1" in nginx_df

    nginx_conf = (REPO_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    nginx_routes = (REPO_ROOT / "nginx" / "conf.d" / "routes.conf").read_text(encoding="utf-8")
    nginx_tls = (REPO_ROOT / "nginx" / "nginx.tls.conf").read_text(encoding="utf-8")
    assert "conf.d/security_headers.conf" in nginx_conf
    assert "conf.d/routes.conf" in nginx_conf
    assert "ssl_protocols TLSv1.2 TLSv1.3" in nginx_tls
    assert "location /api/" in nginx_routes
    assert "location /health" in nginx_routes
    assert "location /assets/" in nginx_routes
    for portal in ("/vendor", "/admin", "/consumer"):
        assert f"location {portal}" in nginx_routes

    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ENVIRONMENT=${ENVIRONMENT:-production}" in compose_text
    assert "127.0.0.1:${DB_PORT:-5432}:5432" in compose_text
    assert "127.0.0.1:${API_PORT:-8000}:8000" in compose_text
    assert "./web_portal:/web_portal:ro" in compose_text
    assert "./web_portal:/usr/share/nginx/html:ro" in compose_text
    assert re.search(
        r"web:[\s\S]*?healthcheck:[\s\S]*?wget[\s\S]*?127\.0\.0\.1", compose_text
    )
    assert "curl" not in compose_text.split("web:", 1)[1]
    assert "02_seed.sql" not in compose_text

    dev_compose = (REPO_ROOT / "docker-compose.dev.yml").read_text(encoding="utf-8")
    assert "02_seed.sql" in dev_compose

    entrypoint = (REPO_ROOT / "backend" / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert "alembic upgrade head" in entrypoint

    deploy_sh = (REPO_ROOT / "deploy.sh").read_text(encoding="utf-8")
    assert "REPLACE_WITH_" in deploy_sh


def test_env_example_documents_bdt_and_all_m1_settings():
    env_example = REPO_ROOT / ".env.example"
    assert env_example.is_file()
    text = env_example.read_text(encoding="utf-8")

    assert "DEFAULT_CURRENCY=BDT" in text
    assert "DEFAULT_CURRENCY=USD" not in text
    assert "ENVIRONMENT=development" in text

    for var_name in (
        "SECRET_KEY",
        "DATABASE_URL",
        "BACKEND_CORS_ORIGINS",
        "AUTO_SEED_DEMO_DATA",
        "PAYMENT_PROVIDER",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "SSLCOMMERZ_STORE_ID",
        "SSLCOMMERZ_STORE_PASSWD",
        "SSLCOMMERZ_SANDBOX",
        "S3_BUCKET",
        "S3_ENDPOINT_URL",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
    ):
        assert var_name in text, f"Missing {var_name} in .env.example"
