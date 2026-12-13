"""Golden-path gate: the real pipeline, minus the AI, recovers the planted effects.

Runs the production code end to end with a pinned spec (so no AI is called):
code-built SQL over the seeded DB -> CSV -> sandbox -> the fixed estimator
(``estimator.R``) -> strict evaluator. The seed plants discount = +14,
UI variant B = +6 and a banner placebo = 0, each confounded; the estimate must
land near the truth. A wrong-but-plausible number here is exactly the silent
failure we care about.

Requires the stack up and the DB seeded (see docs: full test run).
"""
from __future__ import annotations

import uuid

import pytest
import requests
from sqlalchemy import text

from app.agents.evaluator import evaluator_node
from app.agents.executor import executor_node
from app.agents.sql_agent import sql_agent_node
from app.core import config
from app.core.cleanup import purge_extracted_data
from app.core.db import get_engine
from app.core.graph import initial_state
from app.sim import effects

# (treatment, tolerance). Confounder = the one the sim really uses.
_CASES = [("received_discount", 4.0), ("ui_variant_b", 4.0), ("saw_banner", 2.5)]


@pytest.fixture(scope="module")
def services_up():
    try:
        requests.get(f"{config.R_SANDBOX_URL}/health", timeout=3).raise_for_status()
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Stack not available ({exc}). Run docker compose up + seed_db.")


def run_pipeline(spec: dict) -> dict:
    """Drive the real sql_agent -> executor -> evaluator and return the state."""
    task_id = f"pytest_{uuid.uuid4().hex}"
    state = initial_state(task_id, f"Effect of {spec['treatment']}?", analysis_spec=spec)
    try:
        for node in (sql_agent_node, executor_node, evaluator_node):
            state.update(node(state))
            if state["current_status"] not in ("sql_done", "executed", "evaluated"):
                break  # declined or failed: the graph would stop here too
        return state
    finally:
        purge_extracted_data(task_id)


@pytest.mark.parametrize("treatment,tol", _CASES)
def test_recovers_planted_effect(services_up, treatment, tol):
    spec = {"treatment": treatment, "outcome": "total_amount",
            "confounders": [effects.CONFOUNDER[treatment]]}
    state = run_pipeline(spec)
    assert state["current_status"] == "evaluated", state["errors"]

    stats = state["statistical_output"]
    planted = effects.TRUE_EFFECTS[treatment]
    assert abs(stats["ate"] - planted) < tol, (treatment, stats)
    assert stats["n_used"] <= state["n_rows"]
    assert stats["e_value"] is not None and stats["e_value"] >= 1.0, stats
    assert stats["overlap"] is not None and 0.0 <= stats["overlap"] <= 1.0, stats
    # Real effects are significant; the placebo's E-value CI touches 1.
    if planted:
        assert stats["is_significant"] is True, stats
    # Only aggregate numbers leave the evaluator; raw R output is gone.
    assert state["sandbox_stdout"] is None


def test_code_built_query_has_only_the_spec_columns(services_up):
    state = run_pipeline({"treatment": "received_discount", "outcome": "total_amount",
                          "confounders": ["age", "region"]})
    assert state["extracted_columns"] == ["received_discount", "total_amount", "age", "region"]
    assert "customer_id" not in state["sql_query"].split("FROM")[0]


def test_protected_treatment_is_declined_before_any_query(services_up):
    state = run_pipeline({"treatment": "age", "outcome": "total_amount", "confounders": []})
    assert state["current_status"] == "declined"
    assert state["sql_query"] is None


def test_unadjusted_estimate_is_flagged_not_trusted(services_up):
    """Cross-check: with no confounders the discount effect came out +18.3 (true +14)."""
    state = run_pipeline({"treatment": "received_discount", "outcome": "total_amount", "confounders": []})
    assert state["current_status"] == "evaluated"
    assert any("no confounders" in i for i in state["statistical_output"]["quality_issues"])
