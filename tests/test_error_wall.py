"""The error-code wall (FIX_PLAN §3.2–3.4, §3.8).

``state['errors']`` feeds the next AI prompt, ``/status`` and the audit table,
so it must only ever hold code-written text, never raw exception, database or
R output, which can echo data values. Raw detail goes to the DEBUG log, redacted.
"""
from __future__ import annotations

import logging

from app.agents.feedback import _redact, record_failure, retry_hint

CANARY = "CANARY_jane.doe@example.com_998877"


def _fresh() -> dict:
    return {"errors": [], "retry_count": 0, "retries": {}}


def test_unexpected_exception_stores_only_its_type(caplog):
    caplog.set_level(logging.DEBUG)
    try:
        raise ValueError(f'invalid input syntax for type integer: "{CANARY}"')
    except ValueError:
        out = record_failure(_fresh(), "sql_agent", "sql_failed")
    assert out["errors"] == ["[sql_agent] Internal error (ValueError)."]
    # Nothing above DEBUG carries the raw text either.
    loud = " ".join(r.getMessage() for r in caplog.records if r.levelno > logging.DEBUG)
    assert CANARY not in loud


def test_code_written_message_is_stored_as_is():
    out = record_failure(_fresh(), "executor", "exec_failed_script", message="Model failed.")
    assert out["errors"] == ["[executor] Model failed."]
    assert out["current_status"] == "exec_failed_script"
    assert out["retries"]["executor"] == 1


def test_retry_hint_only_repeats_the_stored_message():
    try:
        raise RuntimeError(CANARY)
    except RuntimeError:
        state = {**_fresh(), **record_failure(_fresh(), "sql_agent", "sql_failed")}
    hint = retry_hint(state)
    assert "previous attempt FAILED" in hint
    assert CANARY not in hint


def test_retry_hint_is_empty_without_prior_failure():
    assert retry_hint(_fresh()) == ""


def test_debug_log_redaction_masks_emails_and_long_numbers():
    out = _redact("row 12 had 'bob@corp.com' and id 4567890")
    assert "bob@corp.com" not in out and "4567890" not in out
    assert "row 12" in out
