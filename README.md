# Carbon-Offset Platform — Micro-services PoC

A small but production-shaped slice of a Climate-Positive tourism platform: a tourist's
trip is turned into a carbon estimate, the trees needed to offset it, and a **money-safe
record of the funding and its movement** to the planting partner.

Built to demonstrate the exact stack the job asks for — containerised micro-services,
a resilient cloud database, and cloud deployment — with AI-assisted (agentic) coding.

## Architecture

```
                 POST /contributions
   client ─────────────────────────────►  ledger-service  ──HTTP──►  emission-service
                                                │  (FastAPI)          (FastAPI, stateless)
                                                │                     carbon + trees + $
                                                ▼
                                           Postgres
                                        (ledger's own DB)
```

- **emission-service** (FastAPI, stateless) — deterministic carbon math → `kg_co2`,
  `trees_needed`, `offset_amount`. Auditable constants, no ML guesswork.
- **ledger-service** (FastAPI + Postgres) — derives the amount from emission-service,
  then writes a **money-safe, double-entry** record of the fund movement
  (customer payment → tree fund → planting-vendor payable + platform fee).
- **postgres** — the ledger service's own database (DB-per-service).

Each service is independently containerised (`Dockerfile`) and wired together with
`docker-compose`. Every service reads its config from environment variables (12-factor),
so the same images run locally and on Railway unchanged.

## Money-safety invariants (in `ledger-service`)

- **Server-derived amounts** — the price comes from emission-service, never the client.
- **Idempotency** — a `UNIQUE idempotency_key`; a retried request never double-charges.
- **Atomic write** — the contribution and all ledger rows commit in one transaction.
- **Balanced double-entry** — every contribution's debits must equal its credits, or it rolls back.
- **Race-safe** — concurrent duplicates collapse to a single winner.

## Run it locally

```bash
docker compose up --build
```

- emission-service → http://localhost:8001  (`/health`, `/estimate`, `/docs`)
- ledger-service   → http://localhost:8002  (`/health`, `/contributions`, `/fund-balance`, `/docs`)

### Try the flow

```bash
# create a contribution (idempotent on idempotency_key)
curl -s localhost:8002/contributions -H 'content-type: application/json' -d '{
  "customer_id": "tourist-001",
  "idempotency_key": "trip-abc-001",
  "trip": {"transport_mode": "flight", "distance_km": 1200, "nights": 3, "travelers": 2}
}'

# sending the SAME idempotency_key again returns the SAME record (no double charge)
# check aggregated fund movement
curl -s localhost:8002/fund-balance
```

## Deploy to Railway

1. Push this repo to GitHub.
2. On Railway: **New Project → Deploy from GitHub repo**.
3. Add three services from the one repo:
   - `emission-service` (root: `/emission-service`) — no env needed.
   - **Postgres** plugin — Railway provides `DATABASE_URL`.
   - `ledger-service` (root: `/ledger-service`) — set `DATABASE_URL` (reference the Postgres
     plugin) and `EMISSION_SERVICE_URL` (the emission service's internal/public URL).
4. Railway injects `$PORT`; the Dockerfiles already bind to it. No code changes between local and cloud.

## Maps to the job

| Job requirement | Where it lives |
|---|---|
| Convert prototype into independent micro-services | two services + gateway-style call path |
| Carbon Emission Calculation / per-tree intelligence | `emission-service` |
| Climate funding & payments, internal fund movement | `ledger-service` double-entry ledger |
| Auth-ready, resilient cloud DB with data safety | Postgres, atomic + idempotent writes |
| Containerise + cloud-agnostic deployment | Dockerfiles + docker-compose + Railway `$PORT` |
