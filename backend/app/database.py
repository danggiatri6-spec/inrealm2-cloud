"""SQLAlchemy engine and session helpers."""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import (
    APP_ENV,
    DATABASE_URL,
    DB_MAX_OVERFLOW,
    DB_POOL_RECYCLE,
    DB_POOL_SIZE,
    DB_POOL_TIMEOUT,
)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite:") else {}
engine_options = {
    "connect_args": connect_args,
    "pool_pre_ping": True,
    "echo": False,
}
# SQLite keeps its dialect-specific pool defaults. PostgreSQL uses explicit,
# per-process limits so operators can budget aggregate connections across workers.
if DATABASE_URL.startswith("postgresql"):
    engine_options.update(
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_MAX_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT,
        pool_recycle=DB_POOL_RECYCLE,
    )
engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables automatically only for development and tests.

    Production schema changes are applied explicitly with Alembic during deployment,
    before the new application version is started.
    """
    from . import models  # noqa: F401

    if APP_ENV != "production":
        Base.metadata.create_all(bind=engine)
