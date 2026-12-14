"""DDL for the e-commerce demo data mart, used by ``scripts/seed_db.py``.

The column rules the code enforces live in ``datasets/ecommerce.toml`` (see
``app.core.datasets``), not here.
"""
from __future__ import annotations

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
