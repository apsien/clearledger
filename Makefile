API_PORT ?= 20800
ERP_MCP_PORT ?= 20801
GATEWAY_PORT ?= 20802
WORKER_PORT ?= 20803
WEB_PORT ?= 20300

export PYTHONPATH := packages/clearledger_core/src:services/api/src:services/erp-mcp/src:services/gateway/src:services/worker/src:.

.PHONY: help install up down logs health init-aws migrate migrate-down seed seed-reset seed-chaos index-policies lint format typecheck test web-build check

help: ## Show available ClearLedger commands
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

install: ## Install Python and web dependencies from lockfiles
	uv sync --frozen --python 3.12
	pnpm --dir apps/web install --frozen-lockfile

up: ## Build and start the full local stack with Docker Compose
	docker compose up -d --build

down: ## Stop and remove local containers (add -v manually to wipe volumes)
	docker compose down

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

lint: ## Run Ruff and ESLint
	uv run --no-sync ruff check .
	uv run --no-sync ruff format --check .
	pnpm --dir apps/web lint

format: ## Format Python code with Ruff
	uv run --no-sync ruff format .
	uv run --no-sync ruff check --fix .

typecheck: ## Run Mypy (strict) and TypeScript typecheck
	uv run --no-sync mypy packages services seed tests
	pnpm --dir apps/web typecheck

test: ## Run Python unit test suite
	uv run --no-sync pytest -v

web-build: ## Run Next.js production build check
	pnpm --dir apps/web build

check: lint typecheck test web-build ## Run all local quality gates
