"""The canonical e-commerce data-mart schema and the column rules the code enforces.

Shared by (a) the SQL agent, which shows the AI only the columns in ``COLUMNS``
and builds the query itself, and (b) ``scripts/seed_db.py``, which uses ``DDL``
to create a runnable local database.
"""
from __future__ import annotations

# The only tables a query may touch, and how they join. One row per order.
FROM_CLAUSE = "FROM orders o JOIN customers c ON o.customer_id = c.customer_id"

# Column rules (FIX_PLAN §1). The AI may only name columns listed here, and only
# in the roles listed. Everything else is invisible to it: ids (identifiers),
# dates (not modelled), discount_pct (a by-product of the treatment, so it would
# perfectly predict it), marketing_exposures (not one row per order; Phase 3).
#   table     - alias in FROM_CLAUSE
#   roles     - treatment / outcome / confounder
#   protected - a protected attribute: never allowed as the treatment
#   about     - the description the AI sees
#   label     - plain name shown to people (summaries, chat answers)
#   unit      - outcomes only: the unit an effect is reported in
COLUMNS: dict[str, dict] = {
    "received_discount": {"table": "o", "roles": {"treatment", "confounder"},
                          "about": "1 if a discount was applied to the order, else 0",
                          "label": "receiving a discount"},
    "ui_variant_b": {"table": "o", "roles": {"treatment", "confounder"},
                     "about": "1 if the order used checkout UI variant B, else 0",
                     "label": "checkout variant B"},
    "saw_banner": {"table": "o", "roles": {"treatment", "confounder"},
                   "about": "1 if a free-shipping banner was shown, else 0",
                   "label": "seeing the free-shipping banner"},
    "total_amount": {"table": "o", "roles": {"outcome"},
                     "about": "final order value in USD",
                     "label": "order total", "unit": "USD"},
    # Recorded with the order, i.e. after any treatment, so it is never a
    # confounder (adjusting for it would be a "bad control").
    "num_items": {"table": "o", "roles": {"outcome"},
                  "about": "number of items in the order",
                  "label": "items per order", "unit": "items"},
    "age": {"table": "c", "roles": {"confounder"}, "protected": True,
            "about": "customer age in years", "label": "age"},
    "region": {"table": "c", "roles": {"confounder"},
               "about": "customer region: one of NA, EU, APAC, LATAM", "label": "region"},
    "loyalty_tier": {"table": "c", "roles": {"confounder"},
                     "about": "customer loyalty tier: bronze, silver or gold",
                     "label": "loyalty tier"},
}


def allowed(role: str) -> list[str]:
    """Columns usable in ``role``. Protected attributes are never a treatment."""
    return [
        name for name, rule in COLUMNS.items()
        if role in rule["roles"] and not (role == "treatment" and rule.get("protected"))
    ]


def label(col: str) -> str:
    """Plain name for people; falls back to the column name."""
    return COLUMNS.get(col, {}).get("label", col)


def unit(col: str) -> str:
    """Unit an effect on ``col`` is reported in ('' if none)."""
    return COLUMNS.get(col, {}).get("unit", "")


# DDL used by the seed script to create the tables.
DDL = [
    "DROP TABLE IF EXISTS marketing_exposures CASCADE;",
    "DROP TABLE IF EXISTS orders CASCADE;",
    "DROP TABLE IF EXISTS customers CASCADE;",
    """
    CREATE TABLE customers (
        customer_id   INTEGER PRIMARY KEY,
        signup_date   DATE,
        region        TEXT,
        age           INTEGER,
        loyalty_tier  TEXT
    );
    """,
    """
    CREATE TABLE orders (
        order_id          INTEGER PRIMARY KEY,
        customer_id       INTEGER REFERENCES customers(customer_id),
        order_date        DATE,
        received_discount INTEGER,
        discount_pct      NUMERIC,
        ui_variant_b      INTEGER,
        saw_banner        INTEGER,
        total_amount      NUMERIC,
        num_items         INTEGER
    );
    """,
    """
    CREATE TABLE marketing_exposures (
        exposure_id    INTEGER PRIMARY KEY,
        customer_id    INTEGER REFERENCES customers(customer_id),
        campaign_id    TEXT,
        exposed        INTEGER,
        exposure_date  DATE
    );
    """,
]
