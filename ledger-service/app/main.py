"""
Ledger Service — money-safe contribution + fund-movement microservice.

Handles the client's "Climate funding & payments" + "internal fund movement"
requirement. Safety invariants (the same ones I run in production on my own
platform):

  * server-derived amounts   -> the price comes from emission-service, never the client
  * idempotency              -> a UNIQUE idempotency_key means a retry never double-charges
  * atomic write             -> contribution + all ledger rows commit in one transaction
  * balanced double-entry    -> every contribution's debits must equal its credits
  * race-safe                -> concurrent duplicates collapse to a single winner

It calls emission-service over the network (real inter-service communication).
"""
import json
import os
from decimal import Decimal

import httpx
import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .db import db_status, get_conn, init_db

EMISSION_URL = os.environ.get("EMISSION_SERVICE_URL", "http://emission-service:8000")
PLATFORM_FEE_RATE = Decimal(os.environ.get("PLATFORM_FEE_RATE", "0.20"))  # 20% platform, 80% planting vendor

app = FastAPI(title="Ledger Service", version="1.0.0")


@app.on_event("startup")
def _startup():
    # Never let a DB hiccup crash the boot — surface it via /health instead of a silent 502.
    try:
        init_db()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] init_db failed: {type(exc).__name__}: {exc}", flush=True)


class Trip(BaseModel):
    transport_mode: str
    distance_km: float = Field(..., ge=0)
    nights: int = Field(0, ge=0)
    travelers: int = Field(1, ge=1)


class ContributionRequest(BaseModel):
    customer_id: str
    idempotency_key: str
    trip: Trip


@app.get("/health")
def health():
    ok, detail = db_status()
    return {"status": "ok", "service": "ledger", "db_ok": ok, "db_detail": detail}


@app.post("/contributions")
def create_contribution(req: ContributionRequest):
    # 1) Idempotency — if we've already processed this key, return the original result.
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM contributions WHERE idempotency_key = %s", (req.idempotency_key,)
        ).fetchone()
        if row:
            return _load_contribution(conn, row[0])

    # 2) Server-derived amount — ask emission-service; the client never sets the price.
    try:
        resp = httpx.post(f"{EMISSION_URL}/estimate", json=req.trip.model_dump(), timeout=10.0)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"emission-service unavailable: {exc}")
    est = resp.json()

    amount = Decimal(str(est["offset_amount"]))
    fee = (amount * PLATFORM_FEE_RATE).quantize(Decimal("0.01"))
    vendor = (amount - fee).quantize(Decimal("0.01"))

    # 3) Atomic, balanced, race-safe write.
    try:
        with get_conn() as conn:
            with conn.transaction():
                cid = conn.execute(
                    """INSERT INTO contributions
                         (idempotency_key, customer_id, kg_co2, trees_needed, amount, currency, trip)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (req.idempotency_key, req.customer_id, est["kg_co2"], est["trees_needed"],
                     amount, est["currency"], json.dumps(req.trip.model_dump())),
                ).fetchone()[0]

                # Double-entry: tourist pays into the fund, then the fund is allocated out
                # to the planting vendor + the platform fee. Debits must equal credits.
                entries = [
                    (cid, "customer_payments", "debit", amount),   # cash received from tourist
                    (cid, "tree_fund", "credit", amount),          #   -> into the tree fund
                    (cid, "tree_fund", "debit", amount),           # allocate the fund out
                    (cid, "vendor_payable", "credit", vendor),     #   -> owed to planting partner
                    (cid, "platform_fee", "credit", fee),          #   -> platform revenue
                ]
                conn.cursor().executemany(
                    "INSERT INTO ledger_entries (contribution_id, account, direction, amount) "
                    "VALUES (%s,%s,%s,%s)", entries,
                )
                _assert_balanced(conn, cid)
            return _load_contribution(conn, cid)
    except psycopg.errors.UniqueViolation:
        # A concurrent request with the same key won the race — return that winner.
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id FROM contributions WHERE idempotency_key = %s", (req.idempotency_key,)
            ).fetchone()
            return _load_contribution(conn, row[0])


@app.get("/contributions/{cid}")
def get_contribution(cid: int):
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM contributions WHERE id = %s", (cid,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="contribution not found")
        return _load_contribution(conn, cid)


@app.get("/fund-balance")
def fund_balance():
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT account,
                      COALESCE(SUM(CASE WHEN direction='credit' THEN amount ELSE -amount END), 0) AS balance
                 FROM ledger_entries GROUP BY account ORDER BY account"""
        ).fetchall()
        totals = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount),0), COALESCE(SUM(trees_needed),0) FROM contributions"
        ).fetchone()
    return {
        "accounts": {r[0]: float(r[1]) for r in rows},
        "contributions": totals[0],
        "total_raised": float(totals[1]),
        "total_trees": totals[2],
    }


def _assert_balanced(conn, cid: int):
    debit = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM ledger_entries WHERE contribution_id=%s AND direction='debit'",
        (cid,),
    ).fetchone()[0]
    credit = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM ledger_entries WHERE contribution_id=%s AND direction='credit'",
        (cid,),
    ).fetchone()[0]
    if debit != credit:
        # Raising inside the transaction block rolls the whole contribution back.
        raise HTTPException(status_code=500, detail=f"ledger imbalance: debit {debit} != credit {credit}")


def _load_contribution(conn, cid: int):
    r = conn.execute(
        """SELECT id, idempotency_key, customer_id, kg_co2, trees_needed, amount, currency, trip, created_at
             FROM contributions WHERE id = %s""",
        (cid,),
    ).fetchone()
    entries = conn.execute(
        "SELECT account, direction, amount FROM ledger_entries WHERE contribution_id=%s ORDER BY id", (cid,)
    ).fetchall()
    return {
        "id": r[0],
        "idempotency_key": r[1],
        "customer_id": r[2],
        "kg_co2": float(r[3]),
        "trees_needed": r[4],
        "amount": float(r[5]),
        "currency": r[6],
        "trip": r[7],
        "created_at": r[8].isoformat(),
        "ledger": [{"account": e[0], "direction": e[1], "amount": float(e[2])} for e in entries],
    }
