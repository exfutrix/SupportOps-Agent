"""Database engine helpers: MySQL in prod, SQLite memory in tests."""

from __future__ import annotations

import os
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def get_database_url() -> str:
    return os.environ.get("DATABASE_URL", "sqlite:///:memory:")


def create_db_engine(url: str | None = None, **kwargs) -> Engine:
    db_url = url or get_database_url()
    if db_url.startswith("sqlite"):
        kwargs.setdefault("connect_args", {"check_same_thread": False})
    return create_engine(db_url, **kwargs)


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_session(engine: Engine) -> Generator[Session, None, None]:
    factory = session_factory(engine)
    with factory() as session:
        yield session
