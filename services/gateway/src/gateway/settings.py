from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    client_key_hashes: dict[str, str] = Field(
        default_factory=dict, alias="GATEWAY_CLIENT_KEY_HASHES"
    )
    litellm_base_url: str = Field("http://litellm:4000", alias="LITELLM_BASE_URL")
    litellm_master_key: str = Field("", alias="LITELLM_MASTER_KEY")

    upstream_timeout_s: float = Field(30.0, alias="UPSTREAM_TIMEOUT_S")
    max_request_bytes: int = Field(65_536, alias="MAX_REQUEST_BYTES")
    rate_limit_per_minute: int = Field(120, alias="RATE_LIMIT_PER_MINUTE")

    trusted_outage_mode: Literal["fail_fast", "wait"] = Field(
        "fail_fast", alias="TRUSTED_OUTAGE_MODE"
    )
    trusted_wait_timeout_s: float = Field(10.0, alias="TRUSTED_WAIT_TIMEOUT_S")
    circuit_failure_threshold: int = Field(3, alias="CIRCUIT_FAILURE_THRESHOLD")
    circuit_reset_s: float = Field(15.0, alias="CIRCUIT_RESET_S")

    model_garden_path: str = Field("infra/model_garden.yaml", alias="MODEL_GARDEN_PATH")
    langfuse_enabled: bool = Field(False, alias="LANGFUSE_ENABLED")
