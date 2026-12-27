import asyncio
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from shared.config import get_settings


class Base(DeclarativeBase):
    pass


class AsyncSqliteSession:
    """Lightweight async-compatible wrapper around SQLAlchemy sync Session for SQLite."""

    def __init__(self, session: Session):
        self._session = session

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self._session.rollback()
        self._session.close()

    def add(self, instance):
        self._session.add(instance)

    def add_all(self, instances):
        self._session.add_all(instances)

    async def get(self, entity, ident):
        return self._session.get(entity, ident)

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    async def close(self):
        self._session.close()


class _SqliteSessionFactory:
    def __init__(self, sync_factory: sessionmaker[Session]):
        self._sync_factory = sync_factory

    def __call__(self) -> AsyncSqliteSession:
        return AsyncSqliteSession(self._sync_factory())


class _SqliteEngineWrapper:
    def __init__(self, sync_engine):
        self._sync_engine = sync_engine

    async def dispose(self):
        self._sync_engine.dispose()


_engine = None
_session_factory = None


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def get_engine():
    global _engine
    if _engine is None:
        settings = get_settings()
        if _is_sqlite(settings.database_url):
            sync_url = settings.database_url.replace("sqlite+aiosqlite://", "sqlite://")
            connect_args = {"check_same_thread": False}
            kwargs = {"connect_args": connect_args, "echo": False, "future": True}
            if ":memory:" in sync_url:
                kwargs["poolclass"] = StaticPool
            _engine = _SqliteEngineWrapper(create_engine(sync_url, **kwargs))
        else:
            _engine = create_async_engine(settings.database_url, echo=False, future=True)
    return _engine


def get_session_factory():
    global _session_factory
    if _session_factory is None:
        settings = get_settings()
        engine = get_engine()
        if _is_sqlite(settings.database_url):
            sync_factory = sessionmaker(
                bind=engine._sync_engine,
                class_=Session,
                expire_on_commit=False,
            )
            _session_factory = _SqliteSessionFactory(sync_factory)
        else:
            _session_factory = async_sessionmaker(
                bind=engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
    return _session_factory


async def get_db():
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def init_db():
    from shared import models  # noqa: F401

    settings = get_settings()
    engine = get_engine()
    if _is_sqlite(settings.database_url):
        Base.metadata.create_all(bind=engine._sync_engine)
    else:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
