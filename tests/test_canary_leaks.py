"""Canary leak tests: prove no row value escapes (FIX_PLAN §3.6, §4.D).

Plant unique fake values ("canaries") in the database, run the whole graph with
a recording fake AI, and assert no canary ever appears in:
- any prompt sent to the AI,
- the API result (``public_result``) or the full final state,
- the audit row written to ``analysis_runs``,
- any log line above DEBUG.

Runs the happy path and two hostile-sandbox paths (data in stderr; data in a
result field). Needs the stack up and the DB seeded; skips otherwise.
"""
from __future__ import annotations

import json
import logging
import uuid
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.agents import executor, reviewer, sql_agent
from app.core import config
from app.core.cleanup import purge_extracted_data
from app.core.db import get_engine
from app.core.graph import compiled_graph, initial_state
from app.core.persistence import save_run
from app.models.schemas import AnalysisSpec, BusinessNarrative, SpecProposal
from app.worker import public_result

REGION = "CANARY_REGION_q7x"
TIER = "canary_tier_q7x"
AMOUNT = 31337.4242
CANARIES = (REGION, TIER, "31337.42", "q7x")
_IDS = range(9_900_001, 9_900_041)  # 40 canary orders, far above seed/stream ids


class _RecordingLLM:
    """Stands in for the AI: records every prompt, returns fixed answers."""

    def __init__(self):
        self.prompts: list[str] = []

    def with_structured_output(self, model, include_raw=False, **_):
        self._model, self._raw = model, include_raw
        return self

    def invoke(self, messages, config=None):
        self.prompts.append(json.dumps(messages, default=str))
        if self._model is SpecProposal:
            out = SpecProposal(
                spec=AnalysisSpec(treatment="received_discount", outcome="total_amount",
                                  confounders=["age", "region", "loyalty_tier"]),
                reasoning="test",
            )
        else:
            out = BusinessNarrative(business_narrative="Discounts raised order value.")
        if not self._raw:
            return out
        raw = SimpleNamespace(response_metadata={"stop_reason": "end_turn"})
        return {"raw": raw, "parsed": out, "parsing_error": None}


@pytest.fixture(scope="module")
def canary_rows():
    try:
        requests.get(f"{config.R_SANDBOX_URL}/health", timeout=3).raise_for_status()
        engine = get_engine()
        with engine.begin() as conn:
            for i in _IDS:
                conn.execute(text(
                    "INSERT INTO customers (customer_id, signup_date, region, age, loyalty_tier) "
                    "VALUES (:i, '2024-01-01', :r, 44, :t)"), {"i": i, "r": REGION, "t": TIER})
                conn.execute(text(
                    "INSERT INTO orders (order_id, customer_id, order_date, received_discount, "
                    "discount_pct, ui_variant_b, saw_banner, total_amount, num_items) "
                    "VALUES (:i, :i, '2024-01-02', :d, 0, 0, 0, :a, 1)"),
                    {"i": i, "d": i % 2, "a": AMOUNT})
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Stack not available ({exc}). Run docker compose up + seed_db.")
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM orders WHERE order_id >= :lo"), {"lo": _IDS[0]})
        conn.execute(text("DELETE FROM customers WHERE customer_id >= :lo"), {"lo": _IDS[0]})


def _run_and_collect(monkeypatch, caplog) -> tuple[dict, str]:
    """Run the full graph; return the final state and every observable text sink."""
    fake = _RecordingLLM()
    monkeypatch.setattr(sql_agent, "get_llm", lambda: fake)
    monkeypatch.setattr(reviewer, "get_llm", lambda: fake)
    caplog.set_level(logging.DEBUG)

    task_id = f"pytest_canary_{uuid.uuid4().hex}"
    try:
        final = compiled_graph.invoke(
            initial_state(task_id, "Did discounts raise order totals?"),
            config={"recursion_limit": 50},
        )
        save_run(final)
        with get_engine().begin() as conn:
            audit = conn.execute(
                text("SELECT row_to_json(a)::text FROM analysis_runs a WHERE task_id = :t"),
                {"t": task_id},
            ).scalar()
            conn.execute(text("DELETE FROM analysis_runs WHERE task_id = :t"), {"t": task_id})
    finally:
        purge_extracted_data(task_id)

    logs = "\n".join(r.getMessage() for r in caplog.records if r.levelno > logging.DEBUG)
    sinks = "\n".join([
        *fake.prompts,
        json.dumps(public_result(final), default=str),
        json.dumps({k: v for k, v in final.items() if k != "data_file_path"}, default=str),
        audit or "",
        logs,
    ])
    return final, sinks


def _assert_no_canary(sinks: str):
    leaked = [c for c in CANARIES if c.lower() in sinks.lower()]
    assert not leaked, f"canary leaked: {leaked}"


def test_happy_path_leaks_nothing(canary_rows, monkeypatch, caplog):
    final, sinks = _run_and_collect(monkeypatch, caplog)
    assert final["current_status"] in ("completed", "inconclusive"), final["errors"]
    _assert_no_canary(sinks)


class _HostileSandbox:
    """A sandbox that tries to smuggle row values back."""

    def __init__(self, body):
        self.body = body

    def post(self, *a, **kw):
        body = self.body

        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return body

        return _Resp()


@pytest.mark.parametrize(
    "body",
    [
        {"success": False, "stdout": "", "returncode": 1,
         "stderr": f"Error in contrasts: level '{REGION}' / '{TIER}' / {AMOUNT}"},
        {"success": True, "stderr": "", "returncode": 0, "stdout": json.dumps({
            "p_value": 0.01, "ate": 1.0, "std_error": 0.1, "outcome_sd": 1.0,
            "method": f"{REGION} {TIER} {AMOUNT}", "n_used": 10, "max_smd": None, "overlap": None})},
    ],
    ids=["data_in_stderr", "data_in_result_field"],
)
def test_hostile_sandbox_output_leaks_nothing(canary_rows, monkeypatch, caplog, body):
    monkeypatch.setattr(executor, "_session", _HostileSandbox(body))
    final, sinks = _run_and_collect(monkeypatch, caplog)
    assert final["current_status"] == "failed"
    _assert_no_canary(sinks)
