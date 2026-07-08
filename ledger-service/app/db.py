"""Database access for the ledger service (its own Postgres — DB-per-service)."""
import os

import psycopg

DATABASE_URL = os.environ["DATABASE_URL"]

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS contributions (
        id              BIGSERIAL PRIMARY KEY,
        idempotency_key TEXT UNIQUE NOT NULL,
        customer_id     TEXT NOT NULL,
        kg_co2          NUMERIC(12,2) NOT NULL,
        trees_needed    INTEGER NOT NULL,
        amount          NUMERIC(12,2) NOT NULL,
        currency        TEXT NOT NULL,
        trip            JSONB NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger_entries (
        id              BIGSERIAL PRIMARY KEY,
        contribution_id BIGINT NOT NULL REFERENCES contributions(id),
        account         TEXT NOT NULL,
        direction       TEXT NOT NULL CHECK (direction IN ('debit','credit')),
        amount          NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
]


def get_conn():
    """A fresh connection with autocommit OFF (explicit transactions for money safety)."""
    return psycopg.connect(DATABASE_URL, autocommit=False)


def init_db():
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)
