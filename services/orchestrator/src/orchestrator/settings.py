from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gateway_url: str = Field("http://gateway:8000", alias="GATEWAY_URL")
    gateway_api_key: str = Field("", alias="CHAT_APP_API_KEY")
    tools_api_url: str = Field("http://tools-api:8000", alias="TOOLS_API_URL")
    tools_api_token: str = Field("", alias="TOOLS_API_TOKEN")
    history_turns: int = Field(6, alias="HISTORY_TURNS")
    request_timeout_s: float = Field(60.0, alias="ORCHESTRATOR_TIMEOUT_S")
