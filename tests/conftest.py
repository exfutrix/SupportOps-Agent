"""Shared fixtures: in-memory SQLite session for offline unit tests."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from supportops.db import Base
from supportops.models import AuditLog, Customer, Order, Ticket  # noqa: F401
from supportops.seed import seed_demo_data


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def session(engine) -> Session:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with factory() as sess:
        yield sess


@pytest.fixture()
def seeded_session(session: Session) -> Session:
    seed_demo_data(session)
    session.commit()
    return session
