# Implementation Log

Living record of what each phase shipped, key engineering trade-offs, and migrations.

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
