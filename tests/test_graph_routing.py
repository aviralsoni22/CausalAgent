"""Unit tests for the orchestrator's conditional routers.

Pure functions of the state, so the whole retry/fallback state machine is tested
here with no AI, database or sandbox. What each case pins down:
- happy path advances: sql_agent -> executor -> evaluator -> reviewer -> END;
- only things that can change between attempts are retried (an AI call, a
  transient sandbox outage); a deterministic failure goes straight to fallback;
- clean endings (declined, inconclusive) end without retry or fallback.
"""
from __future__ import annotations

from langgraph.graph import END

from app.core import config
from app.core.graph import _after_evaluator, _after_executor, _after_reviewer, _after_sql

_MAX = config.MAX_RETRIES


def _state(status: str, **retries: int) -> dict:
    return {"current_status": status, "retries": dict(retries)}


def test_happy_path_transitions():
    assert _after_sql(_state("sql_done")) == "executor"
    assert _after_executor(_state("executed")) == "evaluator"
    assert _after_evaluator(_state("evaluated")) == "reviewer"
    assert _after_reviewer(_state("completed")) == END


def test_clean_endings():
    assert _after_sql(_state("declined")) == END
    assert _after_reviewer(_state("inconclusive")) == END


def test_ai_steps_retry_until_their_own_budget_is_spent():
    assert _after_sql(_state("sql_failed", sql_agent=1)) == "sql_agent"
    assert _after_sql(_state("sql_failed", sql_agent=_MAX)) == "fallback"
    assert _after_reviewer(_state("review_failed", reviewer=1)) == "reviewer"
    assert _after_reviewer(_state("review_failed", reviewer=_MAX)) == "fallback"


def test_transient_sandbox_failure_retries_the_call():
    assert _after_executor(_state("exec_failed_transient", executor=1)) == "executor"
    assert _after_executor(_state("exec_failed_transient", executor=_MAX)) == "fallback"


def test_deterministic_failures_go_straight_to_fallback():
    # The fixed estimator failing on the data would fail identically again.
    assert _after_executor(_state("exec_failed_script", executor=1)) == "fallback"
    # Output that failed validation is never retried or reported.
    assert _after_evaluator(_state("eval_failed", evaluator=1)) == "fallback"


def test_budgets_are_per_node():
    assert _after_executor(_state("exec_failed_transient", sql_agent=_MAX, executor=1)) == "executor"


def test_missing_retries_map_is_safe():
    assert _after_sql({"current_status": "sql_failed"}) == "sql_agent"
