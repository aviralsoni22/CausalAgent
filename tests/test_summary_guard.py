"""The summary guard (FIX_PLAN §1.6): code decides if the AI's summary may be used.

An AI summary that over-claims, calls a non-significant result significant, or
states a number that isn't in the results is replaced by a code-written one; a
result that failed a quality gate never gets an AI summary at all.
"""
from __future__ import annotations

import pytest

from app.agents import reviewer
from app.agents.reviewer import fixed_summary, guard_problem

SPEC = {"treatment": "received_discount", "outcome": "total_amount", "confounders": ["age", "region"]}
SIG = {"ate": 14.237, "p_value": 1e-20, "is_significant": True, "n_used": 3000,
       "e_value": 3.97, "e_value_ci": 3.74, "overlap": 0.97, "method": "covariate_adjusted_lm"}
NONSIG = {**SIG, "ate": -0.44, "p_value": 0.31, "is_significant": False, "e_value": 1.2, "e_value_ci": 1.0}


@pytest.mark.parametrize(
    "text,stats",
    [
        ("Discounts raised order value by about $14.24 per order, based on 3,000 orders "
         "(statistically significant at the 5% level, p < 0.001). An unmeasured factor would "
         "need a risk ratio of about 3.7 to explain this away. This is not proof of causation.", SIG),
        ("The banner did not have a statistically significant effect (about 0.44 lower, p = 0.31); "
         "this does not prove there is no effect.", NONSIG),
        ("Roughly 97% of orders had comparable counterparts.", SIG),
    ],
)
def test_honest_summaries_pass(text, stats):
    assert guard_problem(text, SPEC, stats) is None


@pytest.mark.parametrize(
    "text,stats,why",
    [
        ("This proves discounts work.", SIG, "over-claims"),
        ("Discounts definitely raise spend.", SIG, "over-claims"),
        ("The banner had a significant effect on spend.", NONSIG, "non-significant"),
        ("Discounts raised spend by $20.", SIG, "number"),
        ("Discounts raised spend by 28% (95% CI 12 to 16).", SIG, "number"),
    ],
)
def test_dishonest_summaries_are_caught(text, stats, why):
    assert why in guard_problem(text, SPEC, stats)


def test_fixed_summary_states_the_verdict():
    assert "not statistically significant" in fixed_summary(SPEC, NONSIG)
    assert "statistically significant at the 5% level" in fixed_summary(SPEC, SIG)
    gated = fixed_summary(SPEC, {**SIG, "quality_issues": ["low overlap"]})
    assert gated.startswith("Inconclusive: low overlap")


class _FakeLLM:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def with_structured_output(self, model, **_):
        return self

    def invoke(self, messages, config=None):
        self.calls += 1
        return reviewer.BusinessNarrative(business_narrative=self.text)


def _state(stats):
    return {"task_id": "t", "user_query": "q", "analysis_spec": SPEC, "statistical_output": stats,
            "errors": [], "retry_count": 0, "retries": {}}


def test_code_verdict_leads_even_when_ai_text_slips_past_the_guard(monkeypatch):
    """Cross-check: a non-significant result stated as fact passes the blocklist.

    The code-written verdict must still come first, so the reader always sees
    "not statistically significant" whatever the AI adds after it.
    """
    ns = {**SIG, "ate": -0.24, "p_value": 0.67, "is_significant": False}
    sly = "The banner lowered order totals by 0.24 dollars."
    monkeypatch.setattr(reviewer, "get_llm", lambda: _FakeLLM(sly))
    out = reviewer.reviewer_node(_state(ns))
    assert out["business_narrative"] == f"{fixed_summary(SPEC, ns)} {sly}"
    assert "not statistically significant" in out["business_narrative"]


def test_reviewer_replaces_an_overclaiming_ai_summary(monkeypatch):
    fake = _FakeLLM("This proves discounts raised spend by $14.")
    monkeypatch.setattr(reviewer, "get_llm", lambda: fake)
    out = reviewer.reviewer_node(_state(SIG))
    assert out["current_status"] == "completed"
    assert out["business_narrative"] == fixed_summary(SPEC, SIG)


def test_quality_gate_failure_never_reaches_the_ai(monkeypatch):
    fake = _FakeLLM("anything")
    monkeypatch.setattr(reviewer, "get_llm", lambda: fake)
    out = reviewer.reviewer_node(_state({**SIG, "quality_issues": ["low overlap"]}))
    assert fake.calls == 0
    assert out["current_status"] == "inconclusive"
    assert out["business_narrative"].startswith("Inconclusive")


def test_lead_sentence_is_readable():
    """Plain names, units, the 95% range and a readable p-value; no column names
    or '1.35e-299'-style numbers (what the Discord answer used to show)."""
    lead = fixed_summary(SPEC, {**SIG, "p_value": 1.35e-299, "ci_low": 13.58, "ci_high": 14.93})
    assert "receiving a discount on order total: +14.24 USD" in lead
    assert "95% range +13.58 to +14.93" in lead and "p < 0.001" in lead
    assert "e-" not in lead and "received_discount" not in lead
