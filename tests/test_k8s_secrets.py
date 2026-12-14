"""scripts/k8s_secrets.py: each Secret holds only what its consumer needs, in its namespace."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "k8s_secrets", ROOT / "scripts" / "k8s_secrets.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


k8s_secrets = _load()

ENV = {
    "GATEWAY_CLIENT_KEY_HASHES": '{"chat-app":"aa","ci-tests":"bb"}',
    "LITELLM_MASTER_KEY": "sk-master",
    "CHAT_APP_API_KEY": "chat-key",
    "TOOLS_API_TOKEN": "tools-token",
    "UI_PASSWORD": "ui-pass",
    "TRUSTED_API_KEY": "trusted-key",
    "EXTERNAL_API_KEY": "external-key",
    "LITELLM_DB_PASSWORD": "db-pass",
    "GRAFANA_ADMIN_PASSWORD": "grafana-pass",
    "CI_TESTS_API_KEY": "never-in-cluster",
}


def _by_name() -> dict[tuple[str, str], dict[str, str]]:
    items = k8s_secrets.build(ENV)
    return {(s["metadata"]["namespace"], s["metadata"]["name"]): s["stringData"] for s in items}


def test_each_consumer_gets_only_its_keys() -> None:
    secrets = _by_name()
    assert set(secrets) == {
        ("telconova-app", "gateway-secrets"),
        ("telconova-app", "orchestrator-secrets"),
        ("telconova-app", "tools-api-secrets"),
        ("telconova-models", "litellm-secrets"),
        ("telconova-models", "litellm-db"),
        ("telconova-models", "vllm-secrets"),
        ("telconova-observability", "grafana-admin"),
    }
    assert set(secrets["telconova-app", "gateway-secrets"]) == {
        "GATEWAY_CLIENT_KEY_HASHES",
        "LITELLM_MASTER_KEY",
    }
    assert set(secrets["telconova-app", "tools-api-secrets"]) == {"TOOLS_API_TOKEN"}
    assert set(secrets["telconova-models", "vllm-secrets"]) == {
        "TRUSTED_API_KEY",
        "EXTERNAL_API_KEY",
    }


def test_model_keys_never_reach_the_app_namespace() -> None:
    app_values = {
        v for (ns, _), data in _by_name().items() if ns == "telconova-app" for v in data.values()
    }
    assert {"trusted-key", "external-key", "db-pass", "never-in-cluster"}.isdisjoint(app_values)


def test_database_url_is_built_from_the_password() -> None:
    litellm = _by_name()["telconova-models", "litellm-secrets"]
    assert litellm["DATABASE_URL"] == "postgresql://litellm:db-pass@litellm-db:5432/litellm"
    assert _by_name()["telconova-models", "litellm-db"] == {"POSTGRES_PASSWORD": "db-pass"}


def test_a_missing_key_stops_the_script() -> None:
    env = {k: v for k, v in ENV.items() if k != "TOOLS_API_TOKEN"}
    with pytest.raises(SystemExit, match="TOOLS_API_TOKEN"):
        k8s_secrets.build(env)
