"""HTTP client + formatting for chat adapters.

Kept free of any Discord import so the request/poll/format logic is unit-testable
on its own. The adapter talks only to the ingress (``/analyze`` + ``/status``);
it never imports the worker or the pipeline.
"""
from __future__ import annotations

import requests

from app.core import config
from app.sim import effects


def pinned_spec(treatment: str | None) -> dict | None:
    """Build an explicit identification for a known demo treatment.

    Pinning makes a demo run deterministic — the agent estimates exactly this
    treatment with its true confounder, instead of inferring identification from
    the question. Returns None for free-form questions.
    """
    if not treatment or treatment not in effects.TRUE_EFFECTS:
        return None
    return {
        "treatment": treatment,
        "outcome": "total_amount",
        "confounders": [effects.CONFOUNDER[treatment]],
    }


def _auth_headers() -> dict:
    """Present the ingress API key when one is configured; empty otherwise."""
    return {"X-API-Key": config.INGRESS_API_KEY} if config.INGRESS_API_KEY else {}


def submit_analysis(
    query: str, spec: dict | None = None, base_url: str | None = None, timeout: float = 10.0
) -> str:
    base = base_url or config.API_BASE_URL
    payload: dict = {"query": query}
    if spec:
        payload["spec"] = spec
    resp = requests.post(
        f"{base}/analyze", json=payload, headers=_auth_headers(), timeout=timeout
    )
    resp.raise_for_status()
    return resp.json()["task_id"]


def fetch_status(task_id: str, base_url: str | None = None, timeout: float = 10.0) -> dict:
    base = base_url or config.API_BASE_URL
    resp = requests.get(
        f"{base}/status/{task_id}", headers=_auth_headers(), timeout=timeout
    )
    resp.raise_for_status()
    return resp.json()


def is_terminal(status: dict) -> bool:
    return status.get("state") in ("SUCCESS", "FAILURE")


def stage_label(status: dict) -> str:
    """A human label for the current poll state, preferring the worker's stage."""
    progress = status.get("progress")
    if isinstance(progress, dict) and progress.get("stage"):
        return progress["stage"]
    return {"PENDING": "queued", "STARTED": "working", "PROGRESS": "working"}.get(
        status.get("state", ""), "working"
    )


def summarize_result(result: dict) -> dict:
    """Project a public_result into adapter-ready, display-safe fields.

    No separate numbers line: the code-written lead of the narrative already
    states the effect, its unit, the 95% range and a readable p-value.
    """
    error = None
    if result.get("errors"):
        error = "This run hit an issue — the summary above may be a fallback message."

    return {
        "narrative": result.get("business_narrative"),
        "interpretation": result.get("interpretation"),
        "error": error,
    }
