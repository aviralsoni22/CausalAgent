"""Migrations: a new database and one from before migrations end up the same.

Runs against a throwaway database on the same Postgres server.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core import config

_DB = "causal_migrations_test"

# The tables as the app used to create them, before later columns were added.
_OLD = """
CREATE TABLE analysis_runs (task_id TEXT PRIMARY KEY, user_query TEXT, sql_query TEXT, r_script TEXT,
    statistical_output JSONB, method TEXT, business_narrative TEXT, current_status TEXT, errors JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now());
INSERT INTO analysis_runs (task_id, user_query) VALUES ('old-run', 'kept?');
CREATE TABLE ingest_state (id BOOLEAN PRIMARY KEY DEFAULT TRUE, ingested BIGINT NOT NULL DEFAULT 0,
    triggers_fired BIGINT NOT NULL DEFAULT 0, CONSTRAINT ingest_state_singleton CHECK (id));
INSERT INTO ingest_state (ingested, triggers_fired) VALUES (1234, 2);
"""


@pytest.fixture
def empty_db(monkeypatch):
    server = create_engine(config.database_url(), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {_DB}"))
        conn.execute(text(f"CREATE DATABASE {_DB}"))
    monkeypatch.setattr(config, "DB_NAME", _DB)
    yield create_engine(config.database_url(), poolclass=NullPool)
    with server.connect() as conn:
        conn.execute(text(f"DROP DATABASE {_DB}"))


def _migrate() -> None:
    command.upgrade(Config(toml_file=Path(__file__).parents[1] / "pyproject.toml"), "head")


def _columns(engine) -> set:
    with engine.connect() as conn:
        return set(conn.execute(text(
            "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
        )).tuples())


def test_new_and_old_databases_end_up_the_same(empty_db):
    _migrate()
    fresh = _columns(empty_db)
    assert {t for t, *_ in fresh} == {"analysis_runs", "ingest_state"}

    with empty_db.begin() as conn:
        conn.execute(text("DROP TABLE analysis_runs, ingest_state, alembic_version"))
        conn.execute(text(_OLD))
    assert _columns(empty_db) != fresh
    _migrate()
    _migrate()  # running it again changes nothing
    assert _columns(empty_db) == fresh
    with empty_db.connect() as conn:
        assert conn.execute(text("SELECT user_query FROM analysis_runs")).scalars().all() == ["kept?"]
        assert conn.execute(text("SELECT ingested, triggers_fired, window_lo FROM ingest_state")).one() == (1234, 2, 0)


def test_migrations_started_together_take_turns(empty_db):
    """The migrate container and the seed script can overlap; neither may crash."""
    env = {**os.environ, "DB_NAME": _DB}
    cmd = [sys.executable, "-m", "alembic", "upgrade", "head"]
    runs = [subprocess.Popen(cmd, env=env, cwd=Path(__file__).parents[1]) for _ in range(4)]
    assert [r.wait(timeout=60) for r in runs] == [0, 0, 0, 0]
