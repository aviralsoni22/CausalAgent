"""The evaluator: strict validation of sandbox output + code-decided quality gates.

Sandbox output is untrusted (FIX_PLAN §3.2): anything that isn't exactly the
estimator's JSON, with the right types and ranges, is discarded and the raw
stdout is cleared. Also pins the significance rule, the three-way balance state
(None = N/A when no matching ran) and the overlap gate. No sandbox, DB or AI.
"""
from __future__ import annotations

import json

import pytest

from app.agents.evaluator import evaluator_node
from app.core import config

CANARY = "CANARY_jane_doe_31337"

_GOOD = {
    "p_value": 0.01, "ate": 14.0, "std_error": 1.2, "outcome_sd": 20.0,
    "method": "covariate_adjusted_lm", "n_used": 3000, "max_smd": None, "overlap": 0.97,
}


def _run(stdout: str, n_rows: int = 3000) -> dict:
    state = {"sandbox_stdout": stdout, "n_rows": n_rows, "errors": [], "retry_count": 0, "retries": {}}
    return evaluator_node(state)


def _ok(**changes) -> dict:
    out = _run(json.dumps({**_GOOD, **changes}))
    assert out["current_status"] == "evaluated", out
    assert out["sandbox_stdout"] is None
    return out["statistical_output"]


def test_significance_rule():
    assert _ok(p_value=0.01)["is_significant"] is True
    assert _ok(p_value=0.2)["is_significant"] is False
    assert _ok(p_value=0.05)["is_significant"] is True  # boundary counts (<=)


def test_balance_three_way():
    assert _ok(method="psm_matchit_lm", max_smd=0.04)["balanced"] is True
    assert _ok(method="psm_matchit_lm", max_smd=0.18)["balanced"] is False
    assert _ok(max_smd=None)["balanced"] is None  # no matching: N/A, not False


def test_earlier_stdout_lines_are_ignored():
    out = _run("Loading required package: MatchIt\n" + json.dumps(_GOOD) + "\n")
    assert out["current_status"] == "evaluated"


def test_no_adjustment_is_flagged_by_code():
    """Cross-check: 0 confounders gave +18.3 for a true +14. Never 'completed'."""
    stats = _ok(method="unadjusted_lm", max_smd=None, overlap=None)
    assert any("no confounders" in i for i in stats["quality_issues"])


def test_unmeasured_overlap_fails_closed():
    # Gap found in the Phase 1 check: if overlap couldn't be measured, the gate
    # was skipped and the run looked "completed".
    stats = _ok(overlap=None)
    assert any("could not be checked" in i for i in stats["quality_issues"])


def test_low_overlap_is_flagged_by_code():
    stats = _ok(overlap=config.MIN_OVERLAP - 0.1)
    assert stats["quality_issues"]
    assert "quality_issues" not in _ok(overlap=config.MIN_OVERLAP)


@pytest.mark.parametrize(
    "bad",
    [
        {**_GOOD, "method": CANARY},             # data smuggled in a text field
        {**_GOOD, "n_used": CANARY},
        {**_GOOD, "n_used": 3001},               # more rows than were sent
        {**_GOOD, "n_used": True},
        {**_GOOD, "p_value": 1.5},
        {**_GOOD, "overlap": -0.1},
        {**_GOOD, "extra": CANARY},              # unexpected key
        {k: v for k, v in _GOOD.items() if k != "ate"},  # missing key
    ],
)
def test_anything_off_contract_is_discarded(bad):
    out = _run(json.dumps(bad))
    assert out["current_status"] == "eval_failed"
    assert out["sandbox_stdout"] is None
    assert CANARY not in json.dumps(out)


@pytest.mark.parametrize("stdout", ["", f"Error: {CANARY}", '{"ate": Infinity}', "[1, 2]"])
def test_unparseable_output_is_discarded_without_echo(stdout):
    out = _run(stdout)
    assert out["current_status"] == "eval_failed"
    assert CANARY not in json.dumps(out)
