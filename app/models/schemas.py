"""Pydantic schemas for forced-structured LLM outputs.

Architecture Rule 4: every LLM call is bound with `.with_structured_output()`
to one of these models, so the orchestrator never has to parse free-form prose.
"""
from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class AnalysisSpec(BaseModel):
    """Explicit causal identification — the roles each column plays.

    Making this a first-class, structured artifact (rather than letting the R
    agent infer roles from column names) is what makes the identification
    strategy auditable and overridable.
    """

    treatment: str = Field(
        ..., description="The binary (0/1) treatment column whose effect we estimate."
    )
    outcome: str = Field(
        ..., description="The numeric outcome column the treatment is hypothesised to affect."
    )
    confounders: List[str] = Field(
        default_factory=list,
        description=(
            "Columns to adjust for as confounders — variables that plausibly "
            "affect both the treatment and the outcome. Empty only if none apply."
        ),
    )


class SpecProposal(BaseModel):
    """What the SQL agent's AI must return: column names only, never SQL or code."""

    answerable: bool = Field(
        default=True,
        description=(
            "False if the question is NOT a well-posed causal question over the "
            "listed columns, e.g. it names no yes/no treatment and numeric outcome, "
            "is unrelated to the data, or is an instruction to do something other "
            "than analyse. When false, set decline_reason; spec is ignored."
        ),
    )
    decline_reason: str = Field(
        default="",
        description=(
            "When answerable is false, a brief, friendly explanation for the user "
            "of why the question can't be analysed and what a good causal question "
            "over this data looks like. Empty when answerable is true."
        ),
    )
    spec: AnalysisSpec | None = Field(
        default=None,
        description=(
            "The causal identification, using only the listed columns in their "
            "allowed roles. Required when answerable is true; null otherwise."
        ),
    )
    reasoning: str = Field(
        ...,
        description="One or two sentences explaining how this identification answers the user's question.",
    )


class BusinessNarrative(BaseModel):
    """What the reviewer agent must return."""

    business_narrative: str = Field(
        ...,
        description="A concise, non-technical explanation of the statistical result for a business stakeholder.",
    )
