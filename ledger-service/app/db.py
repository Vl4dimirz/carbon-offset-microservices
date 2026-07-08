"""Database access for the ledger service (its own Postgres — DB-per-service)."""
import os

import psycopg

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


def _database_url() -> str:
    # Read lazily so a missing var surfaces as a clear error, not an import-time crash.
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def get_conn():
    """A fresh connection with autocommit OFF (explicit transactions for money safety)."""
    return psycopg.connect(_database_url(), autocommit=False)


def init_db():
    with psycopg.connect(_database_url(), autocommit=True) as conn:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)


def db_status():
    """Diagnostic for /health: attempt a trivial query, report result without leaking secrets."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        return False, "DATABASE_URL not set"
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
            conn.execute("SELECT 1")
        return True, "connected"
    except Exception as exc:  # noqa: BLE001 — diagnostic path
        return False, f"{type(exc).__name__}: {exc}"
