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

## GitHub Actions CI & Deployment Workflows (`.github/workflows/`)

* **Security baseline:** Least-privilege `permissions` on every workflow; all third-party actions are pinned to immutable 40-character commit SHAs; zero static AWS keys (OIDC only).
* **`ci.yml`** (`push` to `main` + `workflow_dispatch`):
  * `python` — `uv sync --frozen`, Ruff (`check` + `format --check`), Mypy (`--strict`), Pytest, and `$0` 60-case evaluation gates (`evals.runner`).
  * `web` — `pnpm install --frozen-lockfile`, ESLint, TypeScript (`tsc --noEmit`), and Next.js production build.
  * `terraform` — `terraform fmt -check` and offline `terraform validate` across `infra/terraform/shared` and `infra/terraform/env`.
  * `docker` — `docker compose --profile observability config -q` and container builds for all 6 images.
  * `push-images` — Builds and pushes immutable git-SHA images to ECR via `clearledger-github-push` (runs on `main` when `vars.AWS_ACCOUNT_ID` is set).
* **`evals.yml`** (`workflow_dispatch`): Manual on-demand evaluation & optional LangSmith sync.
* **`deploy-staging.yml`**, **`promote-prod.yml`**, **`destroy.yml`** (`workflow_dispatch`): OIDC-authenticated deployment, staging-SHA-verified production promotion, and confirmation-guarded teardown (see [Deploying to AWS](deploy-to-aws.md)).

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
