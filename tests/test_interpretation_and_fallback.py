"""Tests for the two trust-surfacing additions.

build_interpretation turns the identification spec into a plain-language line the
user can check against what they meant; _fallback_node turns an exhausted run
into an actionable next step instead of a traceback. Both are pure functions, so
they're pinned here without an LLM or DB.
"""
from __future__ import annotations

from app.agents.reviewer import build_interpretation
from app.core.graph import _fallback_node


def test_interpretation_with_confounders_and_n():
    out = build_interpretation(
        {"treatment": "received_discount", "outcome": "total_amount",
         "confounders": ["age", "region"]},
        {"n_used": 2940},
    )
    assert "receiving a discount" in out and "order total (USD)" in out  # plain names, not columns
    assert "adjusting for age and region" in out
    assert "2,940 orders" in out


def test_interpretation_without_confounders_or_n():
    out = build_interpretation(
        {"treatment": "exposed", "outcome": "spend", "confounders": []}, {}
    )
    assert "no confounders adjusted for" in out
    assert "orders." not in out  # n_used absent -> no count claimed


def test_interpretation_tolerates_empty_spec():
    # Never raises on a missing spec; falls back to placeholders.
    out = build_interpretation({}, {})
    assert "the treatment" in out and "the outcome" in out


def test_fallback_maps_each_failure_to_guidance():
    cases = {
        "sql_failed": "couldn't turn your question",
        "exec_failed_script": "couldn't run on the data",
        "eval_failed": "failed validation",
        "exec_failed_transient": "temporarily unavailable",
        "review_failed": "statistical result is available",
    }
    for status, expected in cases.items():
        out = _fallback_node({"current_status": status, "retry_count": 3})
        assert out["current_status"] == "failed"
        assert expected in out["business_narrative"]
        assert "3 attempt(s)" in out["business_narrative"]


def test_fallback_unknown_status_uses_default():
    out = _fallback_node({"current_status": "something_new", "retry_count": 1})
    assert out["current_status"] == "failed"
    assert "could not be completed" in out["business_narrative"]
