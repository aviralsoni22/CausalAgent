"""Failure bookkeeping: the error-code wall (FIX_PLAN §3).

When a node fails, ``record_failure`` stores a SHORT, CODE-WRITTEN message in
``state['errors']``. Those messages fan out to the next AI prompt (``retry_hint``),
the ``/status`` response and the audit table, so they must never carry raw text
from an exception, a database error or R's output: those can echo data values
(e.g. Postgres' ``invalid input syntax for type integer: "Jane"``).

Raw detail goes only to the server log, redacted, at DEBUG level.
"""
from __future__ import annotations

import logging
import re
import sys
import traceback

from app.core import config
from app.core.state import CausalGraphState

logger = logging.getLogger(__name__)

# HTTP statuses no amount of regenerating will fix: auth, permission, a malformed
# request, content-policy refusal. 429 and 5xx are transient — the Anthropic SDK
# already retries those with backoff — so they are deliberately NOT here.
_PERMANENT_STATUS = {400, 401, 403, 404, 422}

# Best-effort masking for the DEBUG log only: the value-shaped tokens that most
# commonly leak (emails; 4+ digit ids, amounts, phone numbers).
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_LONGNUM_RE = re.compile(r"\d{4,}")


def _redact(text: str) -> str:
    text = _EMAIL_RE.sub("[redacted-email]", text)
    return _LONGNUM_RE.sub("[redacted-number]", text)


def _iter_causes(exc: BaseException | None):
    """Walk the exception's cause/context chain (langchain may wrap the SDK error)."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def _is_permanent_llm_error(exc: BaseException) -> bool:
    """True for errors regenerating can't fix (auth/permission/bad-request/policy)."""
    return any(getattr(e, "status_code", None) in _PERMANENT_STATUS for e in _iter_causes(exc))


def _request_id(exc: BaseException) -> str | None:
    """First Anthropic request id in the chain, for correlating with provider logs."""
    for e in _iter_causes(exc):
        rid = getattr(e, "request_id", None)
        if rid:
            return rid
    return None


def record_failure(
    state: CausalGraphState,
    node: str,
    status: str,
    message: str | None = None,
) -> dict:
    """Build the state update for a failed node.

    ``message`` must be text our code wrote. Without it (an unexpected exception
    in an ``except`` block) only the exception's TYPE name is stored, which is
    code-defined and carries no data.
    """
    exc = sys.exc_info()[1]
    node_count = (state.get("retries") or {}).get(node, 0) + 1
    unexpected = message is None

    if unexpected:
        message = f"Internal error ({type(exc).__name__ if exc else 'unknown'})."
    if exc is not None:
        logger.warning(
            "Node %s failed (request_id=%s): %s", node, _request_id(exc), type(exc).__name__
        )
        logger.debug("Node %s traceback (redacted):\n%s", node, _redact(traceback.format_exc()))
        # Only an unexpected exception can be an AI-call error worth classifying.
        if unexpected and _is_permanent_llm_error(exc):
            # Regenerating can't fix a bad key / malformed request / policy
            # refusal: exhaust this node now so the run fails fast to fallback.
            node_count = config.MAX_RETRIES
            status = "fatal_llm_error"

    return {
        "errors": state["errors"] + [f"[{node}] {message}"],
        "retry_count": state.get("retry_count", 0) + 1,
        "retries": {**(state.get("retries") or {}), node: node_count},
        "current_status": status,
    }


def retry_hint(state: CausalGraphState) -> str:
    """A corrective note for the next AI attempt, built from the last error, or ''.

    Safe to put in a prompt because ``errors`` only ever holds code-written text.
    """
    errors = state.get("errors") or []
    if state.get("retry_count", 0) <= 0 or not errors:
        return ""
    return (
        "\n\nIMPORTANT: your previous attempt FAILED with the error below. "
        "Produce a corrected answer that avoids it:\n"
        f"-----\n{errors[-1]}\n-----"
    )
