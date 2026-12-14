from typing import AsyncGenerator
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config import Settings, settings

# Determine pool type based on DB dialect (NullPool for SQLite, QueuePool for Postgres)
database_url = Settings.normalize_database_url(settings.DATABASE_URL)
is_sqlite = database_url.startswith("sqlite")

engine_kwargs = {
    "echo": False,
    "future": True,
}

if not is_sqlite:
    engine_kwargs.update({
        "pool_size": settings.ASYNC_POOL_SIZE,
        "max_overflow": settings.ASYNC_MAX_OVERFLOW,
        "pool_pre_ping": True,
    })
else:
    engine_kwargs.update({
        "poolclass": NullPool,
    })

engine = create_async_engine(database_url, **engine_kwargs)

if is_sqlite:
    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


def escape_like_pattern(raw: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters ('\\', '%', '_') safely."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for obtaining an async database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
