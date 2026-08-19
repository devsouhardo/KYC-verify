"""Alembic runner: DSN from VERITAS_SQL_DSN (same env the API's SQLStore
reads), hand-written migrations only — no models, no autogenerate."""

import os

from alembic import context
from sqlalchemy import create_engine

dsn = os.environ.get("VERITAS_SQL_DSN")
if not dsn:
    raise SystemExit("VERITAS_SQL_DSN is not set")

engine = create_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1))
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
