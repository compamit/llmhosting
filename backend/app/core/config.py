from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: SecretStr
    jwt_secret: SecretStr
    jwt_issuer: str = "enterprise-llm-architect"
    jwt_audience: str = "enterprise-llm-architect-api"
    access_token_seconds: int = Field(default=900, ge=60, le=3600)
    refresh_token_seconds: int = Field(default=604800, ge=3600, le=2592000)
    cookie_secure: bool = True
    allowed_origins: list[str] = Field(default_factory=list)
    storage_backend: str = "local"
    storage_root: Path = Path("data/evidence")
    graph_backend: Literal["postgres", "neo4j"] = "postgres"
    neo4j_uri: str = "bolt://127.0.0.1:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr | None = None
    neo4j_database: str = "neo4j"
    llm_provider: str | None = None
    azure_openai_endpoint: str | None = None
    azure_openai_api_key: SecretStr | None = None
    azure_openai_deployment_name: str | None = None
    knowledge_llm_model: str | None = None
    knowledge_llm_api_key: SecretStr | None = None
    knowledge_llm_enabled: bool = True
    knowledge_llm_base_url: str = "https://api.openai.com/v1"
    knowledge_llm_auth: Literal["bearer", "api-key", "none"] = "bearer"
    knowledge_llm_response: Literal["json_schema", "json_object"] = "json_schema"
    vision_model: str | None = None
    vision_api_key: SecretStr | None = None
    vision_enabled: bool = True
    vision_base_url: str = "https://api.openai.com/v1"
    vision_auth: Literal["bearer", "api-key", "none"] = "bearer"
    ocr_max_regions: int = Field(default=48, ge=1, le=200)

    @model_validator(mode="after")
    def configure_providers(self):
        provider = (self.llm_provider or "").strip().lower().replace("-", "_").replace(" ", "_")
        if provider in {"azure", "azure_openai"}:
            for prefix in ("knowledge_llm", "vision"):
                if not getattr(self, f"{prefix}_enabled") or getattr(self, f"{prefix}_model"):
                    continue
                if not self.azure_openai_endpoint or not self.azure_openai_deployment_name:
                    raise ValueError("Set AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_DEPLOYMENT_NAME for Azure OpenAI")
                base = self.validate_model_url(self.azure_openai_endpoint)
                endpoint = urlsplit(base)
                if endpoint.scheme != "https" or endpoint.path not in {"", "/openai/v1"}:
                    raise ValueError("AZURE_OPENAI_ENDPOINT must be an HTTPS resource URL or its /openai/v1 base")
                setattr(self, f"{prefix}_base_url", base if endpoint.path else f"{base}/openai/v1")
                setattr(self, f"{prefix}_model", self.azure_openai_deployment_name)
                setattr(self, f"{prefix}_api_key", self.azure_openai_api_key)
                setattr(self, f"{prefix}_auth", "api-key")
        if self.graph_backend == "neo4j" and (
            self.neo4j_password is None or not self.neo4j_password.get_secret_value().strip()
        ):
            raise ValueError("NEO4J_PASSWORD is required when GRAPH_BACKEND=neo4j")
        if self.knowledge_llm_enabled and self.knowledge_llm_model and self.knowledge_llm_auth != "none" and (
            self.knowledge_llm_api_key is None or not self.knowledge_llm_api_key.get_secret_value().strip()
        ):
            raise ValueError("KNOWLEDGE_LLM_API_KEY is required when KNOWLEDGE_LLM_MODEL is set")
        if self.vision_enabled and self.vision_model and self.vision_auth != "none" and (
            self.vision_api_key is None or not self.vision_api_key.get_secret_value().strip()
        ):
            raise ValueError("VISION_API_KEY is required when VISION_MODEL is set")
        return self

    @field_validator("knowledge_llm_base_url", "vision_base_url")
    @classmethod
    def validate_model_url(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.query or url.fragment:
            raise ValueError("Model base URLs must be HTTP(S) URLs without credentials, queries, or fragments")
        return value.rstrip("/")

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("JWT_SECRET must contain at least 32 bytes")
        return value

    @field_validator("allowed_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parts = urlsplit(origin)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or "*" in parts.netloc
                or parts.username is not None
                or parts.path
                or parts.query
                or parts.fragment
            ):
                raise ValueError("ALLOWED_ORIGINS must contain exact HTTP(S) origins")
        return origins
