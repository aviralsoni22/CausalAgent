"""Anthropic LLM factory.

A single place that constructs the chat model so every agent shares identical
configuration. Agents call `get_llm()` and then `.with_structured_output(...)`
to satisfy Architecture Rule 4 (all LLM outputs forced into Pydantic schemas).
"""
from __future__ import annotations

from functools import lru_cache

from langchain_anthropic import ChatAnthropic

from app.core import config


@lru_cache(maxsize=1)
def get_llm() -> ChatAnthropic:
    """Return a process-wide singleton chat model.

    No `temperature`: current Claude models reject it (400). Reproducibility no
    longer depends on it anyway - code builds the SQL and the R estimator is a
    fixed file, so the LLM only picks columns and writes a guarded summary.
    Callers must use `with_structured_output(..., method="json_schema")`: the
    default forced-tool-call mode is also rejected by current models.
    """
    if not config.ANTHROPIC_API_KEY:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Add it to your .env before running agents."
        )
    return ChatAnthropic(
        model=config.ANTHROPIC_MODEL,
        api_key=config.ANTHROPIC_API_KEY,
        max_tokens=4096,
        timeout=120,
        # Explicit, not inherited: the SDK retries transient failures (429, 5xx,
        # timeouts) with exponential backoff. Permanent errors (auth/bad-request)
        # are not retried here and are caught + failed-fast in feedback.py.
        max_retries=2,
    )
