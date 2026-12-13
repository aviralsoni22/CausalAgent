"""Execution node.

The only bridge to the isolated R sandbox. It sends the fixed, human-written
estimator (``estimator.R``) plus the extracted CSV to the sandbox's ``/execute``
endpoint (Rule 3: R runs only in the container) and keeps R's stdout for the
evaluator. The AI never writes the R that runs here (FIX_PLAN §3.1).

R's stderr can echo data values, so it never goes into the state, a prompt or
the API: it is logged at DEBUG only, and the state gets a code-written message.
"""
from __future__ import annotations

import base64
import logging
from pathlib import Path

import requests

from app.agents.feedback import _redact, record_failure
from app.core import config
from app.core.state import CausalGraphState

logger = logging.getLogger(__name__)

ESTIMATOR_R = (Path(__file__).parent / "estimator.R").read_text(encoding="utf-8")

# Reused across tasks in a worker process so we get HTTP keep-alive instead of a
# fresh TCP handshake to the sandbox on every execution.
_session = requests.Session()


def executor_node(state: CausalGraphState) -> dict:
    # A missing/unreadable CSV is not something a retry of the same call fixes
    # often, but it is infrastructure, so it uses the bounded transient budget.
    try:
        csv_path = Path(state["data_file_path"])
        data_content_b64 = base64.b64encode(csv_path.read_bytes()).decode("ascii")
    except Exception:
        return record_failure(
            state, "executor", "exec_failed_transient",
            message="Could not read the extracted data file.",
        )

    payload = {
        "r_script": ESTIMATOR_R,
        "data_filename": csv_path.name,
        "data_content_b64": data_content_b64,
    }

    # Sandbox unreachable, timeout, 5xx or a non-JSON body: infrastructure, retry.
    try:
        resp = _session.post(
            f"{config.R_SANDBOX_URL}/execute", json=payload, timeout=config.R_SANDBOX_TIMEOUT
        )
        resp.raise_for_status()
        body = resp.json()
    except (requests.RequestException, ValueError):
        return record_failure(
            state, "executor", "exec_failed_transient",
            message="The analysis sandbox could not be reached.",
        )

    if not body.get("success"):
        logger.debug(
            "R exit %r, stderr (redacted): %s",
            body.get("returncode"), _redact(str(body.get("stderr", ""))[-2000:]),
        )
        return record_failure(
            state, "executor", "exec_failed_script",
            message="The statistical model failed on this data.",
        )

    return {
        "r_script": ESTIMATOR_R,
        "sandbox_stdout": str(body.get("stdout", "")),
        "current_status": "executed",
    }
