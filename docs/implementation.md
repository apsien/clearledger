# Implementation Log

Chronological record of what each phase shipped, key engineering trade-offs, and migrations (most recent phase at the bottom).

## Phase 0A — Repository Bootstrap & Service Skeleton (`feat/0a-repo-bootstrap`)

* **Shipped:**
  * Root Python 3.12 workspace (`pyproject.toml` + `uv.lock`) with exact pinned dependencies (`fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `httpx`, `pytest`, `ruff`, `mypy`).
  * Shared core package (`packages/clearledger_core`) with standardized `ServiceSettings` and `/healthz` app factory.
  * Four backend service skeletons (`services/api`, `services/erp-mcp`, `services/gateway`, `services/worker`) and unit test suite (`tests/test_health.py`).
  * Next.js 16 / React 19 / Tailwind CSS 4 web application (`apps/web`) with standalone output and `/api/healthz`.
  * Docker Compose stack (`pgvector/pgvector:0.8.7-pg17` with `vector` & `pg_trgm` init, `redis:7.4.7-alpine`, `motoserver/moto:5.2.7` for token-free local SQS & S3 emulation, plus all 5 ClearLedger containers bound to non-conflicting `20xxx` host ports) and `Makefile`.
  * Initial operational documentation (`README.md`, `docs/building-running.md`, `docs/repo.md`).
* **Key Trade-Offs:**
  * Used a single root `pyproject.toml` with `[tool.uv] package = false` and parameterized `infra/docker/python.Dockerfile` (copying only `clearledger_core` + the target service) to keep builds lean and reproducible without introducing extra build-backend packages.
  * Pinned all Python, npm, and container versions to releases at least two weeks old for stability.

## Phase 0B — CI Pipeline & Architecture Documentation (`feat/0b-ci-pipeline`)

* **Shipped:**
  * GitHub Actions CI workflow (`.github/workflows/ci.yml`) triggering on `push` to `main` and `workflow_dispatch`, with least-privilege `contents: read` permissions and immutable commit-SHA action pins (`actions/checkout`, `astral-sh/setup-uv`, `pnpm/action-setup`, `actions/setup-node`).
  * Parallel `python`, `web`, and `docker` CI jobs validating Ruff, Mypy strict, Pytest, ESLint, TypeScript, Next.js build, `docker compose config -q`, and all 5 container builds.
  * Detailed system architecture blueprint (`docs/architecture.md`) and 4 sequence diagrams (`docs/flows.md`), linked from `README.md` and `docs/repo.md`.
* **Key Trade-Offs:**
  * CI triggers on `push` to `main` and `workflow_dispatch` rather than feature-branch pushes, matching the repository convention that feature/fix branches stay local and only `main` is pushed to GitHub.
