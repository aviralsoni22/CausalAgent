"""Centralised configuration, sourced entirely from the environment.

Architecture Rule 5: hardcoding `localhost` inside application code is
forbidden. Every hostname, port, credential and URL is read here from env vars
(loaded from `.env` in local dev) so the same image runs unchanged on K8s.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()


# --- Observability (Phase 4): LangSmith LLM tracing -----------------------
# Env-gated and OFF by default. This platform's identity is "nothing leaves the
# perimeter unless explicitly turned on" (Rules 2 and 5): traces carry the
# schema, generated SQL, R scripts and statistical outputs to LangSmith's hosted
# store, so emitting them is an opt-in decision per environment — never the
# default. Raw database rows are still never traced (Rule 2 is untouched: the
# rows never enter an LLM call in the first place).
LANGSMITH_TRACING: bool = os.environ.get("LANGSMITH_TRACING", "false").lower() in (
    "1",
    "true",
    "yes",
)
LANGSMITH_API_KEY: str = os.environ.get("LANGSMITH_API_KEY", "")
LANGSMITH_PROJECT: str = os.environ.get("LANGSMITH_PROJECT", "causalagent")
LANGSMITH_ENDPOINT: str = os.environ.get(
    "LANGSMITH_ENDPOINT", "https://api.smith.langchain.com"
)


def tracing_enabled() -> bool:
    """True only when tracing is both switched on AND has a key to ship to.

    Keeping the gate here (rather than reading the env directly in callers) means
    "is tracing active?" has one definition the whole codebase agrees on.
    """
    return LANGSMITH_TRACING and bool(LANGSMITH_API_KEY)


# --- Observability (Phase 4): MLflow causal-run tracking ------------------
# Env-gated and OFF by default, like tracing. Where LangSmith captures the LLM
# *calls*, MLflow records the *result of each causal analysis* as a comparable
# experiment run (params: treatment/outcome/confounders/method; metrics: ate,
# p_value, overlap; artifacts: the SQL and R script). Its non-redundant value
# over the analysis_runs audit table is cross-run comparison/trending — e.g.
# watching the ATE drift as new clickstream data arrives. The default tracking
# URI is a local file store; point it at a remote MLflow server via env in
# deployment (no code change — Rule 5).
MLFLOW_TRACKING: bool = os.environ.get("MLFLOW_TRACKING", "false").lower() in (
    "1",
    "true",
    "yes",
)
MLFLOW_TRACKING_URI: str = os.environ.get("MLFLOW_TRACKING_URI", "./mlruns")
MLFLOW_EXPERIMENT: str = os.environ.get("MLFLOW_EXPERIMENT", "causalagent")


def mlflow_enabled() -> bool:
    """One definition of 'is MLflow tracking active'.

    No API key needed: the default local file store works offline, and a remote
    server carries its credentials in the tracking URI.
    """
    return MLFLOW_TRACKING


# --- LLM ------------------------------------------------------------------
ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")
# Model is env-configurable. The roadmap names "Claude 3.5"; we default to a
# current production model and let ops override per environment.
ANTHROPIC_MODEL: str = os.environ.get("ANTHROPIC_MODEL", "claude-opus-5-5")

# --- Postgres (the enterprise data mart) ----------------------------------
DB_HOST: str = os.environ.get("DB_HOST", "localhost")
DB_PORT: str = os.environ.get("DB_PORT", "5432")
DB_USER: str = os.environ.get("DB_USER", "admin")
DB_PASSWORD: str = os.environ.get("DB_PASSWORD", "password")
DB_NAME: str = os.environ.get("DB_NAME", "enterprise_dw")


def database_url() -> str:
    return (
        f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}"
        f"@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )


# Least-privilege role for the UNTRUSTED query path. The SQL agent runs an
# LLM-generated SELECT; connecting as the owner (admin) means a prompt-injected
# query could read any table in the database. This role is granted SELECT on only
# the three analytics tables (see scripts.seed_db.grant_readonly_role) — no other
# tables, no writes, no superuser functions. Created by the seed/grant script.
READONLY_DB_USER: str = os.environ.get("READONLY_DB_USER", "causal_ro")
READONLY_DB_PASSWORD: str = os.environ.get("READONLY_DB_PASSWORD", "readonly")


def readonly_database_url() -> str:
    return (
        f"postgresql+psycopg2://{READONLY_DB_USER}:{READONLY_DB_PASSWORD}"
        f"@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )


# Per-statement timeout (ms) for the LLM-generated read-only SELECT. Bounds a
# runaway/adversarial query (cartesian join, pg_sleep) so it cannot pin a pooled
# connection. Applied via SET statement_timeout in the SQL agent.
SQL_STATEMENT_TIMEOUT_MS: int = int(os.environ.get("SQL_STATEMENT_TIMEOUT_MS", "30000"))

# Connection-pool tuning for the shared engine (see app/core/db.py).
DB_POOL_SIZE: int = int(os.environ.get("DB_POOL_SIZE", "5"))
DB_MAX_OVERFLOW: int = int(os.environ.get("DB_MAX_OVERFLOW", "10"))
DB_POOL_RECYCLE: int = int(os.environ.get("DB_POOL_RECYCLE", "1800"))


# --- Celery / Redis -------------------------------------------------------
REDIS_HOST: str = os.environ.get("REDIS_HOST", "localhost")
REDIS_PORT: str = os.environ.get("REDIS_PORT", "6379")
CELERY_BROKER_URL: str = os.environ.get(
    "CELERY_BROKER_URL", f"redis://{REDIS_HOST}:{REDIS_PORT}/0"
)
CELERY_RESULT_BACKEND: str = os.environ.get(
    "CELERY_RESULT_BACKEND", f"redis://{REDIS_HOST}:{REDIS_PORT}/1"
)

# --- R sandbox ------------------------------------------------------------
R_SANDBOX_URL: str = os.environ.get("R_SANDBOX_URL", "http://localhost:8001")
R_SANDBOX_TIMEOUT: int = int(os.environ.get("R_SANDBOX_TIMEOUT", "150"))

# --- Local data ------------------------------------------------------------
# Where the SQL agent writes extracted CSVs. The executor reads the file back
# and ships its content to the sandbox in the request body, so this is a purely
# local working directory — no shared volume with the sandbox is required.
DATA_DIR: str = os.environ.get("DATA_DIR", "data")

# --- Orchestration --------------------------------------------------------
MAX_RETRIES: int = int(os.environ.get("MAX_RETRIES", "3"))

# --- Quality gates (enforced in code, FIX_PLAN §1) -------------------------
# Fewer rows than this in either the treated or the control group -> declined.
MIN_ROWS_PER_ARM: int = int(os.environ.get("MIN_ROWS_PER_ARM", "30"))
# Propensity common support below this fraction -> result marked inconclusive.
MIN_OVERLAP: float = float(os.environ.get("MIN_OVERLAP", "0.8"))


# --- Ingress auth + rate limiting -----------------------------------------
# The FastAPI front door is the only untrusted-network surface (see
# app/core/security.py). INGRESS_API_KEYS is the set of accepted X-API-Key
# values; leave it empty for open local dev (the ingress logs a warning), set it
# to lock down any exposed deployment. INGRESS_API_KEY is the single key the
# client side — the Discord bot and eval scripts — presents on each call.
INGRESS_API_KEYS: set[str] = {
    k.strip() for k in os.environ.get("INGRESS_API_KEYS", "").split(",") if k.strip()
}
INGRESS_API_KEY: str = os.environ.get("INGRESS_API_KEY", "")
# Per-caller request budget (keyed by API key, else client IP). <=0 disables.
RATE_LIMIT_REQUESTS: int = int(os.environ.get("RATE_LIMIT_REQUESTS", "30"))
# /status checks have their own budget: they cost nothing, and one waiting question
# makes 30 a minute (BOT_POLL_INTERVAL_S). 900 = all 30 allowed questions waiting.
RATE_LIMIT_STATUS_REQUESTS: int = int(os.environ.get("RATE_LIMIT_STATUS_REQUESTS", "900"))
RATE_LIMIT_WINDOW_S: int = int(os.environ.get("RATE_LIMIT_WINDOW_S", "60"))


# --- Kafka / event-driven layer (Phase 3) ---------------------------------
# Local dev points at the Redpanda container's external listener. In deployment
# this becomes the managed-Kafka bootstrap server and the SASL/TLS settings
# below are filled in — no application code changes, only env.
KAFKA_BOOTSTRAP_SERVERS: str = os.environ.get(
    "KAFKA_BOOTSTRAP_SERVERS", "localhost:19092"
)
KAFKA_TOPIC: str = os.environ.get("KAFKA_TOPIC", "order-events")
KAFKA_CONSUMER_GROUP: str = os.environ.get("KAFKA_CONSUMER_GROUP", "causal-consumer")
# How many ingested events trigger one automatic causal analysis. Kept high so a
# demo fires the (LLM + R) pipeline deliberately, not on every message.
KAFKA_TRIGGER_THRESHOLD: int = int(os.environ.get("KAFKA_TRIGGER_THRESHOLD", "500"))

# Auth: PLAINTEXT for local Redpanda; SASL_SSL + SCRAM/PLAIN for managed Kafka.
KAFKA_SECURITY_PROTOCOL: str = os.environ.get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT")
KAFKA_SASL_MECHANISM: str = os.environ.get("KAFKA_SASL_MECHANISM", "")
KAFKA_SASL_USERNAME: str = os.environ.get("KAFKA_SASL_USERNAME", "")
KAFKA_SASL_PASSWORD: str = os.environ.get("KAFKA_SASL_PASSWORD", "")


# --- Discord demo adapter -------------------------------------------------
# The bot is a thin client over the HTTP ingress: it calls API_BASE_URL and
# never imports the worker. Token is required only to run the bot process; the
# rest of the app does not need it. GUILD_ID (optional) registers the slash
# command to one server instantly instead of waiting ~1h for global propagation.
# The /sim demo routes publish synthetic events and grow the mart, unauthenticated
# — fine for a local demo, not for an exposed deployment. Off by default; the
# compose stack turns it on explicitly (secure-by-default).
ENABLE_SIM_ROUTES: bool = os.environ.get("ENABLE_SIM_ROUTES", "").lower() in (
    "1", "true", "yes",
)
DISCORD_BOT_TOKEN: str = os.environ.get("DISCORD_BOT_TOKEN", "")
DISCORD_GUILD_ID: str = os.environ.get("DISCORD_GUILD_ID", "")
API_BASE_URL: str = os.environ.get("API_BASE_URL", "http://localhost:8000")
# How long the bot waits for an analysis before giving up (s). Slightly above the
# worker's task_time_limit (660s) so the bot doesn't time out before the task.
BOT_POLL_TIMEOUT_S: int = int(os.environ.get("BOT_POLL_TIMEOUT_S", "720"))
BOT_POLL_INTERVAL_S: float = float(os.environ.get("BOT_POLL_INTERVAL_S", "2.0"))


def kafka_client_kwargs() -> dict:
    """Connection kwargs shared by the producer and consumer.

    Returns only the security args that are actually configured, so the same
    code path serves local PLAINTEXT (no auth) and managed SASL_SSL brokers.
    """
    kwargs: dict = {
        "bootstrap_servers": KAFKA_BOOTSTRAP_SERVERS.split(","),
        "security_protocol": KAFKA_SECURITY_PROTOCOL,
    }
    if KAFKA_SASL_MECHANISM:
        kwargs["sasl_mechanism"] = KAFKA_SASL_MECHANISM
        kwargs["sasl_plain_username"] = KAFKA_SASL_USERNAME
        kwargs["sasl_plain_password"] = KAFKA_SASL_PASSWORD
    return kwargs
