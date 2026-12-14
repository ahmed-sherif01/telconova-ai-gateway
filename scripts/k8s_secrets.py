"""Turn .env (from `make env`) into the Kubernetes Secrets the Helm charts expect.

Prints a JSON List of Secret objects for `kubectl apply -f -`. Each Secret holds only the keys its
consumer needs, in that consumer's namespace, mirroring the explicit per-container environment of
the Compose stack. Nothing secret goes into Helm values or git.

    python3 scripts/k8s_secrets.py | kubectl apply -f -
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

APP, MODELS, OBS = "telconova-app", "telconova-models", "telconova-observability"


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value
    return env


def secret(namespace: str, name: str, data: dict[str, str]) -> dict[str, object]:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {
                "app.kubernetes.io/part-of": "telconova",
                "app.kubernetes.io/managed-by": "k8s_secrets.py",
            },
        },
        "stringData": data,
    }


def build(env: dict[str, str]) -> list[dict[str, object]]:
    def need(*keys: str) -> dict[str, str]:
        missing = [k for k in keys if not env.get(k)]
        if missing:
            sys.exit(f"missing in .env: {', '.join(missing)} (run `make env`)")
        return {k: env[k] for k in keys}

    db_password = need("LITELLM_DB_PASSWORD")["LITELLM_DB_PASSWORD"]
    return [
        secret(APP, "gateway-secrets", need("GATEWAY_CLIENT_KEY_HASHES", "LITELLM_MASTER_KEY")),
        secret(APP, "orchestrator-secrets", need("CHAT_APP_API_KEY", "TOOLS_API_TOKEN")),
        secret(APP, "tools-api-secrets", need("TOOLS_API_TOKEN")),
        secret(
            MODELS,
            "litellm-secrets",
            {
                **need("LITELLM_MASTER_KEY", "UI_PASSWORD", "TRUSTED_API_KEY", "EXTERNAL_API_KEY"),
                "DATABASE_URL": f"postgresql://litellm:{db_password}@litellm-db:5432/litellm",
            },
        ),
        secret(MODELS, "litellm-db", {"POSTGRES_PASSWORD": db_password}),
        secret(MODELS, "vllm-secrets", need("TRUSTED_API_KEY", "EXTERNAL_API_KEY")),
        secret(
            OBS,
            "grafana-admin",
            {
                "admin-user": "admin",
                "admin-password": need("GRAFANA_ADMIN_PASSWORD")["GRAFANA_ADMIN_PASSWORD"],
            },
        ),
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default=".env", type=Path)
    args = parser.parse_args()
    if not args.env_file.exists():
        sys.exit(f"{args.env_file} not found (run `make env`)")
    items = build(read_env(args.env_file))
    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": items}, indent=2))


if __name__ == "__main__":
    main()
