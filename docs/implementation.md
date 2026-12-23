# Implementation Log

Chronological record of what each phase shipped, key engineering trade-offs, and migrations (most recent phase at the bottom).

| Phase | Focus | Key Deliverable |
| :--- | :--- | :--- |
| **0A – 0B** | Bootstrap & CI | Python 3.12 + Next.js 16 workspace, Docker Compose (`20xxx` ports), GitHub Actions CI, initial architecture & flow docs |
| **1A – 1B** | Schema & Seeder | 4 PostgreSQL 17 schemas (22 tables, `pgvector`/`tsvector`/`pg_trgm`), YAML scenario packs, digital & scanned PDFs, chaos bursts |
| **2A – 2C** | Auth, MCP & Fast Path | Single-path RS256 OIDC/JWT + Demo IdP + SoD, 13-tool Streamable HTTP `erp-mcp`, deterministic `$0` matcher + REST API |
| **3A – 3B** | Gateway & Temporal RAG | Dedicated LLM/RAG Gateway (Anthropic → Bedrock failover, micro-USD budgets), two-stage effective-date hybrid retrieval (`bm25s` + RRF) |
| **4A – 4B** | Controls & LangGraph Worker | Verified `Decimal` toolbelt, 7 fraud detectors, 100% deterministic controls verifier, durable `AsyncPostgresSaver` HITL + S3 SOX bundles |
| **5A – 5B** | Parallel Rollout & Evals | Fault-isolated read-only parallel runner + `$0.00` leakage promotion gate, 60-case `$0` CI evals + LangSmith sync |
| **6A – 6B** | Finance Web Workspace | 5-tab plain-language Next.js dashboard (Executive Overview, Exception Queue, Journal Entries, Audit & Evidence, Parallel Rollout) |
| **7A – 7D** | Observability, AWS & Docs | OTel/Prometheus/Loki/Tempo/Grafana stack, Terraform `shared` + `env` (`demo`/`staging`/`production`), SHA-pinned deploy/promote/destroy CI, `docs/architecture.html` & documentation polish |

---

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

## Phase 1A — Four-Schema Data Model & Alembic Migrations (`feat/1a-schema-and-migrations`)

* **Shipped:**
  * Pinned database stack (`sqlalchemy==2.0.59`, `alembic==1.20.1`, `psycopg[binary]==3.3.9`, `pgvector==0.5.1`).
  * SQLAlchemy 2.0 `Decimal` (`NUMERIC(18, 4)` / `NUMERIC(18, 8)`) ORM models across 4 separated PostgreSQL schemas (`procurement`, `subledger`, `bank`, and `clearledger`; 22 tables total) plus Pydantic v2 domain validators (`packages/clearledger_core/src/clearledger_core/db/`).
  * Initial Alembic migration (`migrations/versions/0001_initial_schema.py`) enabling `vector` and `pg_trgm`, creating all 4 schemas, 22 tables, DB-enforced Segregation of Duties and JE line checks, generated `tsvector` column, and HNSW/GIN/trigram indexes, with clean `downgrade()`.
  * `Makefile` targets (`migrate`, `migrate-down`) and unit + live PostgreSQL migration round-trip tests (`tests/test_schema.py`).
* **Key Trade-Offs:**
  * Kept `clearledger` tables decoupled from stand-in customer schemas (`procurement`, `subledger`, `bank`) with no cross-schema foreign keys so ClearLedger operates identically when connected to external customer ERP systems.
  * Placed `alembic_version` in `public` so `alembic downgrade base` cleanly drops all four application/stand-in schemas during round-trip tests.

## Phase 1B — Extensible Synthetic Data Seeder & Chaos Injector (`feat/1b-synthetic-seeder`)

* **Shipped:**
  * Pinned seeder/AWS stack (`boto3==1.44.15`, `pyyaml==6.0.4`, `fpdf2==2.9.0`, `types-pyyaml==6.0.12.20261122`).
  * AWS / Moto resource bootstrap and typed `ArtifactStore` (`packages/clearledger_core/src/clearledger_core/aws.py`) creating the artifacts S3 bucket and 4 SQS queues (2 main + 2 DLQs with `maxReceiveCount=3`).
  * Modular, auto-discovered YAML scenario packs (`seed/scenarios/00_master_data.yaml`, `01_policies_and_contracts.yaml`, `02_operational_exceptions.yaml`, `03_adversarial_controls.yaml`), deterministic generator (`seed/generator.py`, `SEED=42`), digital + cloudy/grainy scanned PDF invoice builder (`seed/pdf_builder.py` via `fpdf2` + `Pillow`), and configurable Chaos/Drift injector (`seed/chaos.py`).
  * `Makefile` targets (`init-aws`, `seed`, `seed-reset`, `seed-chaos`), `docs/data-model-and-seeding.md`, and unit + live Postgres/Moto integration tests (`tests/test_seed.py`).
* **Key Trade-Offs:**
  * Chose `fpdf2` (pure Python) over native-library PDF renderers (e.g., WeasyPrint) to keep Docker images small and cross-platform builds fast across macOS ARM and Linux x86/ARM.
  * Used deterministic UUIDv5 keys and auto-discovered `seed/scenarios/*.yaml` packs so additional vendor/exception test packs can be dropped in later with zero loader code changes.

## Phase 2A — OIDC/JWT Authentication, RBAC & Segregation of Duties (`feat/2a-oidc-auth-rbac`)

* **Shipped:**
  * Pinned RS256 JWT stack (`pyjwt==2.15.1`, `cryptography==51.0.1`).
  * Core auth package (`packages/clearledger_core/src/clearledger_core/auth/`): `AuthSettings` (with hard startup block when `CLEARLEDGER_ENV=production` and `AUTH_MODE=demo_idp`), `ClaimsMapper` adapter (flat roles, Keycloak `/roles/<role>` paths, and JSON group maps for Okta/Entra ID), single-path RS256 `JwtVerifier`, embedded non-prod `DemoIdP` (`/.well-known/openid-configuration`, `/.well-known/jwks.json`, `/auth/demo/personas`, `/auth/demo/token` with configurable `DEMO_ADMIN_USE_SHARED_PASSWORD` toggle), and deterministic Segregation of Duties policies.
  * FastAPI integration (`services/api/src/clearledger_api/deps.py`, `routes/auth.py`, `main.py` app factory) exposing `GET /api/v1/auth/me` and `POST /api/v1/auth/check-approval`, plus `tests/test_auth.py`.
* **Key Trade-Offs:**
  * Used a single RS256 `JwtVerifier` code path backed by JWKS across both production enterprise SSO and the non-prod embedded Demo IdP, avoiding an extra identity-server container while keeping local/CI/demo/staging token validation identical to production.

## Phase 2B — Dedicated ERP & Bank MCP Server (`feat/2b-erp-mcp-server`)

* **Shipped:**
  * Pinned official MCP Python SDK (`mcp==2.3.0`) and promoted `httpx==0.29.0` to runtime dependencies.
  * Cryptographic Controller approval tokens (`packages/clearledger_core/src/clearledger_core/mcp_auth.py`) binding HS256 signatures to the canonical SHA-256 hash of a balanced `JournalEntryDraft` and enforcing Controller role + Segregation of Duties.
  * Dedicated `services/erp-mcp/` Streamable HTTP MCP server (`stateless_http=True`, `json_response=True`, constant-time Bearer token middleware on `/mcp`) exposing 13 tools across `procurement`, `subledger`, and `bank` schemas + Moto/AWS S3 remittance advice retrieval, with strict write guards on `post_journal_entry` (signed token, SoD, balanced `Decimal` lines, active GLs, open fiscal period).
  * Unit tests + live official MCP Streamable HTTP client integration tests (`tests/test_erp_mcp.py`).
* **Key Trade-Offs:**
  * Configured `MCPServer.streamable_http_app` with `stateless_http=True` and `json_response=True` so multiple ECS Fargate replicas behind an ALB can serve MCP tool calls without sticky sessions.

## Phase 2C — Tier-1 Deterministic Matcher, SQS Publisher & Core REST API (`feat/2c-tier1-matcher-api`)

* **Shipped:**
  * SQS exception and shadow-fanout publisher (`packages/clearledger_core/src/clearledger_core/sqs.py`) publishing structured `SqsExceptionMessage` events to `clearledger-reconciliation-exceptions` and optionally mirroring Challenger copies to `clearledger-shadow-fanout`.
  * Deterministic Tier-1 2-way/3-way reconciliation engine (`packages/clearledger_core/src/clearledger_core/reconciliation/tier1.py`) executing purely in SQL + Python `Decimal` (`$0.00` LLM cost) with hard fraud/control pre-checks (suspended vendor, 7-day vendor bank-account change hold, exact/near duplicate block, split-invoice structuring below clerk cap, inactive GL, closed fiscal period), exact SKU/price/quantity verification, `<= $0.05` penny-rounding tolerance, linked credit memo check, 1-to-1 bank settlement match, lump-sum remittance routing, and canonical SHA-256 SOX `audit_events`.
  * RBAC-protected REST API endpoints (`services/api/src/clearledger_api/routes/reconciliation.py`): `POST/GET /api/v1/reconciliation/runs`, `GET /api/v1/exceptions`, `GET /api/v1/exceptions/{id}`, `GET /api/v1/journal-entries`, and `GET /api/v1/audit-events`, wired into `services/api/src/clearledger_api/main.py`, `.env.example`, and `docker-compose.yml`.
  * Offline unit tests and live Postgres + Moto integration tests (`tests/test_tier1_matcher.py`) proving 75/75 Good invoices reconcile at `$0.00` LLM cost and 0/28 Bad/Adversarial invoices auto-reconcile (`$0.00` leakage) with all 29 exceptions enqueued to SQS.
* **Key Trade-Offs:**
  * Kept database engine and SQS client initialization lazy on `app.state` with `lifespan` cleanup so health and auth tests remain fast and fully offline while containerized runs cleanly pool and dispose connections.

## Phase 3A — Dedicated LLM & RAG Gateway (`feat/3a-llm-gateway`)

* **Shipped:**
  * Pinned `redis==8.2.0` and `anthropic==2.14.0` (reusing `boto3==1.44.15` for AWS Bedrock `converse` + Titan Text Embeddings V2 and `httpx==0.29.0` for Voyage AI `/v1/embeddings` and `/v1/rerank`).
  * Shared gateway Pydantic contracts and async `GatewayClient` (`packages/clearledger_core/src/clearledger_core/gateway_client.py`) so internal services call `services/gateway` via `X-Gateway-Key` with trace/cost metadata propagation (`entity_code`, `exception_id`, `variant`, `langsmith_trace_id`, `request_id`) and zero external provider keys.
  * Dedicated gateway service (`services/gateway/src/clearledger_gateway/{config,controls,providers,main}.py`) exposing `/v1/chat`, `/v1/embed`, `/v1/rerank`, and `/v1/status`:
    * Tiered model routing (`fast` → `claude-haiku-4-5-20251001` / `us.anthropic.claude-haiku-4-5-20251001-v1:0`; `reasoning` → `claude-sonnet-4-6` / `us.anthropic.claude-sonnet-4-6`), 1024-dim embeddings (`voyage-finance-2` / `amazon.titan-embed-text-v2:0` / `$0` stub), and reranking (`rerank-2.5` / `$0` noop).
    * Retries with exponential backoff + jitter on `429`/`529`/`5xx`, Redis-backed circuit breaker automatically failing over Anthropic Direct → AWS Bedrock, Redis RPM/TPM limits, and integer micro-dollar daily USD spend caps that shed Challenger shadow traffic first at 80% before blocking live traffic.
  * Updated `.env.example`, `docker-compose.yml`, and unit + live Redis integration tests (`tests/test_gateway.py`).
* **Key Trade-Offs:**
  * Tracked daily USD spend in Redis as exact integer micro-dollars (`INCRBY`, `1 USD = 1_000_000`) rather than `INCRBYFLOAT` to eliminate floating-point drift in cost accounting.
  * Defaulted local/CI provider modes to `$0` deterministic stubs so the full stack boots and passes tests offline without paid API keys, while switching cleanly via environment variables for live runs.

## Phase 3B — Hybrid Temporal RAG (`feat/3b-hybrid-temporal-rag`)

* **Shipped:**
  * Pinned `bm25s==0.3.16` (sparse-matrix Okapi BM25) for stateless Stage-2 lexical ranking over SQL-filtered candidate pools.
  * Swappable `VectorStore` port (`packages/clearledger_core/src/clearledger_core/rag/store.py`) with default `PgVectorStore` (hard SQL temporal filter `effective_from <= tx_date AND (effective_to IS NULL OR tx_date <= effective_to)` + vendor/entity scope + `pgvector` HNSW cosine similarity + `tsvector` + `pg_trgm`) and `PineconeStore` REST adapter interface.
  * Embedding ingestion pipeline (`packages/clearledger_core/src/clearledger_core/rag/ingest.py` + `make index-policies`) supporting both ClearLedger Gateway embeddings and `$0` deterministic local vectors.
  * Two-stage `HybridTemporalRetriever` (`retriever.py`: Stage-1 temporal SQL/pgvector → Stage-2 stateless `bm25s` Okapi BM25 + Reciprocal Rank Fusion → Gateway/local rerank) and 8-case ablation benchmark (`benchmark.py` reporting `Recall@5`, `MRR`, and zero temporal leakage across `tsvector_only`, `hybrid_rrf`, and `hybrid_rerank`).
  * Authenticated REST endpoints (`POST /api/v1/policies/search` and Controller/Admin `POST /api/v1/policies/index` in `services/api/src/clearledger_api/routes/policies.py`) plus unit and live Postgres integration tests (`tests/test_hybrid_rag.py`).
* **Key Trade-Offs:**
  * Made `tx_date` a mandatory field on `TemporalScopeFilter` and enforced effective-date predicates in Stage-1 SQL before vector/BM25 scoring so expired vendor rate cards cannot leak into top-k retrieval results regardless of semantic similarity.

## Phase 4A — Deterministic Accounting Toolbelt & Financial Controls (`feat/4a-deterministic-tools-controls`)

* **Shipped:**
  * Verified Python `Decimal` accounting toolbelt (`packages/clearledger_core/src/clearledger_core/controls/toolbelt.py`) covering line price/quantity variance, ECB FX conversion & realized FX gain/loss (`GL 7100`), cumulative multi-GR partial receipt checks, `2/10 Net 30` early-pay discount verification (`GL 4910`), credit memo offsets, lump-sum wire allocation checks, and guaranteed-balanced 2-line/multi-line `JournalEntryDraft` builders.
  * Deterministic fraud & adversarial control detectors (`detectors.py`) covering exact/near duplicates, split-invoice structuring below clerk cap, 7-day vendor bank-account change holds, untrusted PDF/email prompt-injection detection, suspended vendors, and inactive GL codes.
  * 100% deterministic `verify_controls` gate (`verifier.py`, zero LLM calls) validating anti-hallucination ERP references, balanced JE invariants, open fiscal periods, entity materiality & 1.0% PPV caps, progressive rollout modes (`shadow` / `hitl_copilot` / `auto_post`), and overriding unsafe proposals to `ESCALATE_FRAUD_OR_POLICY`.
  * Comprehensive `$0` unit test suite (`tests/test_controls.py`) verifying every accounting invariant and all 7 adversarial traps (`ADV-01`–`ADV-07`).
* **Key Trade-Offs:**
  * Scoped the 1.0% percentage tolerance check strictly to Purchase Price Variance (`GL 5190` / `AUTO_MATCH_TOLERANCE`) so legitimate MSA-authorized freight surcharges (`GL 5240`) and 2% early-pay discounts (`GL 4910`) are not falsely blocked by the price-variance rule while still enforcing the absolute entity materiality cap.

## Phase 4B — Tier-2 LangGraph Worker, Durable HITL Resume & SOX Audit Bundles (`feat/4b-langgraph-worker-hitl`)

* **Shipped:**
  * Pinned `langgraph==1.2.25`, `langgraph-checkpoint-postgres==3.2.1`, and `psycopg-pool==3.3.3` for durable PostgreSQL-backed state persistence (`AsyncPostgresSaver`).
  * Typed ERP MCP client (`services/worker/src/clearledger_worker/mcp_client.py`) supporting Streamable HTTP Bearer auth against `services/erp-mcp` plus an in-process adapter for tests, and immutable JSON SOX Audit Bundle writer (`sox_bundle.py`) persisting SHA-256 verified bundles to S3/Moto (`audit-bundles/<entity_code>/<exception_id>.json`).
  * 6-node LangGraph Tier-2 exception workflow (`services/worker/src/clearledger_worker/graph.py`): `ingest_context → policy_rag → investigate_variance → verify_controls → hitl_interrupt / commit_and_audit`, pausing cleanly via `interrupt()` and resuming via `Command(resume=...)` with payload-bound HS256 Controller JE approval tokens.
  * Worker FastAPI service + background SQS consumer (`consumer.py`, `main.py`) and RBAC/SoD-enforced API endpoint `POST /api/v1/exceptions/{exception_id}/decision` (`services/api/src/clearledger_api/routes/reconciliation.py`).
  * Unit + live Postgres/Moto integration tests (`tests/test_langgraph_worker.py`) proving durable HITL checkpointing survives a full worker restart, enforces Controller SoD, posts balanced JEs via `erp-mcp`, and writes verifiable S3 SOX bundles.
* **Key Trade-Offs:**
  * Kept all LangGraph state fields strictly JSON-serializable (`str`, `dict`, `list`, `bool`) rather than storing ORM or custom Python objects in checkpoints, preventing msgpack/JSON deserialization drift across worker deployments and restarts.

## Phase 5A — Shadow Mode, Fault-Isolated Challenger Runner & Promotion Gate (`feat/5a-shadow-mode`)

* **Shipped:**
  * Deterministic shadow comparison & promotion gate package (`packages/clearledger_core/src/clearledger_core/shadow/comparator.py`): `ShadowOutcome`, `compare_outcomes`, `persist_shadow_comparison`, and `evaluate_promotion_readiness` enforcing strict `$0.0000` dollar leakage, decision parity, exact GL line matching, and p95 latency/cost delta reporting.
  * Fault-isolated read-only `ShadowRunner` (`services/worker/src/clearledger_worker/shadow.py`) consuming `clearledger-shadow-fanout`, executing Challenger evaluations with zero ERP writes and zero HITL interrupts, and isolating Challenger failures so live reconciliation is never disrupted; guarded `graph.py` `ingest_context` so shadow runs never overwrite live exception status or thread IDs.
  * API shadow inspection and Controller rollout-mode promotion endpoints (`services/api/src/clearledger_api/routes/shadow.py`: `GET /api/v1/shadow/comparisons`, `GET /api/v1/shadow/summary`, and Controller/Admin `POST /api/v1/shadow/rollout-mode` blocking `auto_post` promotion with HTTP `409` whenever `dollar_leakage > $0.0000`).
  * Offline unit tests and live Postgres/Moto SQS fault-isolation + promotion-gate tests (`tests/test_shadow_mode.py`).
* **Key Trade-Offs:**
  * Always acknowledge and delete `shadow-fanout` SQS messages even when Challenger raises an isolated fault so experimental workflow errors cannot create queue backlogs or disturb live operations.

## Phase 5B — Golden, Adversarial & Retrieval Eval Suites + LangSmith (`feat/5b-langsmith-eval-suite`)

* **Shipped:**
  * Three curated YAML evaluation suites totaling **60 cases** (`evals/golden_dataset.yaml` — 30 operational/policy cases, `evals/adversarial_dataset.yaml` — 18 red-team fraud/prompt-injection/hallucination/SoD cases, `evals/retrieval_dataset.yaml` — 12 temporal policy retrieval & citation-faithfulness cases).
  * `$0` deterministic CI runner (`evals/runner.py`), citation-faithfulness evaluator (`evals/evaluators.py` with deterministic grounding baseline + optional Gateway LLM-as-a-judge), and optional LangSmith dataset sync (`evals/langsmith_eval.py`, gated on `LANGSMITH_API_KEY`).
  * Wired `make eval-ci` into `Makefile` and `.github/workflows/ci.yml`, added manual `.github/workflows/evals.yml` (SHA-pinned actions, `contents: read`), added `tests/test_evals.py`, and documented the full evaluation & shadow-mode workflow in `docs/evals-and-shadow-mode.md`.
* **Key Trade-Offs:**
  * Split evaluations into three orthogonal suites (operational, adversarial, retrieval/faithfulness) running completely offline at `$0.00` in CI so every merge to `main` enforces 100% invariant pass, 100% adversarial block rate, `$0.0000` dollar leakage, and zero expired-contract leakage without requiring paid API calls.

## Phase 6A — Web App Shell, Sign-In & Exception Review Queue (`feat/6a-web-shell-hitl-queue`)

* **Shipped:**
  * Added env-configurable `CORSMiddleware` (`CORS_ORIGINS`) to `services/api/src/clearledger_api/main.py`, `.env.example`, and `docker-compose.yml` for local and deployed browser access.
  * Built typed API client and session auth provider (`apps/web/src/lib/{types,api,auth,format}.ts(x)`), supporting credential sign-in plus a non-production 1-click Demo Account Switcher respecting `uses_shared_demo_password`.
  * Built plain-language finance workspace components (`apps/web/src/components/{SignInView,AppShell,ExceptionQueue,ExceptionDetail,JournalEntriesView}.tsx`): legal entity filter (`US-HQ` / `EU-SUB`), one-click reconciliation batch trigger, split-pane Exception Review Queue, balanced Adjusting Journal Entry debit/credit preview, vendor dispute preview, policy & contract citation cards, Segregation of Duties approval/reject/escalate panel, and posted Journal Entries ledger view.
* **Key Trade-Offs:**
  * Kept the web dashboard zero-extra-dependency (Next.js 16 + React 19 + Tailwind CSS 4) and strictly plain finance/domain terminology throughout all user-facing headings, labels, and empty states.

## Phase 6B — Executive Overview, Audit & Evidence Viewer, and Parallel Rollout UI (`feat/6b-audit-shadow-cfo-views`)

* **Shipped:**
  * Added `GET /api/v1/overview/metrics` (live straight-through match rate, blocked high-risk exposure, variance breakdown, posted journal entries, estimated analyst hours saved, and run history) and `GET /api/v1/exceptions/{exception_id}/audit-bundle` (direct JSON SOX audit archive download from S3/Moto) to `services/api/src/clearledger_api/routes/reconciliation.py`.
  * Added three new plain-language dashboard tabs (`apps/web/src/components/{ExecutiveOverviewView,AuditTrailView,ParallelRolloutView}.tsx`) wired into `AppShell.tsx` and `page.tsx`, plus 1-click JSON audit bundle downloads in both `AuditTrailView` and `ExceptionDetail`.
  * Extended `tests/test_tier1_matcher.py` and `tests/test_langgraph_worker.py` to cover `/api/v1/overview/metrics` and `/api/v1/exceptions/{id}/audit-bundle`.
* **Key Trade-Offs:**
  * Served archived SOX audit bundles directly through authenticated API proxy endpoints (`GET /api/v1/exceptions/{id}/audit-bundle`) rather than exposing pre-signed S3 URLs to browsers, keeping S3 buckets strictly private behind the VPC endpoint and enforcing uniform JWT auth.

## Phase 7A — Dual Observability Stack (`feat/7a-observability-stack`)

* **Shipped:**
  * Pinned OpenTelemetry Python SDK (`opentelemetry-api==1.46.1`, `opentelemetry-sdk==1.46.1`, `opentelemetry-exporter-otlp-proto-http==1.46.1`, `opentelemetry-instrumentation-fastapi==0.67b1`, `opentelemetry-instrumentation-httpx==0.67b1`) and implemented shared telemetry setup (`packages/clearledger_core/src/clearledger_core/telemetry.py`) wired into `create_service_app(...)` across `api`, `erp-mcp`, `gateway`, and `worker`.
  * Added single-line JSON trace-correlated logging (`JsonTraceFormatter` with `trace_id`/`span_id`), OTLP log bridging (`OtelLogBridgeHandler`), automatic FastAPI + HTTPX trace propagation, and ClearLedger domain metrics covering reconciliation runs, invoice outcomes, exception workflow actions, reviewer decisions, LLM gateway provider/failover/cost/latency, SQS & DLQ queue depths, and parallel rollout parity & `$0.00` dollar-leakage tracking.
  * Added full observability stack configs and three pre-provisioned Grafana dashboards under `infra/observability/` (OTel Collector `0.165.0`, Prometheus `v3.16.0` + Alertmanager `v0.35.0` with financial-control & SLO alert rules, Loki `3.7.1`, Tempo `2.10.1`, Grafana `13.3.2`), wired into `docker-compose.yml` under `--profile observability` (`make up-obs` / `make down-obs`, `20xxx` host ports).
  * Added unit and config-validation tests (`tests/test_observability.py`) and updated `docs/building-running.md`.
* **Key Trade-Offs:**
  * Kept OTLP exporters strictly opt-in via `OTEL_EXPORTER_OTLP_ENDPOINT` and placed the 6 observability containers behind Docker Compose's `--profile observability` so default `make up`, unit tests, and CI remain fast, zero-cost, and free of exporter connection noise.

## Phase 7B — AWS Terraform Infrastructure & Environment Profiles (`feat/7b-terraform-shared-env`)

* **Shipped:**
  * Pinned `hashicorp/aws = "= 6.75.0"` and `hashicorp/random = "= 3.9.1"` with Terraform `>= 1.10.0` native S3 state locking (`use_lockfile = true`) across two independent roots: `infra/terraform/shared/` (6 immutable ECR repositories, Route 53 hosted zone `clearledger.appliedaieng.com`, `clearledger/shared/api-keys` secret shell, and GitHub OIDC IAM roles `clearledger-github-push` + scoped `clearledger-github-deploy` reusing an existing account OIDC provider by default) and `infra/terraform/env/`.
  * Built six reusable Terraform modules under `infra/terraform/modules/`: `network` (2-AZ VPC, optional 2 NAT Gateways in production, free S3 VPC Gateway Endpoint, CloudFront-prefix-scoped ALB/services/data security groups), `data` (encrypted TLS-enforced RDS PostgreSQL 17 with 7-day prod backups + Multi-AZ ElastiCache Redis 7.1), `messaging_storage` (encrypted/versioned S3 artifacts bucket with optional 7-year Object Lock in prod + 4 SQS queues & DLQ CloudWatch alarms), `secrets` (auto-generated random credentials + `demo_admin_uses_shared_password` toggle), `compute` (ECS Fargate cluster with Fargate Spot in demo, Cloud Map internal DNS, least-privilege per-service IAM roles isolating Bedrock access strictly to `gateway`, 6 ECS services including bundled `observability` task), and `edge` (`us-east-1` ACM cert, ALB enforcing secret `X-Origin-Verify` header with `403` default block, CloudFront distributions for `web`/`api`/`/grafana/`, and Route 53 alias records).
  * Added `infra/observability/Dockerfile` + `prepare-ecs-config.py` (reusing `python:3.12.16-slim` to rewrite observability configs to `127.0.0.1` and `/shared-config` inside the ECS `observability` task), three environment profiles (`demo.tfvars`, `staging.tfvars`, `production.tfvars`), helper scripts (`scripts/aws/{bootstrap,api-keys,deploy,smoke}.sh`), `Makefile` targets (`tf-fmt`, `tf-validate`, `aws-bootstrap`, `aws-shared`, `aws-api-keys`, `aws-up`, `aws-down`, `aws-status`, `aws-smoke`), and offline validation tests (`tests/test_terraform.py`).
* **Key Trade-Offs:**
  * Kept Umami analytics out of the core 6-service ECS stack (leaving a lean `~$0.13–$0.15/hr` demo footprint) while wiring `clearledger.appliedaieng.com` and `demo.clearledger.appliedaieng.com` 301 redirects to `app.clearledger.appliedaieng.com` in `demo.tfvars` so a future landing/tour site plugs in cleanly.

## Phase 7C — GitHub Actions Deploy, Promote & Destroy Workflows + AWS Runbook (`feat/7c-github-deploy-promote`)

* **Shipped:**
  * Updated `infra/docker/python.Dockerfile` to bundle `alembic.ini`, `migrations/`, and `seed/` inside service images so one-shot ECS migration, seeding, and policy-indexing tasks run directly on Fargate via `scripts/aws/run-ecs-task.sh`.
  * Extended `.github/workflows/ci.yml` with offline `terraform` validation (`fmt -check` + `validate`) and an OIDC-authenticated `push-images` matrix job pushing all 6 immutable git-SHA images to ECR when `vars.AWS_ACCOUNT_ID` is configured.
  * Added three SHA-pinned manual workflows: `.github/workflows/deploy-staging.yml` (deploy + ECS stability wait + migrations + optional seed + smoke check), `.github/workflows/promote-prod.yml` (verifies target `image_tag` is live and healthy on staging before applying `production.tfvars`), and `.github/workflows/destroy.yml` (requires exact `destroy-<environment>` confirmation input).
  * Authored the complete AWS deployment and operations runbook (`docs/deploy-to-aws.md`), linked it from `README.md` and `docs/repo.md`, and added automated workflow integrity tests (`tests/test_workflows.py`).
* **Key Trade-Offs:**
  * Gated `push-images` in `ci.yml` on `vars.AWS_ACCOUNT_ID != ''` so CI stays green on forks or pre-AWS-bootstrap pushes without requiring dummy secrets, while immediately enabling immutable ECR pushes once the account variable is set.

## Phase 7D — Visual Architecture Guide & Documentation Polish (`feat/7d-docs-polish-and-architecture-html`)

* **Shipped:**
  * Created standalone, zero-dependency visual HTML guides with click-to-enlarge inline SVG diagrams: [docs/architecture.html](architecture.html) (7 diagrams covering invoice flow, 6-service security boundaries, PostgreSQL schemas, building & querying RAG, progressive rollout/RBAC, and AWS cloud architecture), [docs/flows.html](flows.html) (5 sequence diagrams covering 3-way matching, exception investigation & Controller review, parallel evaluation/shadow mode, OIDC/SoD auth, and gateway failover), [docs/data-model-and-seeding.html](data-model-and-seeding.html) (3 diagrams covering the 4-schema overview and full Entity-Relationship Diagrams across all 22 tables), and [docs/observability.html](observability.html) (6 diagrams covering the OpenTelemetry pipeline, non-blocking trace propagation sequence, trace-to-log correlation, dashboards & financial-control alerts, live failover/alerting sequence, and local vs. AWS ECS packaging), leaving `docs/architecture.md` intact as requested.
  * Audited and polished `README.md`, `docs/flows.md` (added "At a Glance" summary table, plain-language rationale callouts, and Flow 5 covering Anthropic → AWS Bedrock gateway failover), `docs/data-model-and-seeding.md`, `docs/evals-and-shadow-mode.md`, `docs/building-running.md` (added First 5 Minutes Walkthrough), and `docs/implementation.md` (added top Phase 0A–7D summary table).
* **Key Trade-Offs:**
  * Built `docs/architecture.html` with pure inline SVG and zero external fonts/CDNs so it renders identically offline via `file://`, prints cleanly to PDF, and avoids Mermaid layout limitations for multi-zone security boundaries.
