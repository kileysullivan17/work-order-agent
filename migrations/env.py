"""Alembic environment: where the migrations find the database and the models."""

from alembic import context

from work_order_agent.db import make_engine
from work_order_agent.models import Base
from work_order_agent.settings import get_settings

target_metadata = Base.metadata


def run() -> None:
    # The tests pass their own URL; otherwise use the service's DATABASE_URL.
    url = context.config.attributes.get("url") or get_settings().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; put it in .env")
    engine = make_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
