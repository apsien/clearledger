API_PORT ?= 20800
ERP_MCP_PORT ?= 20801
GATEWAY_PORT ?= 20802
WORKER_PORT ?= 20803
WEB_PORT ?= 20300

export PYTHONPATH := packages/clearledger_core/src:services/api/src:services/erp-mcp/src:services/gateway/src:services/worker/src:.

.PHONY: help install up up-obs down down-obs logs health init-aws migrate migrate-down seed seed-reset seed-chaos index-policies eval-ci eval-golden eval-adversarial eval-retrieval eval-langsmith lint format typecheck test web-build tf-fmt tf-validate aws-bootstrap aws-shared aws-api-keys aws-up aws-down aws-status aws-smoke check

help: ## Show available ClearLedger commands
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

install: ## Install Python and web dependencies from lockfiles
	uv sync --frozen --python 3.12
	pnpm --dir apps/web install --frozen-lockfile

up: ## Build and start the full local stack with Docker Compose
	docker compose up -d --build

up-obs: ## Start the full local stack plus OpenTelemetry, Prometheus, Loki, Tempo & Grafana
	OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up -d --build

down: ## Stop and remove local containers (add -v manually to wipe volumes)
	docker compose down

down-obs: ## Stop and remove local containers including observability services
	docker compose --profile observability down

logs: ## Follow Docker Compose logs
	docker compose logs -f --tail=100

health: ## Check /healthz across all 5 ClearLedger services
	@set -e; \
	for svc in "api:$(API_PORT)/healthz" "erp-mcp:$(ERP_MCP_PORT)/healthz" "gateway:$(GATEWAY_PORT)/healthz" "worker:$(WORKER_PORT)/healthz" "web:$(WEB_PORT)/api/healthz"; do \
		name=$${svc%%:*}; url="http://localhost:$${svc#*:}"; \
		echo "Checking $$name ($$url)..."; \
		curl -fsS "$$url"; echo ""; \
	done

init-aws: ## Create local/dev S3 artifacts bucket and SQS queues (+ DLQs)
	uv run --no-sync python -m clearledger_core.aws

migrate: ## Apply all Alembic migrations to DATABASE_URL
	uv run --no-sync alembic upgrade head

migrate-down: ## Roll back all Alembic migrations to base
	uv run --no-sync alembic downgrade base

seed: ## Seed deterministic Good/Bad dataset and S3 artifacts (SEED=42)
	uv run --no-sync python -m seed.generator --seed $${SEED:-42}

seed-reset: ## Truncate all ClearLedger/ERP tables and re-seed cleanly
	uv run --no-sync python -m seed.generator --seed $${SEED:-42} --reset

seed-chaos: ## Inject a chaos/drift burst (SCENARIO=month_end_burst COUNT=50)
	uv run --no-sync python -m seed.chaos --scenario $${SCENARIO:-month_end_burst} --count $${COUNT:-50} --seed $${CHAOS_SEED:-1001}

index-policies: ## Generate 1024-dim embeddings for policy_documents chunks in pgvector
	uv run --no-sync python -m clearledger_core.rag.ingest

eval-ci: ## Run all 60 $0 Golden, Adversarial, and Temporal Retrieval evaluation gates
	uv run --no-sync python -m evals.runner --suite all

eval-golden: ## Run the 30 operational and policy evaluation cases ($0)
	uv run --no-sync python -m evals.runner --suite golden

eval-adversarial: ## Run the 18 adversarial and red-team evaluation cases ($0)
	uv run --no-sync python -m evals.runner --suite adversarial

eval-retrieval: ## Run the 12 temporal retrieval and citation-faithfulness cases ($0)
	uv run --no-sync python -m evals.runner --suite retrieval

eval-langsmith: ## Sync eval datasets to LangSmith (dry-runs at $0 if LANGSMITH_API_KEY is unset)
	uv run --no-sync python -m evals.langsmith_eval

lint: ## Run Ruff and ESLint
	uv run --no-sync ruff check .
	uv run --no-sync ruff format --check .
	pnpm --dir apps/web lint

format: ## Format Python code with Ruff
	uv run --no-sync ruff format .
	uv run --no-sync ruff check --fix .

typecheck: ## Run Mypy (strict) and TypeScript typecheck
	uv run --no-sync mypy packages services seed evals tests
	pnpm --dir apps/web typecheck

test: ## Run Python unit test suite
	uv run --no-sync pytest -v

web-build: ## Run Next.js production build check
	pnpm --dir apps/web build

tf-fmt: ## Check Terraform formatting across infra/terraform
	terraform fmt -check -recursive infra/terraform

tf-validate: ## Validate Terraform shared and env roots offline (no AWS calls)
	terraform -chdir=infra/terraform/shared init -backend=false -input=false >/dev/null
	terraform -chdir=infra/terraform/shared validate
	terraform -chdir=infra/terraform/env init -backend=false -input=false >/dev/null
	terraform -chdir=infra/terraform/env validate

aws-bootstrap: ## One-time creation of encrypted/versioned S3 Terraform state bucket
	bash scripts/aws/bootstrap.sh

aws-shared: ## Apply account-level shared AWS resources (ECR, Route 53, OIDC, shared secret)
	bash scripts/aws/deploy.sh shared

aws-api-keys: ## Upload ANTHROPIC_API_KEY & VOYAGE_API_KEY into clearledger/shared/api-keys
	bash scripts/aws/api-keys.sh

aws-up: ## Deploy a ClearLedger environment (PROFILE=demo|staging|production IMAGE_TAG=<sha>)
	bash scripts/aws/deploy.sh up $${PROFILE:-demo} $${IMAGE_TAG:-}

aws-down: ## Destroy a ClearLedger environment cleanly (PROFILE=demo|staging|production)
	bash scripts/aws/deploy.sh down $${PROFILE:-demo}

aws-status: ## Show Terraform outputs and ECS service counts (PROFILE=demo|staging|production)
	bash scripts/aws/deploy.sh status $${PROFILE:-demo}

aws-smoke: ## Run HTTPS /healthz smoke checks against a deployed environment (PROFILE=demo|staging|production)
	bash scripts/aws/smoke.sh $${PROFILE:-demo} $${EXPECTED_SHA:-}

check: lint typecheck test eval-ci web-build ## Run all local quality gates
