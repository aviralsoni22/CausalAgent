"""Tests for the chat-adapter client logic — no Discord or network required."""
from __future__ import annotations

from app.bots import api_client
from app.sim import effects


def test_pinned_spec_for_known_treatment_uses_true_confounder():
    spec = api_client.pinned_spec("received_discount")
    assert spec == {
        "treatment": "received_discount",
        "outcome": "total_amount",
        "confounders": [effects.CONFOUNDER["received_discount"]],
    }


def test_pinned_spec_is_none_for_freeform_or_unknown():
    assert api_client.pinned_spec(None) is None
    assert api_client.pinned_spec("not_a_treatment") is None


def test_is_terminal():
    assert api_client.is_terminal({"state": "SUCCESS"}) is True
    assert api_client.is_terminal({"state": "FAILURE"}) is True
    assert api_client.is_terminal({"state": "PROGRESS"}) is False
    assert api_client.is_terminal({"state": "PENDING"}) is False


def test_stage_label_prefers_worker_stage_then_falls_back_to_state():
    assert api_client.stage_label({"state": "PROGRESS", "progress": {"stage": "model run"}}) == "model run"
    assert api_client.stage_label({"state": "PENDING"}) == "queued"
    assert api_client.stage_label({"state": "PROGRESS"}) == "working"


def test_summarize_result_passes_text_without_a_jargon_line():
    result = {
        "business_narrative": "Estimated effect of receiving a discount on order total: +13.80 USD.",
        "interpretation": "Measured the effect of receiving a discount on order total (USD).",
        "statistical_output": {"ate": 13.8, "p_value": 1e-300, "method": "covariate_adjusted_lm"},
    }
    s = api_client.summarize_result(result)
    assert s["narrative"].startswith("Estimated effect")
    assert s["interpretation"].startswith("Measured")
    assert "stat_line" not in s  # numbers live in the readable lead sentence only
    assert s["error"] is None


def test_summarize_result_surfaces_errors():
    s = api_client.summarize_result({"business_narrative": "Fallback message.",
                                     "errors": ["[sql_agent] Internal error (TypeError)."]})
    assert s["error"] is not None
