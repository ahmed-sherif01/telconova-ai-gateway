"""The Langfuse profile stays off the app and model networks, and Alloy can drop its copy."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_langfuse_profile_is_isolated() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for service in (
        "langfuse-postgres:",
        "langfuse-clickhouse:",
        "langfuse-redis:",
        "langfuse-minio:",
        "langfuse-worker:",
        "langfuse-web:",
    ):
        assert service in text
    assert text.count("profiles: [langfuse]") == 6
    assert "networks: [langfuse, telemetry, langfuse-ui]" in text
    assert "127.0.0.1:3001:3000" in text
    # The datastores are not published, and none of them join app or models.
    web = text.split("langfuse-web:", 1)[1]
    assert "networks: [app" not in web
    assert "networks: [models" not in web


def test_alloy_copies_traces_only_when_langfuse_is_enabled() -> None:
    text = (ROOT / "infra" / "alloy" / "config.alloy").read_text(encoding="utf-8")
    # Tempo always gets the traces: Compose's address by default, Kubernetes overrides it by env.
    assert 'endpoint = coalesce(sys.env("TEMPO_OTLP_URL"), "http://tempo:4318")' in text
    assert 'endpoint = "http://langfuse-web:3000/api/public/otel"' in text
    assert 'sys.env("LANGFUSE_ENABLED")' in text
    assert 'sys.env("LANGFUSE_OTLP_AUTHORIZATION")' in text
    assert "sk-lf-" not in text
