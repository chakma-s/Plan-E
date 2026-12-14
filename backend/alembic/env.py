import asyncio
from collections import deque
import socket
import sys
from logging.config import fileConfig
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from alembic import context


def _loopback_socketpair_works(timeout: float = 0.05) -> bool:
    if sys.platform != "win32":
        return True
    listener = client_sock = server_sock = None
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


if sys.platform == "win32" and not _loopback_socketpair_works():
    import _overlapped

    class _DummyWakeupSocket:
        def fileno(self) -> int:
            return -1

    class _SandboxProactorEventLoop(asyncio.windows_events.ProactorEventLoop):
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

from app.core.config import Settings, settings
from app.models.base import Base
# Import all model modules so Base.metadata is fully populated
import app.models.user
import app.models.property
import app.models.room
import app.models.guide
import app.models.booking
import app.models.review

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata

# Override sqlalchemy.url from application settings (normalized + ConfigParser % escaped)
normalized_db_url = Settings.normalize_database_url(settings.DATABASE_URL)
config.set_main_option("sqlalchemy.url", normalized_db_url.replace("%", "%%"))


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well. By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
