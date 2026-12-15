"""Baseline: the two tables the platform itself owns.

Every statement is IF NOT EXISTS, so this also adopts a database created before
migrations existed: missing columns are added, existing rows are kept. Later
migrations can be plain CREATE / ALTER.

The analysed tables (customers, orders, lalonde, ...) are not here: they are data,
loaded and replaced by scripts/seed_db.py.
"""
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS analysis_runs (
            task_id            TEXT PRIMARY KEY,
            user_query         TEXT,
            dataset            TEXT,
            analysis_spec      JSONB,
            sql_query          TEXT,
            r_script           TEXT,
            statistical_output JSONB,
            method             TEXT,
            business_narrative TEXT,
            current_status     TEXT,
            errors             JSONB,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        ALTER TABLE analysis_runs
            ADD COLUMN IF NOT EXISTS analysis_spec JSONB,
            ADD COLUMN IF NOT EXISTS dataset TEXT
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS ingest_state (
            id             BOOLEAN PRIMARY KEY DEFAULT TRUE,
            ingested       BIGINT NOT NULL DEFAULT 0,
            triggers_fired BIGINT NOT NULL DEFAULT 0,
            window_lo      BIGINT NOT NULL DEFAULT 0,
            CONSTRAINT ingest_state_singleton CHECK (id)
        )
    """)
    op.execute("ALTER TABLE ingest_state ADD COLUMN IF NOT EXISTS window_lo BIGINT NOT NULL DEFAULT 0")
    op.execute("INSERT INTO ingest_state (id) VALUES (TRUE) ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    raise RuntimeError("Refusing to undo the baseline: it would delete the audit log.")
