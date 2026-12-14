"""Dataset manifests (FIX_PLAN §2): one TOML file per dataset in ``datasets/``.

A manifest holds everything the pipeline knows about a dataset: how its tables
join, what one row is, and the column rules the code enforces (FIX_PLAN §1).
Adding a dataset means adding a manifest (plus its data), not code. Manifests are
operator-written config, loaded and checked once at import; the AI never writes
them and never chooses which one is used.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "datasets"
DEFAULT = "ecommerce"
ROLES = {"treatment", "outcome", "confounder"}


@dataclass(frozen=True)
class Dataset:
    name: str
    description: str        # what the AI is told the data is
    row_noun: str           # plural word for one row: "orders", "people"
    from_clause: str        # FROM ... JOIN ... the query is built on
    tables: tuple[str, ...]  # what the read-only role may SELECT
    window_column: str | None
    seed_csv: str | None
    columns: dict[str, dict]

    def allowed(self, role: str) -> list[str]:
        """Columns usable in ``role``. Protected columns are never the treatment;
        columns measured after the treatment are never a confounder."""
        return [
            name for name, rule in self.columns.items()
            if role in rule["roles"]
            and not (role == "treatment" and rule.get("protected"))
            and not (role == "confounder" and rule.get("measured") == "after")
        ]

    def required(self, treatment: str) -> list[str]:
        """Confounders the code always adjusts for when ``treatment`` is studied."""
        return list(self.columns.get(treatment, {}).get("required_confounders", []))

    def label(self, col: str) -> str:
        """Plain name for people; falls back to the column name."""
        return self.columns.get(col, {}).get("label", col)

    def unit(self, col: str) -> str:
        """Unit an effect on ``col`` is reported in ('' if none)."""
        return self.columns.get(col, {}).get("unit", "")


def load(path: Path) -> Dataset:
    """Parse and check one manifest. Raises ValueError on anything inconsistent."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    columns = raw["columns"]
    for name, rule in columns.items():
        rule["roles"] = set(rule["roles"])
        # Names and aliases are pasted into SQL, so they must be plain identifiers.
        if not (name.isidentifier() and rule["table"].isidentifier()):
            raise ValueError(f"{path.name}: bad column or table name {name!r}")
        if not rule["roles"] or not rule["roles"] <= ROLES:
            raise ValueError(f"{path.name}: {name} has unknown roles {rule['roles']}")
        if rule.get("measured", "before") not in ("before", "after"):
            raise ValueError(f"{path.name}: {name} measured must be 'before' or 'after'")
    ds = Dataset(
        name=path.stem,
        description=raw["description"],
        row_noun=raw["row_noun"],
        from_clause=raw["from"],
        tables=tuple(raw["tables"]),
        window_column=raw.get("window_column"),
        seed_csv=raw.get("seed_csv"),
        columns=columns,
    )
    if not all(t.isidentifier() for t in ds.tables):
        raise ValueError(f"{path.name}: bad table name in {ds.tables}")
    # Every decline message suggests a question built from these, and a dataset
    # without both can't answer anything anyway.
    if not ds.allowed("treatment") or not ds.allowed("outcome"):
        raise ValueError(f"{path.name}: needs at least one allowed treatment and outcome")
    for col in columns:
        for need in ds.required(col):
            # Requiring itself would put one column in two roles: every run declined.
            if need == col or need not in ds.allowed("confounder"):
                raise ValueError(f"{path.name}: {col} requires {need!r}, not an allowed confounder")
    return ds


DATASETS: dict[str, Dataset] = {p.stem: load(p) for p in sorted(DIR.glob("*.toml"))}


def get(name: str = DEFAULT) -> Dataset:
    """The named dataset; KeyError if there is no such manifest."""
    return DATASETS[name]
