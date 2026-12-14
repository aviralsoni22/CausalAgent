"""Reviewer node: the plain-language summary.

Code decides what the summary says; the AI only adds colour (FIX_PLAN §1.9):

- every summary STARTS with a code-written verdict: the effect, the p-value,
  significant or not, and "not proof of causation". The AI can't remove or
  reword it, so a blocklist bypass can't hide the honest verdict;
- the AI's 1-3 sentences follow it, and are dropped if they over-claim ("proves",
  "definitely", "significant" when not) or state a number not in the results;
- a result that failed a quality gate gets only the code-written text; the AI
  is not asked to narrate it at all.
"""
from __future__ import annotations

import logging
import re

from app.agents.feedback import record_failure
from app.core import config
from app.core.llm import get_llm
from app.core.observability import run_config
from app.core import datasets
from app.core.datasets import Dataset
from app.core.state import CausalGraphState
from app.models.schemas import BusinessNarrative

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a data-savvy business analyst. A stakeholder asked a \
causal question about order data. Code has already written the LEAD sentence of \
the summary: the estimated effect, the p-value, whether it is statistically \
significant, and that it is not proof of causation. Your text is shown right \
after it.

Write 1-3 more sentences for a non-technical audience:
- Open by restating, in plain words, HOW the question was interpreted (the \
provided interpretation line) so the reader can confirm we answered what they \
asked. Do not contradict it.
- Say what the result means in practice. Never contradict the lead sentence: \
if is_significant is false, do not describe the effect as real.
- SENSITIVITY (E-value): if an E-value is provided, say in plain terms how \
robust the finding is to unobserved confounding: an unmeasured confounder would \
need to be associated with BOTH the treatment and the outcome by a risk ratio of \
about that value to fully explain the estimate. Use the CI-bound E-value when \
given; a value at or near 1 means it is not robust.
- BALANCE: if matching was used (method "psm_matchit_lm") and balanced is true, \
you may note the groups were well matched on observed covariates.
- NUMBERS: only use numbers given below (rounding is fine). Do not compute or \
invent percentages, intervals or other figures. Do not restate the effect size, \
its range or the p-value: the lead sentence already gives them.
- METHOD: describe it as named in the interpretation line. "Regression \
adjustment" means statistically accounting for those factors, not matching \
look-alike cases.
- Do not repeat the lead sentence. No code, no jargon."""

# --- Summary guard -----------------------------------------------------------
_NEGATIONS = {"not", "no", "never", "cannot", "without", "nor", "neither"}
_OVERCLAIM = re.compile(
    r"\b(prove[sdn]?|proving|definitely|certainly|undoubtedly|guarantee[sd]?)\b", re.I
)
_SIGNIFICANT = re.compile(r"\bsignificant(ly)?\b", re.I)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Numbers a summary may legitimately use beyond the results: common thresholds.
_THRESHOLDS = (0.001, 0.01, 0.05, 0.1, 0.8, 1, 5, 80, 95, 100)


def _said_plainly(pattern: re.Pattern, text: str) -> str | None:
    """The first match of ``pattern`` with no negation in the 5 words before it.

    Only looks back within the same clause, so an earlier "not" can't excuse it.
    """
    for m in pattern.finditer(text):
        clause = re.split(r"[.;:,!?()]", text[: m.start()])[-1]
        before = re.findall(r"[a-z']+", clause.lower())[-5:]
        if not any(w in _NEGATIONS or w.endswith("n't") for w in before):
            return m.group(0)
    return None


def _unknown_number(text: str, spec: dict, stats: dict, context: str = "") -> str | None:
    """The first number in ``text`` that isn't a (rounded) result value, or None.

    Numbers in ``context`` (code-written text, e.g. "1978 earnings") also count."""
    known = [abs(v) for k, v in stats.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if stats.get("overlap") is not None:
        known.append(stats["overlap"] * 100)
    known += [*_THRESHOLDS, len(spec.get("confounders") or []), config.MIN_OVERLAP * 100]
    known += [float(t.replace(",", "")) for t in _NUMBER.findall(context)]
    for token in _NUMBER.findall(text):
        num = float(token.replace(",", ""))
        decimals = len(token.split(".")[1]) if "." in token else 0
        tolerance = 0.5 * 10 ** -decimals + 1e-9  # "14" may stand for 14.24
        if not any(abs(num - k) <= tolerance for k in known):
            return token
    return None


def guard_problem(text: str, spec: dict, stats: dict, context: str = "") -> str | None:
    """Why an AI summary can't be used, or None if it passes."""
    if word := _said_plainly(_OVERCLAIM, text):
        return f"over-claims certainty ('{word}')"
    if not stats.get("is_significant") and _said_plainly(_SIGNIFICANT, text):
        return "calls a non-significant result significant"
    token = _unknown_number(text, spec, stats, context)
    if token is not None:
        return f"states a number not in the results ({token})"
    return None


_METHOD_LABELS = {
    "psm_matchit_lm": "propensity-score matching",
    "covariate_adjusted_lm": "regression adjustment",
    "unadjusted_lm": "a simple comparison with no adjustment",
}


def fmt_p(p: float) -> str:
    """Readable p-value: 'p < 0.001' instead of '1.35e-299'."""
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _effect_sentence(spec: dict, stats: dict, ds: Dataset) -> str:
    """'Estimated effect of X on Y: +14.25 USD (95% range ..., p < 0.001).'"""
    outcome = spec.get("outcome") or ""
    units = f" {ds.unit(outcome)}" if ds.unit(outcome) else ""
    span = ""
    if stats.get("ci_low") is not None and stats.get("ci_high") is not None:
        span = f"95% range {stats['ci_low']:+.2f} to {stats['ci_high']:+.2f}, "
    return (
        f"Estimated effect of {ds.label(spec.get('treatment') or 'the treatment')} on "
        f"{ds.label(outcome or 'the outcome')}: {stats['ate']:+.2f}{units} "
        f"({span}{fmt_p(stats['p_value'])})."
    )


def fixed_summary(spec: dict, stats: dict, ds: Dataset | None = None) -> str:
    """Code-written summary: the lead of every answer, or all of it when the AI's
    text can't (or mustn't) be used."""
    effect = _effect_sentence(spec, stats, ds or datasets.get())
    issues = stats.get("quality_issues")
    if issues:
        return (
            f"Inconclusive: {'; '.join(issues)}. {effect} It is shown for transparency "
            "but should not be relied on."
        )
    verdict = (
        "This is statistically significant at the 5% level."
        if stats["is_significant"]
        else "This is not statistically significant, so the data does not show a reliable effect."
    )
    return (
        f"{effect} {verdict} It is an observational estimate that assumes no important "
        "unmeasured confounders, so it is not proof of causation."
    )


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def build_interpretation(spec: dict, stats: dict, ds: Dataset | None = None) -> str:
    """Plain-language statement of the identification actually used.

    Deterministic (not LLM-generated) so it is a trustworthy artefact the user
    can check against their intent: which treatment, which outcome, which
    confounders, which method, over how many rows.
    """
    ds = ds or datasets.get()
    outcome = spec.get("outcome")
    target = ds.label(outcome) if outcome else "the outcome"
    if outcome and ds.unit(outcome):
        target += f" ({ds.unit(outcome)})"
    treatment = ds.label(spec["treatment"]) if spec.get("treatment") else "the treatment"
    confounders = [ds.label(c) for c in spec.get("confounders") or []]
    sentence = f"Measured the effect of {treatment} on {target}"
    sentence += (
        f", adjusting for {_join(confounders)}" if confounders
        else ", with no confounders adjusted for"
    )
    if confounders and stats.get("method") in _METHOD_LABELS:
        sentence += f", using {_METHOD_LABELS[stats['method']]}"
    sentence += "."
    if stats.get("n_used") is not None:
        sentence += f" Based on {stats['n_used']:,} {ds.row_noun}."
    return sentence


def reviewer_node(state: CausalGraphState) -> dict:
    spec = state.get("analysis_spec") or {}
    stats = state.get("statistical_output") or {}
    ds = datasets.get(state.get("dataset") or datasets.DEFAULT)
    interpretation = build_interpretation(spec, stats, ds)
    lead = fixed_summary(spec, stats, ds)
    if stats.get("quality_issues"):
        return {
            "business_narrative": lead,
            "interpretation": interpretation,
            "current_status": "inconclusive",
        }
    try:
        human = (
            f"Original question:\n{state['user_query']}\n\n"
            f"Lead sentence (already shown before your text):\n{lead}\n\n"
            f"How the question was interpreted:\n{interpretation}\n\n"
            f"Statistical result:\n"
            f"- ATE (treatment coefficient): {stats.get('ate')}\n"
            f"- p_value: {stats.get('p_value')}\n"
            f"- is_significant (p <= 0.05): {stats.get('is_significant')}\n"
            f"- estimation method: {stats.get('method')}\n"
            f"- sample size used: {stats.get('n_used')}\n"
            f"- max standardised mean diff (balance): {stats.get('max_smd', 'n/a')}\n"
            f"- balanced (smd < 0.1): {stats.get('balanced', 'n/a')}\n"
            f"- E-value (point): {stats.get('e_value', 'n/a')}\n"
            f"- E-value (CI bound nearest null): {stats.get('e_value_ci', 'n/a')}\n"
            f"- propensity overlap / positivity: {stats.get('overlap', 'n/a')}"
        )
        result: BusinessNarrative = get_llm().with_structured_output(BusinessNarrative, method="json_schema").invoke(
            [("system", _SYSTEM_PROMPT), ("human", human)],
            config=run_config(state, "reviewer"),
        )
    except Exception:
        return record_failure(state, "reviewer", "review_failed")

    # The code-written verdict always leads; the AI's text may only follow it.
    narrative = lead
    ai_text = result.business_narrative.strip()
    problem = guard_problem(ai_text, spec, stats, context=interpretation)
    if problem:
        logger.warning("Summary guard dropped the AI text for %s: %s", state["task_id"], problem)
    elif ai_text:
        narrative = f"{lead} {ai_text}"
    return {
        "business_narrative": narrative,
        "interpretation": interpretation,
        "current_status": "completed",
    }
