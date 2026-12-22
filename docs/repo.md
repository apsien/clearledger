# Repository Conventions & Workflow

## Branching & Merging

* `main` is the integration branch.
* Each feature part is developed on a local `feat/<phase>-<part>` branch (e.g., `feat/0a-repo-bootstrap`).
* Fixes for previously merged work live on a local `fix/<name>` branch created from `main`.
* Feature and fix branches are merged into `main` with `--no-ff` (`Merge branch '<branch>'`) after all local quality checks and test steps pass.
* Branches are kept locally as historical checkpoints and are never deleted.
* Only `main` is pushed to GitHub.

## Local Pre-Merge Gate

Before merging any branch into `main`:

```bash
make check
docker compose config -q
```

## GitHub Actions CI (`.github/workflows/ci.yml`)

* **Triggers:** `push` to `main` and manual `workflow_dispatch`.
* **Permissions:** Least-privilege `contents: read`; all third-party actions are pinned to immutable commit SHAs.
* **Jobs (all on `ubuntu-24.04`):**
  * `python` — `uv sync --frozen`, Ruff (`check` + `format --check`), Mypy (`--strict`), Pytest, and `$0` evaluation gates (`evals.runner`).
  * `web` — `pnpm install --frozen-lockfile`, ESLint, TypeScript (`tsc --noEmit`), and Next.js production build.
  * `docker` — `docker compose config -q` and `docker compose build` across `api`, `erp-mcp`, `gateway`, `worker`, and `web`.

## Service Layout

* `packages/clearledger_core/` — Shared domain primitives, configuration, and utilities.
* `services/api/` — FastAPI REST API, Tier-1 deterministic matching, authentication/RBAC, HITL endpoints.
* `services/erp-mcp/` — Dedicated MCP server exposing Procurement, Subledger, and Bank Feed tools.
* `services/gateway/` — Single-egress router for LLM, embeddings, reranking, budgets, and failover.
* `services/worker/` — SQS consumer running LangGraph exception workflows and Shadow Mode comparisons.
* `apps/web/` — Next.js dashboard for AP clerks, controllers, auditors, and admins.
* `evals/` — Golden, Adversarial, and Temporal Retrieval evaluation datasets (`$0` CI gates + LangSmith sync).
* `tests/` — Automated Python test suites.

## Secrets & Environment Hygiene

* `.env` files and credentials are gitignored and must never be committed.
* Validate Compose files with `docker compose config -q` (never print resolved secrets).
