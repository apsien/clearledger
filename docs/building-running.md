# Building & Running ClearLedger Locally

## Prerequisites

* **Python 3.12** and **uv** (`>= 0.13`)
* **Node.js 22+ LTS** and **pnpm** (`>= 12`)
* **Docker Desktop** (or compatible Docker Compose v2 runtime)
* **Terraform `>= 1.10`** (for AWS deployments; see [docs/deploy-to-aws.md](deploy-to-aws.md))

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
* `make format` — Auto-format Python code with Ruff
* `make lint` — Ruff (`check` + `format --check`) and ESLint
* `make typecheck` — Mypy (`--strict`) and TypeScript (`tsc --noEmit`)
* `make test` — Pytest suite
* `make eval-ci` — All 60 `$0` Golden, Adversarial, and Temporal Retrieval evaluation gates (or individually via `make eval-golden`, `make eval-adversarial`, `make eval-retrieval`, `make eval-langsmith`)
* `make web-build` — Next.js production build
* `make tf-fmt` / `make tf-validate` — Terraform formatting and offline validation (`$0`)
* `make init-aws` — Create local/dev S3 artifact bucket and SQS queues (+ DLQs)
* `make migrate` — Apply Alembic migrations to `DATABASE_URL`
* `make migrate-down` — Roll back Alembic migrations to `base`
* `make seed` / `make seed-reset` — Populate deterministic Good/Bad ERP, policy, PDF, and remittance datasets
* `make index-policies` — Embed and index policy/contract chunks in PostgreSQL `pgvector`
* `make seed-chaos SCENARIO=month_end_burst COUNT=50` — Inject a configurable month-end burst or fraud/FX wave

## First 5 Minutes Walkthrough

To bring up ClearLedger from scratch and try it in your browser right away:

```bash
cp .env.example .env
make install
make up
make init-aws
make migrate
make seed
make index-policies
```

Then open **`http://localhost:20300`**:
1. Click **Alex Johnson — Controller** to sign in.
2. Open **Exception Review Queue** and click **Run Reconciliation (All Entities)** — 75 clean invoices reconcile immediately at `$0`, while 29 exceptions queue for review.
3. Wait ~10 seconds, click **Refresh**, select `INV-2026-OP02` (`$38.00` price variance), inspect the balanced debit/credit preview and policy citations, and click **Approve & Post**.
4. Explore **Executive Overview**, **Journal Entries**, **Audit & Evidence** (download `.json` bundle), and **Parallel Rollout**.

## Running the Local Stack

Start PostgreSQL 17 (`pgvector` + `pg_trgm`), Redis 7.4, Moto AWS mock server (SQS + S3), and all 5 ClearLedger services (`api`, `erp-mcp`, `gateway`, `worker`, `web`). By default, `gateway` runs with `$0` deterministic stubs (`GATEWAY_CHAT_PROVIDER=stub`), so you can run the entire stack locally with zero external API keys:

```bash
make up
```

Verify all 5 service `/healthz` endpoints:

```bash
make health
```

Stop the stack:

```bash
make down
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

| Role | Display Name | Username | Email |
| :--- | :--- | :--- | :--- |
| **AP Clerk** (`ap_clerk`) | **Ron Smith** | `ron.clerk` | `ron.clerk@clearledger.demo` |
| **Controller** (`controller`) | **Alex Johnson** | `alex.controller` | `alex.controller@clearledger.demo` |
| **Auditor (Read-Only)** (`auditor`) | **Sam Jones** | `sam.auditor` | `sam.auditor@clearledger.demo` |
| **Administrator** (`admin`) | **Jim Miller** | `jim.admin` | `jim.admin@clearledger.demo` |

* Default local/demo password: `try-clearledger` (`DEMO_ADMIN_USE_SHARED_PASSWORD=true`). Set `DEMO_ADMIN_USE_SHARED_PASSWORD=false` and `DEMO_ADMIN_PASSWORD=<secret>` to lock `jim.admin` to a separate credential.
* `AUTH_MODE=demo_idp` is hard-blocked from starting when `CLEARLEDGER_ENV=production`.

## ERP & Bank MCP Server (`services/erp-mcp`)

* Streamable HTTP MCP endpoint: `http://localhost:20801/mcp` (requires `Authorization: Bearer <ERP_MCP_TOKEN>`)
* Health endpoint: `http://localhost:20801/healthz` (unauthenticated)
* Exposes 13 typed tools across the `procurement`, `subledger`, and `bank` schemas plus S3 remittance retrieval; `post_journal_entry` requires a signed Controller approval token (`ERP_MCP_APPROVAL_SECRET`).

## Optional Local Observability Stack (`--profile observability`)

For a visual explanation of what OpenTelemetry, Prometheus, Alertmanager, Tempo, Loki, and Grafana each do—and how traces, logs, dashboards, and alerts fit together—open **[docs/observability.html](observability.html)** in any browser.

Start ClearLedger together with OpenTelemetry Collector, Prometheus, Alertmanager, Loki, Tempo, and pre-provisioned Grafana dashboards:

```bash
make up-obs
```

Observability UIs (default `20xxx` host ports):
* **Grafana:** `http://localhost:20301` (or click **Observability (Grafana) ↗** in the ClearLedger navigation bar)
  * **1-Click Read-Only Viewer + Explore:** Local Docker Compose enables anonymous read-only Viewer with Explore (`GF_AUTH_ANONYMOUS_ENABLED=true`, `GF_USERS_VIEWERS_CAN_EDIT=true`), so all 3 dashboards, Tempo traces, and Loki logs open immediately with no sign-in required.
  * **Optional Admin Login:** Click **Sign in** in Grafana with **Username:** `admin` and **Password:** `clearledger_local_grafana` (or `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` from your `.env`; click **Skip** if prompted to change the password).
  * Pre-provisioned dashboards are under **Dashboards → ClearLedger**: *Operations, Queues & SLOs*, *LLM Gateway, Failover & Cost*, and *Parallel Rollout & Dollar Leakage Gate*.
  * To inspect traces in **Explore → Tempo**: set **Query type** to **Search**, set the time range (e.g., **Last 1 hour**), and click **Run query**.
  * To inspect logs in **Explore → Loki**: add a label filter `service_name` `=~` `clearledger-.*` (or paste `{service_name=~"clearledger-.*"}` in **Code** mode), set the time range, and click **Run query**.
* **Prometheus:** `http://localhost:20909`
* **Alertmanager:** `http://localhost:20903`
* **OTel Collector OTLP HTTP:** `http://localhost:20431` (Prometheus metrics scrape: `http://localhost:20889/metrics`)
* **Loki:** `http://localhost:20310`
* **Tempo:** `http://localhost:20320`

Stop all containers including observability services:

```bash
make down-obs
```

To also remove local Postgres, Redis, and observability Docker volumes:

```bash
docker compose --profile observability down -v
```
