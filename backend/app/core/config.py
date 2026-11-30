from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "dev", "test", "staging", "prod"]
ProviderName = Literal["gemini", "claude", "azure_openai"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="BAC_", extra="ignore")

    env: Environment = "local"
    app_name: str = "BA Copilot API"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["http://localhost:3000"]
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://bacopilot:bacopilot@localhost:5432/bacopilot"
    db_pool_size: int = 10
    # CA certificate of a managed PostgreSQL (e.g. Aiven's ca.pem). When set, the server certificate and host name
    # are verified, not just encrypted. Relative paths are resolved from the backend folder.
    database_ca_file: str = ""

    # --- Microsoft Entra ID ---
    auth_disabled: bool = False
    entra_tenant_id: str = ""
    entra_api_audience: str = ""

    # --- Storage ---
    storage_backend: Literal["local", "azure"] = "local"
    local_storage_path: str = "./.data/uploads"
    azure_storage_account_url: str = ""
    azure_storage_container: str = "documents"
    max_upload_mb: int = 50

    # --- LLM ---
    llm_primary: ProviderName = "gemini"
    llm_fallback: ProviderName | Literal["none"] = "none"
    llm_concurrency: int = 4
    llm_max_chunk_chars: int = 40_000
    # API keys are read from the process env *or* backend/.env (pydantic-settings does not export .env values to
    # os.environ, so an SDK's own env lookup would miss a key that only lives in .env).
    gemini_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY", "BAC_GEMINI_API_KEY"),
    )
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_tokens: int = 32_000  # thinking tokens count toward this on Gemini 3.x
    gemini_rpm: int = 10  # client-side throttle; raise it on a paid tier (0 disables)
    gemini_max_retries: int = 5
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "BAC_ANTHROPIC_API_KEY")
    )
    anthropic_model: str = "claude-opus-5-5"
    anthropic_max_tokens: int = 16_000
    azure_openai_endpoint: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_api_key: str = ""
    azure_openai_max_tokens: int = 16_000

    @model_validator(mode="after")
    def _guard_prod(self) -> "Settings":
        if self.env in ("staging", "prod"):
            if self.auth_disabled:
                raise ValueError("BAC_AUTH_DISABLED is not allowed in staging/prod")
            if not (self.entra_tenant_id and self.entra_api_audience):
                raise ValueError("Entra tenant and audience are required in staging/prod")
            if self.storage_backend != "azure":
                raise ValueError("Azure Blob storage is required in staging/prod")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
