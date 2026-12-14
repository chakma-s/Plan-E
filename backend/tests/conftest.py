import asyncio
from collections import deque
import hashlib
import os
import socket
import sys
from pathlib import Path
from typing import AsyncGenerator

# Add backend directory to sys.path before any `app.*` import
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PLANE_DB_PATH = BACKEND_DIR / "plane.db"

# Pre-import isolation guard: fail immediately if any `app.*` module was imported
# before this conftest could force isolated testing environment settings.
for _guarded_mod in ("app.core.config", "app.core.database", "app.main"):
    if _guarded_mod in sys.modules:
        raise RuntimeError(
            f"{_guarded_mod} was imported before tests/conftest.py could isolate DATABASE_URL"
        )

# Force isolated testing configuration BEFORE importing `app.*`
_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ["DATABASE_URL"] = _TEST_DB_URL
os.environ["ENVIRONMENT"] = "testing"
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "10000")
os.environ.setdefault("AUTH_RATE_LIMIT_PER_MINUTE", "10000")


def _loopback_socketpair_works(timeout: float = 0.05) -> bool:
    """Probe whether 127.0.0.1 loopback TCP socketpair works within `timeout` seconds."""
    if sys.platform != "win32":
        return True

    listener = None
    client_sock = None
    server_sock = None
    try:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(timeout)
        addr = listener.getsockname()

        client_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client_sock.settimeout(timeout)
        client_sock.connect(addr)
        server_sock, _ = listener.accept()
        return True
    except OSError:
        return False
    finally:
        for sock in (server_sock, client_sock, listener):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


# Conditional Windows sandbox asyncio policy:
# ONLY activate when running on win32 AND loopback socketpair is blocked (e.g. sandboxed tool env).
# On unsandboxed Windows, Linux, Docker, and CI, standard asyncio remains completely untouched.
if sys.platform == "win32" and not _loopback_socketpair_works():
    import _overlapped

    class _DummyWakeupSocket:
        def fileno(self) -> int:
            return -1

    class _SandboxProactorEventLoop(asyncio.windows_events.ProactorEventLoop):
        """ProactorEventLoop variant using IOCP PostQueuedCompletionStatus instead of socketpair."""

        def _make_self_pipe(self) -> None:
            self._ssock = None
            self._csock = _DummyWakeupSocket()
            self._wakeup_ovs = deque(maxlen=256)

        def _close_self_pipe(self) -> None:
            self._ssock = None
            self._csock = None
            if hasattr(self, "_wakeup_ovs"):
                self._wakeup_ovs.clear()

        def _loop_self_reading(self, f=None) -> None:
            return

        def _write_to_self(self) -> None:
            proactor = getattr(self, "_proactor", None)
            if proactor is None or self.is_closed():
                return
            iocp = getattr(proactor, "_iocp", None)
            if iocp is None:
                return
            try:
                ov = _overlapped.Overlapped(0)
                self._wakeup_ovs.append(ov)
                _overlapped.PostQueuedCompletionStatus(iocp, 0, 0, ov.address)
            except OSError:
                pass

        def close(self) -> None:
            try:
                super().close()
            finally:
                if hasattr(self, "_wakeup_ovs"):
                    self._wakeup_ovs.clear()

    class _SandboxProactorEventLoopPolicy(asyncio.DefaultEventLoopPolicy):
        def new_event_loop(self) -> asyncio.AbstractEventLoop:
            return _SandboxProactorEventLoop()

    asyncio.set_event_loop_policy(_SandboxProactorEventLoopPolicy())


import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import engine as app_engine, get_db
from app.main import app
from app.models.base import Base
from app.seed_data import init_db

# Post-import isolation assertions
assert "plane.db" not in settings.DATABASE_URL.lower(), (
    f"DB isolation failure: settings.DATABASE_URL points to plane.db ({settings.DATABASE_URL})"
)
assert "plane.db" not in str(app_engine.url).lower(), (
    f"DB isolation failure: app_engine.url points to plane.db ({app_engine.url})"
)


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


@pytest.fixture(scope="session", autouse=True)
def guard_plane_db_isolation():
    """Verify app engine never targets plane.db and plane.db bytes stay unaltered."""
    assert "plane.db" not in settings.DATABASE_URL.lower()
    assert "plane.db" not in str(app_engine.url).lower()

    before_snapshot = None
    if PLANE_DB_PATH.exists():
        before_snapshot = (PLANE_DB_PATH.stat().st_size, _compute_sha256(PLANE_DB_PATH))

    yield

    assert "plane.db" not in str(app_engine.url).lower()
    if before_snapshot is not None:
        assert PLANE_DB_PATH.exists(), "backend/plane.db was deleted during test session!"
        after_snapshot = (PLANE_DB_PATH.stat().st_size, _compute_sha256(PLANE_DB_PATH))
        assert after_snapshot == before_snapshot, (
            f"backend/plane.db was modified during test session: {before_snapshot} -> {after_snapshot}"
        )


@pytest_asyncio.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Per-function isolated DB engine (in-memory SQLite or CI PostgreSQL MVCC target)."""
    is_sqlite_mem = _TEST_DB_URL.startswith("sqlite")
    engine_kwargs = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool} if is_sqlite_mem else {}
    engine = create_async_engine(_TEST_DB_URL, **engine_kwargs)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            await init_db(session)
            yield session

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """ASGI test client overriding `get_db` with the per-function isolated `db_session`."""
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
