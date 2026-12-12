SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE      := docker compose -f docker-compose.yml
COMPOSE_MOCK := $(COMPOSE) -f docker-compose.mock.yml
COMPOSE_REMOTE := $(COMPOSE) -f docker-compose.remote.yml
PY_PATHS     := $(wildcard packages services tests)

.PHONY: help install env hooks lint format typecheck test check up up-mock up-remote up-langfuse \
        down logs build \
        test-leak test-leak-live test-alerts seed load-test clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Install all workspace packages and dev tools
	uv sync --all-packages

env: ## Write .env with fresh random secrets (refuses to overwrite)
	uv run python scripts/gen_env.py

hooks: install ## Install pre-commit hooks
	uv run pre-commit install

lint: ## Run ruff lint and format check
	uv run ruff check .
	uv run ruff format --check .

format: ## Auto-fix lint issues and format code
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## Run mypy
	uv run mypy $(PY_PATHS)

test: ## Run unit tests
	uv run pytest

check: lint typecheck test ## Lint, typecheck and unit tests

up: ## Start the core stack (expects real model endpoints in LiteLLM config)
	$(COMPOSE) up -d --build --wait

up-mock: ## Start the stack with the mock models
	$(COMPOSE_MOCK) up -d --build --wait

up-remote: ## Start the stack against vLLM on another host (see README)
	$(COMPOSE_REMOTE) up -d --build --wait

build: ## Build every service image (mock stack)
	$(COMPOSE_MOCK) build

up-langfuse: ## Start the optional Langfuse profile and reload the collector
	$(COMPOSE) --profile langfuse up -d --build --wait gateway alloy langfuse-web

down: ## Stop the stack, including the mocks, vLLM and Langfuse when they are running
	$(COMPOSE_MOCK) --profile gpu --profile langfuse down

logs: ## Tail stack logs
	$(COMPOSE_MOCK) --profile gpu --profile langfuse logs -f

test-leak: up-mock ## End-to-end leak tests against the mock models
	uv run pytest -m leak -o addopts="" --import-mode=importlib tests/leak

test-leak-live: ## Leak tests against real vLLM (stack must be up)
	LEAK_MODE=live uv run pytest -m "leak or live" -o addopts="" --import-mode=importlib tests/leak

PROM_IMAGE := prom/prometheus:v3.15.1

test-alerts: ## Validate the Prometheus config and unit-test the alert rules (Docker)
	docker run --rm --entrypoint /bin/sh \
	  -v $(CURDIR)/infra/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro \
	  -v $(CURDIR)/infra/prometheus/rules:/etc/prometheus/rules:ro \
	  -v $(CURDIR)/infra/prometheus/tests:/etc/prometheus/tests:ro \
	  $(PROM_IMAGE) -c 'promtool check config /etc/prometheus/prometheus.yml \
	    && cd /etc/prometheus/tests && promtool test rules alerts_test.yml'

seed: ## Send the fixed demo conversations
	uv run python scripts/seed.py

K6_IMAGE := grafana/k6:2.4.0

load-test: ## k6 load test against the running stack (PROFILE=smoke|load MIX= RATE= DURATION=)
	@key=$$(grep -m1 '^CI_TESTS_API_KEY=' .env | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo "CI_TESTS_API_KEY missing from .env (run make env)"; exit 1; fi; \
	mkdir -p load-test-results; \
	docker run --rm -i --network host --user $$(id -u):$$(id -g) \
	  -e API_KEY="$$key" -e GATEWAY_URL -e PROFILE -e MIX -e RATE -e DURATION -e MAX_TOKENS -e P95_MS \
	  -v $(CURDIR)/loadtest:/scripts:ro -v $(CURDIR)/load-test-results:/results \
	  $(K6_IMAGE) run --quiet /scripts/chat.js

clean: ## Remove caches
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
