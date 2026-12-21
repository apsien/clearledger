# Building & Running ClearLedger Locally

## Prerequisites

* **Python 3.12** and **uv** (`>= 0.13`)
* **Node.js 22+ LTS** and **pnpm** (`>= 12`)
* **Docker Desktop** (or compatible Docker Compose v2 runtime)
* **Terraform `>= 1.10`** (for AWS deployments in later phases)

## First-Time Setup

1. Copy the environment template (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
2. Install pinned Python and web dependencies:
   ```bash
   make install
   ```

## Local Quality Checks

Run all linters, strict type checks, unit tests, and the Next.js production build:

```bash
make check
```

Individual targets:
* `make lint` — Ruff (`check` + `format --check`) and ESLint
* `make typecheck` — Mypy (`--strict`) and TypeScript (`tsc --noEmit`)
* `make test` — Pytest suite
* `make web-build` — Next.js production build
* `make init-aws` — Create local/dev S3 artifact bucket and SQS queues (+ DLQs)
* `make migrate` — Apply Alembic migrations to `DATABASE_URL`
* `make migrate-down` — Roll back Alembic migrations to `base`
* `make seed` / `make seed-reset` — Populate deterministic Good/Bad ERP, policy, PDF, and remittance datasets
* `make seed-chaos SCENARIO=month_end_burst COUNT=50` — Inject a configurable month-end burst or fraud/FX wave

## Running the Local Stack

Start PostgreSQL 17 (`pgvector` + `pg_trgm`), Redis 7.4, Moto AWS mock server (SQS + S3), and all 5 ClearLedger services (`api`, `erp-mcp`, `gateway`, `worker`, `web`):

```bash
make up
```

Verify all 5 service `/healthz` endpoints:

```bash
make health
```

Service URLs (default `20xxx` host ports from `.env.example` to avoid conflicts with other local tools):
* Web UI: `http://localhost:20300` (health: `http://localhost:20300/api/healthz`)
* API: `http://localhost:20800/healthz`
* ERP & Bank MCP Server: `http://localhost:20801/healthz`
* LLM & RAG Gateway: `http://localhost:20802/healthz`
* Worker: `http://localhost:20803/healthz`
* Moto AWS Mock (SQS/S3): `http://localhost:20456/moto-api/`
* PostgreSQL: `localhost:20543`
* Redis: `localhost:20637`

## Local & Demo Authentication (`AUTH_MODE=demo_idp`)

In non-production environments, `api` exposes an embedded OIDC-compliant Demo Identity Provider (`/.well-known/openid-configuration`, `/.well-known/jwks.json`, `/auth/demo/token`) with 4 pre-seeded personas:
* `alex.clerk` (`ap_clerk`), `priya.controller` (`controller`), `david.auditor` (`auditor`, read-only), `maya.admin` (`admin`)
* Default local/demo password: `try-clearledger` (`DEMO_ADMIN_USE_SHARED_PASSWORD=true`). Set `DEMO_ADMIN_USE_SHARED_PASSWORD=false` and `DEMO_ADMIN_PASSWORD=<secret>` to lock `maya.admin` to a separate credential.
* `AUTH_MODE=demo_idp` is hard-blocked from starting when `CLEARLEDGER_ENV=production`.

## ERP & Bank MCP Server (`services/erp-mcp`)

* Streamable HTTP MCP endpoint: `http://localhost:20801/mcp` (requires `Authorization: Bearer <ERP_MCP_TOKEN>`)
* Health endpoint: `http://localhost:20801/healthz` (unauthenticated)
* Exposes 13 typed tools across the `procurement`, `subledger`, and `bank` schemas plus S3 remittance retrieval; `post_journal_entry` requires a signed Controller approval token (`ERP_MCP_APPROVAL_SECRET`).

Stop the stack:

```bash
make down
```

To also remove local Postgres and Redis Docker volumes:

```bash
docker compose down -v
```
