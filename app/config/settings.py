from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    environment: Literal["local", "production"] = "local"
    groq_api_key: SecretStr = SecretStr("")
    tavily_api_key: SecretStr = SecretStr("")
    api_token: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    knowledge_dir: str = ""
    model_cache: str = ".models"
    redis_url: SecretStr = SecretStr("")
    cache_ttl_seconds: int = Field(300, ge=1, le=3600)
    otel_exporter_otlp_traces_endpoint: str = ""
    max_concurrent_runs: int = Field(4, ge=1, le=64)
    requests_per_minute: int = Field(10, ge=1, le=1000)
    run_timeout_seconds: int = Field(90, ge=10, le=180)
    max_completion_tokens: int = Field(2400, ge=512, le=4096)
    max_run_tokens: int = Field(32000, ge=8000, le=100000)

    @model_validator(mode="after")
    def validate_deployment(self):
        if not self.groq_base_url.startswith("https://"):
            raise ValueError("GROQ_BASE_URL requires HTTPS")
        if self.environment == "production":
            if len(self.api_token.get_secret_value()) < 32:
                raise ValueError(
                    "Production requires an API_TOKEN of at least 32 characters"
                )
            if not self.groq_api_key.get_secret_value().strip():
                raise ValueError("Production requires GROQ_API_KEY")
        return self
