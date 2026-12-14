"""Evaluator node: validate the sandbox output, then apply the quality gates.

Everything from the sandbox is untrusted. The last stdout line must be a JSON
object with EXACTLY the estimator's keys, each of the right type and range
(FIX_PLAN §3.2), or the run fails without reporting anything. Only these
validated numbers (plus one fixed method name) move on; the raw stdout is
cleared from the state either way.

Quality gates (FIX_PLAN §1.5) are decided here, in code: a result that fails one
is still reported, but flagged so the reviewer writes a fixed, code-written
summary instead of letting the AI narrate it.
"""
from __future__ import annotations

import json
import math

from app.agents.feedback import record_failure
from app.core import config
from app.core.sensitivity import e_value
from app.core.state import CausalGraphState

_SIGNIFICANCE_THRESHOLD = 0.05
# Largest acceptable standardised mean difference after matching.
_BALANCE_THRESHOLD = 0.1
_METHODS = {"psm_matchit_lm", "covariate_adjusted_lm", "unadjusted_lm"}
_KEYS = {"p_value", "ate", "std_error", "outcome_sd", "method", "n_used", "max_smd", "overlap"}


def _num(x, lo: float = -math.inf, hi: float = math.inf, optional: bool = False) -> float | None:
    """A finite number in [lo, hi] (bools rejected), or None when optional."""
    if x is None and optional:
        return None
    if (
        isinstance(x, bool) or not isinstance(x, (int, float))
        or not math.isfinite(x) or not lo <= x <= hi
    ):
        raise ValueError("bad number")
    return float(x)


def parse_output(stdout: str, n_rows: int) -> dict:
    """Validate the estimator's JSON line. Raises ValueError on anything off."""
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    raw = json.loads(lines[-1]) if lines else None
    if not isinstance(raw, dict) or set(raw) != _KEYS:
        raise ValueError("unexpected shape")
    if raw["method"] not in _METHODS:
        raise ValueError("unknown method")
    n_used = raw["n_used"]
    if isinstance(n_used, bool) or not isinstance(n_used, int) or not 0 < n_used <= n_rows:
        raise ValueError("bad n_used")
    return {
        "p_value": _num(raw["p_value"], 0.0, 1.0),
        "ate": _num(raw["ate"]),
        "std_error": _num(raw["std_error"], 0.0),
        "outcome_sd": _num(raw["outcome_sd"], 0.0),
        "method": raw["method"],
        "n_used": n_used,
        "max_smd": _num(raw["max_smd"], 0.0, optional=True),
        "overlap": _num(raw["overlap"], 0.0, 1.0, optional=True),
    }


def quality_issues(stats: dict) -> list[str]:
    """Code-decided reasons the estimate shouldn't be trusted (empty = OK)."""
    issues = []
    # ponytail: "any adjustment at all" is the most code can check today; whether
    # the RIGHT confounders were chosen needs per-treatment rules (FIX_PLAN Phase 3).
    if stats["method"] == "unadjusted_lm":
        issues.append(
            "no confounders were adjusted for, so the estimate is likely confounded"
        )
    # Fail closed: an adjusted estimate whose overlap couldn't be measured is not
    # trusted (a skipped check must never look like a passed one).
    if stats["method"] != "unadjusted_lm" and stats["overlap"] is None:
        issues.append("the overlap between the two groups could not be checked")
    if stats["overlap"] is not None and stats["overlap"] < config.MIN_OVERLAP:
        issues.append(
            f"only {stats['overlap']:.0%} of the data has comparable counterparts in the "
            f"other group (need {config.MIN_OVERLAP:.0%})"
        )
    return issues


def evaluator_node(state: CausalGraphState) -> dict:
    try:
        parsed = parse_output(state.get("sandbox_stdout") or "", state.get("n_rows") or 0)
    except Exception:
        out = record_failure(
            state, "evaluator", "eval_failed",
            message="The model's output failed validation, so it was discarded.",
        )
        return {**out, "sandbox_stdout": None}

    output = {
        "p_value": parsed["p_value"],
        "ate": parsed["ate"],
        "is_significant": parsed["p_value"] <= _SIGNIFICANCE_THRESHOLD,
        "std_error": parsed["std_error"],
        # 95% range; scripts/benchmark.py measures how often it holds the truth.
        "ci_low": parsed["ate"] - 1.96 * parsed["std_error"],
        "ci_high": parsed["ate"] + 1.96 * parsed["std_error"],
        "method": parsed["method"],
        "n_used": parsed["n_used"],
        "max_smd": parsed["max_smd"],
        # Balance is only meaningful when matching ran; None means N/A, not False.
        "balanced": (
            parsed["max_smd"] < _BALANCE_THRESHOLD if parsed["max_smd"] is not None else None
        ),
        "overlap": parsed["overlap"],
    }
    # Sensitivity to unobserved confounding, computed here in Python.
    point, ci = e_value(parsed["ate"], parsed["std_error"], parsed["outcome_sd"])
    if point is not None:
        output["e_value"] = point
        output["e_value_ci"] = ci
    issues = quality_issues(output)
    if issues:
        output["quality_issues"] = issues

    return {
        "statistical_output": output,
        "sandbox_stdout": None,
        "current_status": "evaluated",
    }
