#!/usr/bin/env bash
# Port-forward the services the leak tests and the load test use. The defaults are the Docker
# Compose ports, so tools work unchanged; override them (PF_GATEWAY_PORT, ...) when Compose is
# running too. Refuses to start if a port is already taken, so a test can never silently reach
# the wrong stack. Runs until interrupted; `make k8s-test-leak` starts and stops it itself.
set -euo pipefail

GATEWAY=${PF_GATEWAY_PORT:-8080}
ORCH=${PF_ORCHESTRATOR_PORT:-8081}
TOOLS=${PF_TOOLS_PORT:-8090}
TEMPO=${PF_TEMPO_PORT:-3200}
MOCK_T=${PF_MOCK_TRUSTED_PORT:-8010}
MOCK_E=${PF_MOCK_EXTERNAL_PORT:-8011}

# The ci environment does not install Tempo. Skip that forward instead of waiting on it.
TEMPO_SVC=0
if kubectl -n telconova-observability get svc tempo >/dev/null 2>&1; then
  TEMPO_SVC=1
fi

ports=("$GATEWAY" "$ORCH" "$TOOLS" "$MOCK_T" "$MOCK_E")
if [ "$TEMPO_SVC" = 1 ]; then
  ports+=("$TEMPO")
fi
for port in "${ports[@]}"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "port $port is already in use (Docker Compose?). Set the PF_*_PORT variables." >&2
    exit 1
  fi
done

pids=()
forward() {
  kubectl -n "$1" port-forward "svc/$2" "$3" >/dev/null 2>&1 &
  pids+=("$!")
}
cleanup() { kill "${pids[@]}" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

forward telconova-app gateway "$GATEWAY:8000"
forward telconova-app orchestrator "$ORCH:8000"
forward telconova-app tools-api "$TOOLS:8000"
if [ "$TEMPO_SVC" = 1 ]; then
  forward telconova-observability tempo "$TEMPO:3200"
fi
if kubectl -n telconova-models get svc mock-llm-trusted >/dev/null 2>&1; then
  forward telconova-models mock-llm-trusted "$MOCK_T:8000"
  forward telconova-models mock-llm-external "$MOCK_E:8000"
fi

# Wait until every forward listens; fail fast if one died.
wait_ports=("$GATEWAY" "$ORCH" "$TOOLS")
if [ "$TEMPO_SVC" = 1 ]; then
  wait_ports+=("$TEMPO")
fi
for port in "${wait_ports[@]}"; do
  for _ in $(seq 50); do (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null && break; sleep 0.2; done
  (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null || { echo "port-forward on $port failed" >&2; exit 1; }
done
if [ "$TEMPO_SVC" = 1 ]; then
  echo "port-forwards ready: gateway :$GATEWAY, orchestrator :$ORCH, tools-api :$TOOLS, tempo :$TEMPO, mocks :$MOCK_T/:$MOCK_E"
else
  echo "port-forwards ready: gateway :$GATEWAY, orchestrator :$ORCH, tools-api :$TOOLS, tempo skipped, mocks :$MOCK_T/:$MOCK_E"
fi
wait
