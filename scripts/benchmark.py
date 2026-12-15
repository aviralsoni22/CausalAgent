"""Causal-accuracy benchmark (FIX_PLAN §4.A).

Runs the REAL estimator (estimator.R in the sandbox, via executor_node) and the
REAL output check (evaluator_node) on simulated data where the true effect is
known, then reports how often we get the right answer:

  bias, RMSE, 95% CI coverage, CI width, sign accuracy, type I error, power.

The data copies the shape of the shop data: a yes/no treatment, an order-value
outcome, and two confounders (a number like age, a category like region) that
push BOTH who gets treated and how much they spend. "naive bias" is what a plain
difference in means would get wrong, to show how much confounding there is to remove.
The gate judges the average AND each kind of data on its own.

    uv run python -m scripts.benchmark            # full grid
    uv run python -m scripts.benchmark --reps 2   # faster, noisier
    uv run python -m scripts.benchmark --gate     # exit 1 if a target is missed

Needs the sandbox: `docker compose up -d r_sandbox`. No AI, no database.
"""
from __future__ import annotations

import argparse
import itertools
import math
import sys
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

from app.agents.evaluator import evaluator_node
from app.agents.executor import executor_node
from app.core import config
from app.core.graph import initial_state
from app.core.observability import log_eval_run

EFFECTS = (0.0, 2.0, 5.0, 14.0)  # true effect in USD; 0 = placebo (no effect)
SIZES = (300, 1000, 3000, 30000)  # orders per dataset; a wrong model shape looks fine
                                  # on few rows and gets worse with more
CONFOUNDING = (0.5, 1.5)         # how strongly the confounders drive who is treated
# How age moves spending. curved: older customers spend disproportionately more;
# wavy: it rises and falls again. A straight-line adjustment can't capture either.
SHAPES = ("straight", "curved", "wavy")
NOISE_SD = 15.0                  # order-to-order spread in USD
REGION_SHIFT = {"NA": 0.6, "EU": 0.2, "APAC": -0.2, "LATAM": -0.6}

# Proposed CI gate. Not final until agreed (FIX_PLAN §4 "open question").
TARGETS = {
    "coverage": (">=", 0.90),       # the 95% range contains the truth
    "type1": ("<=", 0.10),          # placebos wrongly called significant (ideal 0.05)
    "abs_bias": ("<=", 0.50),       # USD, averaged over all runs
    "sign_accuracy": (">=", 0.95),  # direction right, for effects >= 5 USD
    "power": (">=", 0.80),          # effect detected, for effects >= 5 USD
    "failed_runs": ("<=", 0),       # sandbox or output-check failures
}
# Also required of EVERY shape x confounding group, so one bad kind of data can't hide
# behind the average. Looser: a group has few datasets (20 placebos at --reps 5).
GROUP_TARGETS = {"coverage": (">=", 0.85), "type1": ("<=", 0.15)}


def simulate(n: int, effect: float, strength: float, shape: str,
             rng: np.random.Generator) -> pd.DataFrame:
    """One dataset in the estimator's column contract: treatment, outcome, confounders."""
    age = rng.normal(0, 1, n)
    region = rng.choice(list(REGION_SHIFT), n)
    shift = np.array([REGION_SHIFT[r] for r in region])
    treated = rng.binomial(1, 1 / (1 + np.exp(-strength * (age + shift))))
    spend = 60 + 8 * age + 10 * shift + effect * treated + rng.normal(0, NOISE_SD, n)
    if shape == "curved":
        spend += 6 * np.maximum(age, 0) ** 2
    elif shape == "wavy":
        spend += 8 * np.sin(2 * age)
    return pd.DataFrame(
        {"treated": treated, "spend": spend.round(2), "age": age.round(3), "region": region}
    )


def estimate(df: pd.DataFrame, workdir: Path) -> dict | None:
    """Run the production executor + evaluator on ``df``; None if either fails."""
    path = workdir / f"bench_{uuid.uuid4().hex}.csv"
    df.to_csv(path, index=False)
    state = initial_state("benchmark", "benchmark")
    state.update(data_file_path=str(path), n_rows=len(df))
    for node, ok in ((executor_node, "executed"), (evaluator_node, "evaluated")):
        state.update(node(state))
        if state["current_status"] != ok:
            return None
    return state["statistical_output"]


def metrics(runs: pd.DataFrame) -> dict:
    """Accuracy metrics over finished runs (columns: effect, ate, se, p, naive)."""
    err = runs.ate - runs.effect
    big = runs[runs.effect >= 5]
    placebo = runs[runs.effect == 0]
    return {
        "bias": err.mean(),
        "abs_bias": abs(err.mean()),
        "rmse": math.sqrt((err**2).mean()),
        "naive_bias": (runs.naive - runs.effect).mean(),
        "coverage": (err.abs() <= 1.96 * runs.se).mean(),
        "ci_width": (2 * 1.96 * runs.se).mean(),
        "sign_accuracy": (big.ate > 0).mean() if len(big) else float("nan"),
        "power": (big.p <= 0.05).mean() if len(big) else float("nan"),
        "type1": (placebo.p <= 0.05).mean() if len(placebo) else float("nan"),
    }


def gate(result: dict, targets: dict = TARGETS) -> list[str]:
    """Targets missed, as readable lines (empty = pass)."""
    missed = []
    for name, (op, target) in targets.items():
        value = result[name]
        ok = value >= target if op == ">=" else value <= target
        if not ok:
            missed.append(f"{name} = {value:.3f}, target {op} {target}")
    return missed


def group_gate(runs: pd.DataFrame) -> list[str]:
    """Targets missed by any single shape x confounding group."""
    return [
        f"{shape}, confounding {strength}: {line}"
        for (shape, strength), grp in runs.groupby(["shape", "strength"])
        for line in gate(metrics(grp), GROUP_TARGETS)
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--reps", type=int, default=5, help="datasets per grid cell")
    ap.add_argument("--seed", type=int, default=20261213)
    ap.add_argument("--gate", action="store_true", help="exit 1 if a target is missed")
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    cells = list(itertools.product(EFFECTS, SIZES, CONFOUNDING, SHAPES, range(args.reps)))
    print(f"Benchmark: {len(cells)} datasets, real estimator via {config.R_SANDBOX_URL}\n")

    rows, failed, inconclusive, t0 = [], 0, 0, time.time()
    with tempfile.TemporaryDirectory() as tmp:
        for i, (effect, n, strength, shape, _) in enumerate(cells, 1):
            df = simulate(n, effect, strength, shape, rng)
            out = estimate(df, Path(tmp))
            if out is None:
                failed += 1
                continue
            inconclusive += bool(out.get("quality_issues"))
            naive = df.spend[df.treated == 1].mean() - df.spend[df.treated == 0].mean()
            rows.append({"effect": effect, "n": n, "strength": strength, "shape": shape,
                         "ate": out["ate"],
                         "se": out["std_error"], "p": out["p_value"], "naive": naive,
                         "method": out["method"]})
            if i % 20 == 0:
                print(f"  {i}/{len(cells)} done ({time.time() - t0:.0f}s)")

    runs = pd.DataFrame(rows)
    print(f"\n{'true effect':>11} | {'runs':>4} | {'bias':>6} | {'naive bias':>10} | "
          f"{'coverage':>8} | {'CI width':>8} | detected")
    for effect, grp in runs.groupby("effect"):
        m = metrics(grp)
        detected = (grp.p <= 0.05).mean()
        label = "type I" if effect == 0 else "power"
        print(f"{effect:>11.1f} | {len(grp):>4} | {m['bias']:>+6.2f} | {m['naive_bias']:>+10.2f} | "
              f"{m['coverage']:>8.0%} | {m['ci_width']:>8.2f} | {detected:.0%} ({label})")

    for (shape, strength), grp in runs.groupby(["shape", "strength"]):
        m = metrics(grp)
        print(f"{shape + ' ' + str(strength):>12} | {len(grp):>4} | {m['bias']:>+6.2f} | {m['naive_bias']:>+10.2f} | "
              f"{m['coverage']:>8.0%} | {m['ci_width']:>8.2f} | type I {m['type1']:.0%}")

    result = {**metrics(runs), "failed_runs": failed, "inconclusive_rate": inconclusive / len(cells)}
    print(f"\nOverall: bias {result['bias']:+.2f} USD (naive {result['naive_bias']:+.2f}), "
          f"RMSE {result['rmse']:.2f}, coverage {result['coverage']:.0%}, "
          f"type I {result['type1']:.0%}, power {result['power']:.0%} (effects >= 5), "
          f"sign {result['sign_accuracy']:.0%}, failed {failed}, "
          f"inconclusive {result['inconclusive_rate']:.0%}")
    print("Methods used:", runs.method.value_counts().to_dict())

    if log_eval_run("benchmark", {"reps": args.reps, "seed": args.seed, "datasets": len(cells)},
                    result):
        print("Logged to MLflow.")

    missed = gate(result) + group_gate(runs)
    print("\nGate:", "PASS" if not missed else "FAIL\n  " + "\n  ".join(missed))
    return 1 if (args.gate and missed) else 0


if __name__ == "__main__":
    sys.exit(main())
