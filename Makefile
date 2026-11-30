# Single entry point for every command (owner: VK). See docs/plan/02 §7.
SHELL := /bin/bash
COMPOSE := docker compose
UV := uv
WEB := apps/web

.DEFAULT_GOAL := help
.PHONY: help doctor setup up down reset logs migrate seed lint format test test-web contracts \
        contracts-check e2e demo-p1-check demo-p2-check demo-p3-check agent-test verify-sandbox \
        helm-lint k3d-up k3d-down k8s-e2e verify-sandbox-k8s

help: ## List targets
	@grep -E '^[a-zA-Z0-9_%-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-20s %s\n", $$1, $$2}'

doctor: ## Check tool versions against docs/plan/02 §4
	@./scripts/doctor.sh

setup: ## Install Python + web dependencies, create .env
	$(UV) sync --locked
	cd $(WEB) && npm ci --no-audit --no-fund
	@test -f .env || cp .env.example .env

up: ## Build and start the dev stack, wait until healthy
	@test -f .env || cp .env.example .env
	$(COMPOSE) up -d --build --wait

down: ## Stop the stack (keeps data)
	$(COMPOSE) down

reset: ## Stop the stack and delete its data volumes, then start again
	$(COMPOSE) down --volumes
	$(MAKE) up

logs: ## Follow logs (S=service to filter)
	$(COMPOSE) logs -f $(S)

migrate: ## Apply database migrations (control-api also does this on start)
	$(COMPOSE) exec control-api python -m am_control.migrate

seed: ## Create demo users and publish phase agents (docs/plan/02 §7)
	$(UV) run python scripts/seed.py

lint: ## ruff, mypy, eslint, tsc
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run mypy $(addprefix -p ,$(notdir $(wildcard packages/*/src/* services/*/src/*)))
	$(UV) run mypy scripts
	cd $(WEB) && npm run lint && npm run typecheck

format: ## Auto-format Python and web code
	$(UV) run ruff check --fix .
	$(UV) run ruff format .
	cd $(WEB) && npm run format

test: ## Python unit tests + web unit tests
	$(UV) run pytest -m "not docker and not e2e and not k8s and not perf"
	cd $(WEB) && npm test

test-web: ## Web unit tests only
	cd $(WEB) && npm test

test-%: ## Tests of one package/service, e.g. make test-am_broker
	$(UV) run pytest $(firstword $(wildcard packages/$* services/$*))

contracts: ## Regenerate contracts/openapi/*.json and web API types
	$(UV) run python scripts/export_openapi.py
	cd $(WEB) && npm run gen:api

contracts-check: ## Fail if contracts/openapi is out of date
	$(UV) run python scripts/export_openapi.py --check

e2e: ## End-to-end tests against the running stack (make up first)
	$(UV) run pytest tests/e2e -m e2e

demo-p1-check: ## Automated Phase 1 demo (P1-VK-09)
	$(UV) run pytest tests/e2e -m e2e -k phase1

demo-p2-check: ## Automated Phase 2 demo
	$(UV) run pytest tests/e2e -m e2e -k phase2

demo-p3-check: ## Automated Phase 3 demo
	$(UV) run pytest tests/e2e -m e2e -k phase3

agent-test: ## agentmkt test agents/$(A) --scenario all
	$(UV) run agentmkt test agents/$(A) --scenario all

verify-sandbox: ## Runtime hardening suite against the local Docker daemon (P1-NG-06)
	$(UV) run pytest services/am_runtime -m docker

helm-lint k3d-up k3d-down k8s-e2e verify-sandbox-k8s: ## (P3) Kubernetes targets
	@echo "not yet implemented (P3-VK-06 / P3-NG-08)"
