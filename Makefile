API_PORT ?= 20800
ERP_MCP_PORT ?= 20801
GATEWAY_PORT ?= 20802
WORKER_PORT ?= 20803
WEB_PORT ?= 20300

.PHONY: help install up down logs health migrate migrate-down lint format typecheck test web-build check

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

migrate: ## Apply all Alembic migrations to DATABASE_URL
	uv run --no-sync alembic upgrade head

migrate-down: ## Roll back all Alembic migrations to base
	uv run --no-sync alembic downgrade base

lint: ## Run Ruff and ESLint
	uv run --no-sync ruff check .
	uv run --no-sync ruff format --check .
	pnpm --dir apps/web lint

format: ## Format Python code with Ruff
	uv run --no-sync ruff format .
	uv run --no-sync ruff check --fix .

typecheck: ## Run Mypy (strict) and TypeScript typecheck
	uv run --no-sync mypy packages services tests
	pnpm --dir apps/web typecheck

test: ## Run Python unit test suite
	uv run --no-sync pytest -v

web-build: ## Run Next.js production build check
	pnpm --dir apps/web build

check: lint typecheck test web-build ## Run all local quality gates
