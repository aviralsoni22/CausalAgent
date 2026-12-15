"""Alembic entry point: run the migrations against the app's own database.

The URL comes from app.core.config, so there is one source for it. Migrations are
written by hand as SQL (the project has no ORM models to compare against).
"""
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.core import config

with create_engine(config.database_url(), poolclass=NullPool).connect() as conn:
    context.configure(connection=conn)
    with context.begin_transaction():
        # Two runs at once (the migrate container and the seed script) take turns.
        context.execute("SELECT pg_advisory_xact_lock(20261215)")
        context.run_migrations()
