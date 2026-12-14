"""HTTP helpers for the leak suite. The tests talk to a stack that is already running."""

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker",
    "compose",
    "-f",
    "docker-compose.yml",
    "-f",
    "docker-compose.mock.yml",
    "--profile",
    "gpu",
    "--profile",
    "langfuse",
]

LIVE = os.environ.get("LEAK_MODE") == "live"
# compose (default) or k8s. In k8s mode the URLs below point at `kubectl port-forward`s
# (make k8s-test-leak sets them up), logs come from `kubectl logs` and Tempo is queried directly.
K8S = os.environ.get("LEAK_PLATFORM", "compose") == "k8s"
K8S_NAMESPACES = ("telconova-app", "telconova-models", "telconova-observability")
TEMPO = os.environ.get("LEAK_TEMPO_URL", "http://127.0.0.1:3200")
GATEWAY = os.environ.get("LEAK_GATEWAY_URL", "http://127.0.0.1:8080")
ORCHESTRATOR = os.environ.get("LEAK_ORCHESTRATOR_URL", "http://127.0.0.1:8081")
TOOLS = os.environ.get("LEAK_TOOLS_URL", "http://127.0.0.1:8090")
MOCK_TRUSTED = os.environ.get("LEAK_MOCK_TRUSTED_URL", "http://127.0.0.1:8010")
MOCK_EXTERNAL = os.environ.get("LEAK_MOCK_EXTERNAL_URL", "http://127.0.0.1:8011")

# Checksum-valid demo values. The tools API returns these for customer C001.
PHONE = "+49 151 23456789"
IBAN = "DE89 3704 0044 0532 0130 00"
CARD = "4111 1111 1111 1111"
RAW_VALUES = (PHONE, "23456789", IBAN, "DE89370400440532013000", CARD, "4111111111111111")


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key] = value
    return env


def request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60,
) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
            payload = response.read()
            status = response.status
            header_map = {key.lower(): value for key, value in response.headers.items()}
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        status = exc.code
        header_map = {key.lower(): value for key, value in exc.headers.items()}
    return status, header_map, payload


def gateway_chat(
    payload: dict[str, Any], api_key: str, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    sent = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    sent.update(headers or {})
    return request("POST", f"{GATEWAY}/v1/chat/completions", payload, sent)


def inspect(base: str) -> dict[str, Any]:
    status, _headers, raw = request("GET", f"{base}/_inspect")
    assert status == 200, raw
    parsed: dict[str, Any] = json.loads(raw)
    return parsed


def reset_mock(base: str) -> None:
    status, _headers, raw = request("POST", f"{base}/_admin/reset")
    assert status == 200, raw


def compose_logs(since: str) -> str:
    """Log output of every Compose service, or every pod in the k8s namespaces, since `since`."""
    if K8S:
        return "".join(_kubectl_logs(namespace, since) for namespace in K8S_NAMESPACES)
    result = subprocess.run(  # noqa: S603 - fixed compose argv, no shell
        [*COMPOSE, "logs", "--no-color", "--since", since],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout + result.stderr


def _kubectl_logs(namespace: str, since: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed kubectl argv, no shell
        [  # noqa: S607 - kubectl from PATH, like docker above
            "kubectl",
            "logs",
            "--namespace",
            namespace,
            "--selector",
            "app.kubernetes.io/name",
            "--all-containers",
            "--prefix",
            "--since-time",
            since,
            "--max-log-requests",
            "50",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout + result.stderr


def tempo_count(traceql: str) -> int:
    """How many stored traces match. Compose: runs inside the gateway, which can reach Tempo."""
    if K8S:
        query = urllib.parse.quote(traceql)
        status, _headers, raw = request("GET", f"{TEMPO}/api/search?limit=5&q={query}")
        assert status == 200, raw
        return len(json.loads(raw).get("traces", []))
    script = (
        "import json, os, urllib.parse, urllib.request\n"
        "q = urllib.parse.quote(os.environ['TRACEQL'])\n"
        "url = f'http://tempo:3200/api/search?limit=5&q={q}'\n"
        "with urllib.request.urlopen(url, timeout=10) as response:\n"
        "    print(len(json.load(response).get('traces', [])))\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed compose argv, no shell
        [*COMPOSE, "exec", "-T", "-e", f"TRACEQL={traceql}", "gateway", "python", "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return int(result.stdout.strip().splitlines()[-1])


def log_window() -> str:
    """A couple of seconds before the suite, so earlier demo traffic is not part of the check."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 2))
