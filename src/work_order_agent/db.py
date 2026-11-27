"""The Postgres connection: one engine for the service, one session for each request."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def sqlalchemy_url(url: str) -> str:
    """Neon and Cloud Run hand out postgresql:// URLs; SQLAlchemy needs the driver named."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def make_engine(url: str) -> Engine:
    # pool_pre_ping: Neon closes idle connections, so check one before using it.
    return create_engine(sqlalchemy_url(url), pool_pre_ping=True)


def make_sessions(url: str) -> sessionmaker[Session]:
    return sessionmaker(make_engine(url), expire_on_commit=False)
