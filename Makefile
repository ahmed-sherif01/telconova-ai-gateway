SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE      := docker compose -f docker-compose.yml
COMPOSE_MOCK := $(COMPOSE) -f docker-compose.mock.yml
COMPOSE_REMOTE := $(COMPOSE) -f docker-compose.remote.yml
PY_PATHS     := $(wildcard packages services tests)

.PHONY: help install env hooks lint format typecheck test check up up-mock up-remote up-langfuse \
        down logs build \
        test-leak test-leak-live test-alerts seed load-test clean \
        k8s-cluster k8s-images k8s-secrets k8s-sync k8s-up k8s-status k8s-forward k8s-test-leak \
        k8s-lint k8s-down k8s-delete

help: ## Show this help
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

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

# ── Kubernetes (minikube + Helm) ─────────────────────────────────────────────
# Tools come from mise.toml (minikube, helm, helmfile, kubectl, kind, kubeconform).
# See deploy/README.md. K8S_ENV=mock (default) or gpu.
K8S_ENV ?= mock
K8S_IMAGES := gateway orchestrator tools-api ui mock-llm
HELMFILE := cd deploy && helmfile -e $(K8S_ENV) -f helmfile.yaml.gotmpl
CRD_SCHEMAS := https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json

k8s-cluster: ## Start (or reuse) minikube: GPU, Calico, ingress, model cache mount
	K8S_ENV=$(K8S_ENV) deploy/scripts/minikube-up.sh

VLLM_IMAGE := vllm/vllm-openai:v0.35.0

k8s-images: ## Build the service images and load them into minikube (gpu: also the vLLM image)
	$(COMPOSE_MOCK) build gateway orchestrator tools-api ui mock-llm-trusted
	@for image in $(K8S_IMAGES); do minikube image load telconova/$$image:dev; done
	@# minikube has its own Docker daemon: copy the host's vLLM image (~36 GB) instead of pulling it again.
	@if [ "$(K8S_ENV)" = "gpu" ]; then \
	  if minikube ssh -- docker image inspect $(VLLM_IMAGE) >/dev/null 2>&1; then echo "$(VLLM_IMAGE) already in minikube"; \
	  elif docker image inspect $(VLLM_IMAGE) >/dev/null 2>&1; then minikube image load $(VLLM_IMAGE); \
	  else echo "$(VLLM_IMAGE) not on the host either; the cluster will pull it"; fi; \
	fi

k8s-secrets: ## Create the namespaces and turn .env into Kubernetes Secrets
	kubectl apply -f deploy/namespaces.yaml
	python3 scripts/k8s_secrets.py | kubectl apply -f -

k8s-sync: ## Install or upgrade every release (K8S_ENV=mock|gpu|ci)
	$(HELMFILE) sync

k8s-up: k8s-cluster k8s-images k8s-secrets k8s-sync k8s-status ## Cluster, images, secrets and releases

k8s-status: ## Pods and ingress hosts across the three namespaces
	@for ns in telconova-app telconova-models telconova-observability; do echo "== $$ns"; kubectl -n $$ns get pods; done
	@echo "== ingress (minikube ip: $$(minikube ip))"; kubectl get ingress -A

k8s-forward: ## Port-forward gateway, orchestrator, tools-api, Tempo and mocks (Compose ports)
	deploy/scripts/port-forward.sh

# Local ports for the port-forwards. The defaults match Compose; pick others while Compose runs,
# e.g. make k8s-test-leak PF_GATEWAY_PORT=18080 PF_ORCHESTRATOR_PORT=18081 PF_TOOLS_PORT=18090 ...
PF_GATEWAY_PORT ?= 8080
PF_ORCHESTRATOR_PORT ?= 8081
PF_TOOLS_PORT ?= 8090
PF_TEMPO_PORT ?= 3200
PF_MOCK_TRUSTED_PORT ?= 8010
PF_MOCK_EXTERNAL_PORT ?= 8011
export PF_GATEWAY_PORT PF_ORCHESTRATOR_PORT PF_TOOLS_PORT PF_TEMPO_PORT PF_MOCK_TRUSTED_PORT PF_MOCK_EXTERNAL_PORT

k8s-test-leak: ## Leak tests against the cluster through port-forwards (mock models)
	@log=$$(mktemp); deploy/scripts/port-forward.sh >$$log 2>&1 & pf=$$!; \
	for _ in $$(seq 60); do grep -q ready $$log && break; kill -0 $$pf 2>/dev/null || break; sleep 0.5; done; \
	cat $$log; grep -q ready $$log || { kill $$pf 2>/dev/null; exit 1; }; \
	if kubectl -n telconova-observability get svc tempo >/dev/null 2>&1; then tempo_url=http://127.0.0.1:$(PF_TEMPO_PORT); else tempo_url=; fi; \
	LEAK_PLATFORM=k8s \
	LEAK_GATEWAY_URL=http://127.0.0.1:$(PF_GATEWAY_PORT) LEAK_ORCHESTRATOR_URL=http://127.0.0.1:$(PF_ORCHESTRATOR_PORT) \
	LEAK_TOOLS_URL=http://127.0.0.1:$(PF_TOOLS_PORT) LEAK_TEMPO_URL=$$tempo_url \
	LEAK_MOCK_TRUSTED_URL=http://127.0.0.1:$(PF_MOCK_TRUSTED_PORT) LEAK_MOCK_EXTERNAL_URL=http://127.0.0.1:$(PF_MOCK_EXTERNAL_PORT) \
	uv run pytest -m leak -o addopts="" --import-mode=importlib tests/leak; rc=$$?; \
	kill $$pf; exit $$rc

k8s-lint: ## Lint the charts and validate everything helmfile renders
	helm lint deploy/charts/telconova-app --set-file gateway.modelGarden=infra/model_garden.yaml
	helm lint deploy/charts/telconova-models --set-file litellm.config=infra/litellm/config.yaml
	helm lint deploy/charts/telconova-observability
	$(HELMFILE) template --skip-deps | kubeconform -strict -summary -ignore-missing-schemas \
	  -schema-location default -schema-location '$(CRD_SCHEMAS)'
	cd deploy && helmfile -e ci -f helmfile.yaml.gotmpl template --skip-deps | kubeconform -strict -summary \
	  -ignore-missing-schemas -schema-location default -schema-location '$(CRD_SCHEMAS)'

k8s-down: ## Uninstall every release (keeps the cluster)
	$(HELMFILE) destroy

k8s-delete: ## Delete the minikube cluster
	minikube delete
