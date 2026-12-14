"""LangGraph orchestration.

Wires the agent nodes into a directed graph over ``CausalGraphState``:

    sql_agent -> executor -> evaluator -> reviewer -> END

Only two nodes call the AI: ``sql_agent`` (to name the columns) and
``reviewer`` (to write the summary). The R that runs is fixed and human-written.

Every node can fail. On failure a node records a code-written error and bumps
its OWN counter in ``retries`` (each node has an independent ``MAX_RETRIES``
budget). Retrying only helps where something can change between attempts: an
AI call, or a transient sandbox outage. A deterministic estimator failing on
the data, or its output failing validation, would fail identically again, so
those go straight to the terminal ``fallback`` node.

Clean, non-failure endings: ``declined`` (the question or spec breaks a rule,
or the data can't support it) and ``inconclusive`` (the estimate failed a
quality gate, so the summary is code-written, not AI-written).
"""
from __future__ import annotations

from langgraph.graph import StateGraph, END

from app.agents.evaluator import evaluator_node
from app.agents.executor import executor_node
from app.agents.reviewer import reviewer_node
from app.agents.sql_agent import sql_agent_node
from app.core import config
from app.core import datasets
from app.core.state import CausalGraphState


# Where a run gave up, mapped to a next action the user can actually take. Keyed
# by the failure status the failing node set before routing here, so a dead-end
# becomes "here's what to try" instead of a traceback dump.
_FAILURE_GUIDANCE = {
    "sql_failed": (
        "I couldn't turn your question into an analysis over this data. Try "
        "naming the outcome metric and the yes/no intervention explicitly, e.g. "
        "'did <intervention> raise <outcome>?'"
    ),
    "exec_failed_script": (
        "The statistical model couldn't run on the data for this question; the "
        "data may be too sparse or too one-sided to model. Try a different "
        "treatment or fewer confounders."
    ),
    "exec_failed_transient": (
        "The analysis service was temporarily unavailable. Please retry in a "
        "moment — your question was understood, the run just couldn't complete."
    ),
    "eval_failed": (
        "The model ran but its output failed validation, so no result is reported. "
        "This is an internal problem, not your question; please retry or contact "
        "the operator."
    ),
    "review_failed": (
        "The analysis completed but I couldn't write the plain-language summary. "
        "The statistical result is available in the output."
    ),
    "fatal_llm_error": (
        "The analysis service is temporarily misconfigured or unavailable (an "
        "authentication or request error reaching the model). This is not a "
        "problem with your question — please contact the operator or try again "
        "later."
    ),
}

_FAILURE_GUIDANCE_DEFAULT = (
    "The analysis could not be completed. Try rephrasing the question so the "
    "intervention is yes/no and the outcome is a number."
)


def _fallback_node(state: CausalGraphState) -> dict:
    """Terminal node for a run that can't complete.

    Translate the failing stage into a concrete next action; ``errors`` holds a
    short, code-written reason per failure (never raw tracebacks or R output).
    """
    guidance = _FAILURE_GUIDANCE.get(state["current_status"], _FAILURE_GUIDANCE_DEFAULT)
    return {
        "current_status": "failed",
        "business_narrative": (
            f"{guidance} (Failed after {state['retry_count']} attempt(s); "
            "see `errors` for technical detail.)"
        ),
    }


def _exhausted(state: CausalGraphState, node: str) -> bool:
    """True once ``node`` has used up its own retry budget."""
    return (state.get("retries") or {}).get(node, 0) >= config.MAX_RETRIES


# --- Conditional routers ---------------------------------------------------
# Each returns the next node from the just-run node's status. Exhaustion is
# checked against the failing node's OWN budget.

def _after_sql(state: CausalGraphState) -> str:
    if state["current_status"] == "sql_done":
        return "executor"
    # A decline (AI honesty guard or a code rule) ends cleanly, not as a failure.
    if state["current_status"] == "declined":
        return END
    return "fallback" if _exhausted(state, "sql_agent") else "sql_agent"


def _after_executor(state: CausalGraphState) -> str:
    if state["current_status"] == "executed":
        return "evaluator"
    # Only a transient sandbox failure is worth retrying; the fixed estimator
    # failing on this data would fail the same way again.
    if state["current_status"] == "exec_failed_transient" and not _exhausted(state, "executor"):
        return "executor"
    return "fallback"


def _after_evaluator(state: CausalGraphState) -> str:
    # Output that failed validation is never retried or reported.
    return "reviewer" if state["current_status"] == "evaluated" else "fallback"


def _after_reviewer(state: CausalGraphState) -> str:
    if state["current_status"] in ("completed", "inconclusive"):
        return END
    return "fallback" if _exhausted(state, "reviewer") else "reviewer"


def build_graph():
    """Construct and compile the orchestrator graph."""
    builder = StateGraph(CausalGraphState)

    builder.add_node("sql_agent", sql_agent_node)
    builder.add_node("executor", executor_node)
    builder.add_node("evaluator", evaluator_node)
    builder.add_node("reviewer", reviewer_node)
    builder.add_node("fallback", _fallback_node)

    builder.set_entry_point("sql_agent")

    builder.add_conditional_edges(
        "sql_agent",
        _after_sql,
        {"executor": "executor", "sql_agent": "sql_agent", "fallback": "fallback", END: END},
    )
    builder.add_conditional_edges(
        "executor",
        _after_executor,
        {"evaluator": "evaluator", "executor": "executor", "fallback": "fallback"},
    )
    builder.add_conditional_edges(
        "evaluator", _after_evaluator, {"reviewer": "reviewer", "fallback": "fallback"}
    )
    builder.add_conditional_edges(
        "reviewer", _after_reviewer, {END: END, "reviewer": "reviewer", "fallback": "fallback"}
    )

    builder.add_edge("fallback", END)

    return builder.compile()


# Compiled once at import time and reused by the Celery worker.
compiled_graph = build_graph()


def initial_state(
    task_id: str,
    user_query: str,
    analysis_spec: dict | None = None,
    window: dict | None = None,
    dataset: str = datasets.DEFAULT,
) -> CausalGraphState:
    """Build a fresh state for a new task.

    ``analysis_spec`` lets the caller declare the causal identification
    (treatment/outcome/confounders) up front; when None the SQL agent proposes
    it. Either way it becomes an explicit, auditable field in the state.

    ``window`` optionally restricts the analysis to orders with order_id in
    (lo, hi] — used by the event-driven layer to analyse one tumbling batch.
    """
    return CausalGraphState(
        task_id=task_id,
        user_query=user_query,
        dataset=dataset,
        analysis_spec=analysis_spec,
        window=window,
        sql_query=None,
        data_file_path=None,
        extracted_columns=None,
        n_rows=None,
        r_script=None,
        sandbox_stdout=None,
        statistical_output=None,
        business_narrative=None,
        interpretation=None,
        errors=[],
        retry_count=0,
        retries={},
        current_status="pending",
    )
