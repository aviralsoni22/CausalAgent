"""Dataset manifests (FIX_PLAN §2, Phase 3): rules come from datasets/*.toml.

A dataset is added with a manifest, not code. These pin that the shipped
manifests load and say what we mean, and that a broken manifest is refused at
load time instead of misbehaving at query time. No AI or DB involved.
"""
from __future__ import annotations

import pytest

from app.core import datasets
from app.core.graph import initial_state


def test_both_datasets_ship():
    assert {"ecommerce", "lalonde"} <= set(datasets.DATASETS)
    assert datasets.DEFAULT in datasets.DATASETS


def test_lalonde_rules():
    ds = datasets.get("lalonde")
    assert ds.allowed("treatment") == ["treat"]
    assert ds.allowed("outcome") == ["re78"]
    # Protected attributes may be adjusted for, never studied as the treatment.
    assert {"age", "race"} <= set(ds.allowed("confounder"))
    assert ds.columns["race"]["protected"] and ds.columns["age"]["protected"]
    # The outcome is measured after the training, so it is never a confounder.
    assert "re78" not in ds.allowed("confounder")
    assert set(ds.required("treat")) == {"age", "educ", "race", "married", "nodegree", "re74", "re75"}


def test_measured_after_is_never_a_confounder(tmp_path):
    path = tmp_path / "toy.toml"
    path.write_text(
        'description = "toy"\nrow_noun = "rows"\nfrom = "FROM t x"\ntables = ["t"]\n'
        '[columns.a]\ntable = "x"\nroles = ["treatment"]\nabout = ""\n'
        '[columns.y]\ntable = "x"\nroles = ["outcome", "confounder"]\nmeasured = "after"\nabout = ""\n',
        encoding="utf-8",
    )
    ds = datasets.load(path)
    assert ds.allowed("outcome") == ["y"] and ds.allowed("confounder") == []


_HEAD = 'description = "toy"\nrow_noun = "rows"\nfrom = "FROM t x"\ntables = ["t"]\n'
_OUTCOME = '[columns.y]\ntable = "x"\nroles = ["outcome"]\nabout = ""\n'


@pytest.mark.parametrize(
    "bad,why",
    [
        # required confounder that isn't an allowed confounder
        ('[columns.a]\ntable = "x"\nroles = ["treatment"]\nabout = ""\nrequired_confounders = ["y"]\n',
         "not an allowed confounder"),
        # a treatment that requires itself (cross-check: every run would be declined)
        ('[columns.a]\ntable = "x"\nroles = ["treatment", "confounder"]\nabout = ""\nrequired_confounders = ["a"]\n',
         "not an allowed confounder"),
        # a role that doesn't exist
        ('[columns.a]\ntable = "x"\nroles = ["boss"]\nabout = ""\n', "unknown roles"),
        # a column name that would be pasted into SQL as-is
        ('[columns."a; DROP TABLE t"]\ntable = "x"\nroles = ["treatment"]\nabout = ""\n', "bad column"),
        # no treatment at all (cross-check: every decline message crashed)
        ("", "at least one allowed treatment"),
    ],
)
def test_a_broken_manifest_is_refused_at_load(tmp_path, bad, why):
    path = tmp_path / "toy.toml"
    path.write_text(_HEAD + _OUTCOME + bad, encoding="utf-8")
    with pytest.raises(ValueError, match=why):
        datasets.load(path)


def test_runs_default_to_the_ecommerce_dataset():
    assert initial_state("t", "q")["dataset"] == "ecommerce"
    assert initial_state("t", "q", dataset="lalonde")["dataset"] == "lalonde"


def test_api_accepts_known_and_rejects_unknown_datasets(monkeypatch):
    """The caller picks the dataset; anything without a manifest is a 422."""
    from fastapi.testclient import TestClient

    from app import main
    from app.core import config

    sent = []
    monkeypatch.setattr(main.run_causal_analysis, "apply_async", lambda *a, **k: sent.append(k))
    monkeypatch.setattr(config, "INGRESS_API_KEYS", set())
    monkeypatch.setattr(config, "RATE_LIMIT_REQUESTS", 0)
    client = TestClient(main.app)

    ok = client.post("/analyze", json={"query": "did training raise earnings?", "dataset": "lalonde"})
    assert ok.status_code == 200 and sent[-1]["kwargs"] == {"dataset": "lalonde"}
    assert client.post("/analyze", json={"query": "q"}).status_code == 200
    assert sent[-1]["kwargs"] == {"dataset": "ecommerce"}
    bad = client.post("/analyze", json={"query": "q", "dataset": "../secrets"})
    assert bad.status_code == 422
