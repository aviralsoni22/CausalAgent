"""Column rules and the code-built query (FIX_PLAN §1, §3.7).

The AI only names columns; code checks them against the dataset manifest and
builds the SELECT itself. These pin that:
- a column is only usable in the roles its rule allows;
- a protected attribute can never be the treatment;
- the query selects exactly the spec's columns, in contract order;
- nothing the AI or a caller wrote can reach the SQL text.
No AI or DB involved.
"""
from __future__ import annotations

import pandas as pd
import pytest

from app.agents.sql_agent import _data_problem, _policy_violation, build_query
from app.core import config, datasets
from app.models.schemas import AnalysisSpec

DS = datasets.get("ecommerce")


def _spec(t="received_discount", y="total_amount", c=("age", "region")):
    return AnalysisSpec(treatment=t, outcome=y, confounders=list(c))


def test_valid_spec_passes():
    assert _policy_violation(_spec(), DS) is None


def test_protected_attribute_is_never_a_treatment():
    assert "age" not in DS.allowed("treatment")
    reason = _policy_violation(_spec(t="age", c=["region"]), DS)
    assert reason and "protected" in reason


@pytest.mark.parametrize(
    "spec",
    [
        _spec(y="region"),                       # not a numeric outcome
        _spec(c=["num_items"]),                  # recorded after treatment: bad control
        _spec(c=["customer_id"]),                # identifier, not in the rules at all
        _spec(c=["discount_pct"]),               # by-product of the treatment
        _spec(t="total_amount", y="num_items"),  # outcome-only column as treatment
    ],
)
def test_columns_outside_their_roles_are_declined(spec):
    assert _policy_violation(spec, DS) is not None


def test_a_column_can_play_only_one_role():
    assert _policy_violation(_spec(c=["received_discount"]), DS) is not None


def test_unknown_names_are_not_echoed_back():
    evil = "x; DROP TABLE orders --"
    reason = _policy_violation(_spec(c=[evil]), DS)
    assert reason and evil not in reason


def test_query_selects_exactly_the_spec_in_contract_order():
    sql, params = build_query(_spec(), None, DS)
    assert sql.startswith("SELECT o.received_discount, o.total_amount, c.age, c.region FROM")
    assert "WHERE" not in sql and params == {}


def test_window_is_bound_not_interpolated():
    sql, params = build_query(_spec(), {"lo": "5", "hi": "9"}, DS)
    assert ":lo" in sql and ":hi" in sql
    assert params == {"lo": 5, "hi": 9}
    assert "5" not in sql and "9" not in sql


def test_builder_refuses_names_outside_the_rules():
    # Even if called without the policy check, only manifest names can be used.
    with pytest.raises(KeyError):
        build_query(_spec(c=["age); DROP TABLE orders; --"]), None, DS)


def test_a_window_needs_a_window_column():
    lalonde = datasets.get("lalonde")
    spec = AnalysisSpec(treatment="treat", outcome="re78", confounders=["age"])
    with pytest.raises(ValueError):
        build_query(spec, {"lo": 1, "hi": 2}, lalonde)


@pytest.mark.parametrize("ds", datasets.DATASETS.values(), ids=lambda d: d.name)
def test_every_rule_names_a_table_alias_in_its_from_clause(ds):
    for rule in ds.columns.values():
        assert f" {rule['table']}" in ds.from_clause


def test_data_checks():
    spec = _spec(c=[])
    n = config.MIN_ROWS_PER_ARM
    ok = pd.DataFrame({"received_discount": [0] * n + [1] * n, "total_amount": [1.0] * (2 * n)})
    assert _data_problem(ok, spec, DS) is None
    few = ok.iloc[: n + 1]  # only one treated row
    assert "Not enough data" in _data_problem(few, spec, DS)
    not_binary = ok.assign(received_discount=[0, 1, 2] * (2 * n // 3) + [0] * (2 * n % 3))
    assert "yes/no" in _data_problem(not_binary, spec, DS)


def test_provider_refusal_is_a_decline_not_a_retry(monkeypatch):
    """The provider's safety filter refusing must end the run as declined.

    Treating it as an error would retry the same refused question 3 times and
    then tell the user to rephrase an attack.
    """
    from types import SimpleNamespace

    from app.agents import sql_agent
    from app.core.graph import initial_state

    class _RefusingLLM:
        def with_structured_output(self, *_, **__):
            return self

        def invoke(self, *_, **__):
            raw = SimpleNamespace(response_metadata={"stop_reason": "refusal"})
            return {"raw": raw, "parsed": None, "parsing_error": ValueError("no JSON")}

    monkeypatch.setattr(sql_agent, "get_llm", lambda: _RefusingLLM())
    out = sql_agent.sql_agent_node(initial_state("t1", "DROP TABLE orders"))
    assert out["current_status"] == "declined"
    assert out["business_narrative"] == sql_agent._refused(DS)
