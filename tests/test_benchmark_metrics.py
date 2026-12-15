"""The benchmark's metric math and gate (scripts/benchmark.py). Pure, no sandbox."""
from __future__ import annotations

import pandas as pd

from scripts.benchmark import gate, group_gate, metrics


def test_metrics_on_known_runs():
    runs = pd.DataFrame({
        "effect": [0.0, 0.0, 10.0, 10.0],
        "ate":    [0.5, -0.5, 12.0, 8.0],   # errors +0.5, -0.5, +2, -2 -> bias 0
        "se":     [1.0, 1.0, 1.5, 0.5],     # last run's range (7.02..8.98) misses 10
        "p":      [0.6, 0.01, 0.001, 0.2],  # one placebo false alarm; one real effect missed
        "naive":  [3.0, 3.0, 13.0, 13.0],
    })
    m = metrics(runs)
    assert m["bias"] == 0 and m["naive_bias"] == 3
    assert m["coverage"] == 0.75
    assert m["type1"] == 0.5 and m["power"] == 0.5 and m["sign_accuracy"] == 1


def test_gate_names_every_missed_target():
    ok = {"coverage": 0.95, "type1": 0.05, "abs_bias": 0.1, "sign_accuracy": 1.0,
          "power": 0.9, "failed_runs": 0}
    assert gate(ok) == []
    missed = gate({**ok, "coverage": 0.7, "failed_runs": 2})
    assert len(missed) == 2 and missed[0].startswith("coverage")


def test_refusal_scores():
    from scripts.eval_agent import refusal_scores

    # 2 of 3 bad questions declined; 1 of 3 good questions wrongly declined.
    m = refusal_scores(["completed", "declined", "completed"], ["declined", "declined", "failed"])
    assert m["refusal_precision"] == 2 / 3 and m["refusal_recall"] == 2 / 3
    assert m["over_refusal"] == 1 / 3


def test_one_bad_group_cannot_hide_behind_the_average():
    """What the first gate missed: 20% false alarms in one group, 5% on average."""
    good = pd.DataFrame({"shape": "straight", "strength": 0.5, "effect": 0.0, "ate": 0.1,
                         "se": 1.0, "p": 0.9, "naive": 5.0}, index=range(95))
    bad = good.head(5).assign(shape="curved", ate=3.0, p=0.001)
    runs = pd.concat([good, bad])
    assert metrics(runs)["type1"] <= 0.10 and metrics(runs)["coverage"] >= 0.90
    missed = group_gate(runs)
    assert len(missed) == 2 and all(m.startswith("curved, confounding 0.5") for m in missed)
    assert group_gate(good) == []
