"""Alembic runner: hand-written migrations only — no models, no autogenerate.

Two ways in, the same two the API's SQLStore has. A plain `VERITAS_SQL_DSN`
covers compose and CI; `VERITAS_SQL_INSTANCE` goes through the Cloud SQL Python
Connector, which is the only way to reach a deployed instance at all — they set
`connector_enforcement = REQUIRED`, so a direct DSN cannot connect no matter
what network it comes from. That is also why the deploy needs no proxy binary:
the connector is already in the API image alembic runs from.

Unlike the API, this authenticates with a password. Migrations run as the role
that owns the tables, so that the grants in scripts/RUNBOOK-g0-cutover.md keep
applying to every table a later migration creates.
"""

import os

from alembic import context
from sqlalchemy import create_engine

instance = os.environ.get("VERITAS_SQL_INSTANCE")
dsn = os.environ.get("VERITAS_SQL_DSN")

if instance:
    from google.cloud.sql.connector import Connector

    password = os.environ.get("VERITAS_SQL_PASSWORD") or None
    connector = Connector()
    engine = create_engine("postgresql+pg8000://", creator=lambda: connector.connect(
        instance, "pg8000",
        user=os.environ["VERITAS_SQL_USER"],
        db=os.environ["VERITAS_SQL_DB"],
        password=password,
        enable_iam_auth=password is None,
    ))
elif dsn:
    engine = create_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1))
else:
    raise SystemExit("set VERITAS_SQL_DSN, or VERITAS_SQL_INSTANCE with _DB/_USER")

with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
