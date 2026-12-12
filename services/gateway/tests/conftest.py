from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.auth import hash_key
from gateway.settings import Settings

CHAT_KEY = "test-chat-app-key"
CI_KEY = "test-ci-key"
REGISTER = Path(__file__).resolve().parents[3] / "infra" / "model_garden.yaml"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "GATEWAY_CLIENT_KEY_HASHES": {"chat-app": hash_key(CHAT_KEY), "ci-tests": hash_key(CI_KEY)},
        "LITELLM_BASE_URL": "http://litellm",
        "LITELLM_MASTER_KEY": "sk-test",
        "RATE_LIMIT_PER_MINUTE": 1000,
        "MODEL_GARDEN_PATH": str(REGISTER),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def make_client(fake_litellm: Any) -> Iterator[Any]:
    clients: list[TestClient] = []

    def factory(**overrides: Any) -> TestClient:
        app = create_app(make_settings(**overrides), httpx.MockTransport(fake_litellm.handler))
        client = TestClient(app, headers={"Authorization": f"Bearer {CHAT_KEY}"})
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Any) -> TestClient:
    result: TestClient = make_client()
    return result
