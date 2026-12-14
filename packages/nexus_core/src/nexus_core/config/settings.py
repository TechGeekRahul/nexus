"""Process settings loaded from the environment.

LLM provider model ids live here as the mapping for the aliases ``nexus-fast``,
``nexus-smart``, ``nexus-embed``, and ``nexus-rerank``. Application code uses
the alias.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Every field is settable with a ``NEXUS_`` variable."""

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("nexus_dev_password")

    redis_url: str = "redis://localhost:6379/0"
    redis_queue_name: str = "nexus:arq"

    llm_fast_model: str = "ollama/llama3.2"
    llm_smart_model: str = "ollama/llama3.1"
    llm_embed_model: str = "ollama/nomic-embed-text"
    llm_rerank_model: str = "ollama/bge-reranker-v2-m3"
    ollama_base_url: str = "http://localhost:11434"

    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"
    otel_service_name: str = "nexus"

    langfuse_enabled: bool = False
    langfuse_host: str = "http://localhost:3001"
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")

    demo_repo: str = ""
    fernet_key: SecretStr = SecretStr("")

    github_token: SecretStr = SecretStr("")
    github_webhook_secret: SecretStr = SecretStr("")
    github_app_id: str = ""
    github_app_private_key: SecretStr = SecretStr("")

    slack_signing_secret: SecretStr = SecretStr("")
    slack_bot_token: SecretStr = SecretStr("")

    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: SecretStr = SecretStr("")
    jira_webhook_secret: SecretStr = SecretStr("")

    web_origin: str = "http://localhost:3000"
    session_secret: SecretStr = SecretStr("nexus_dev_session")
    admin_email: str = ""
    admin_password: SecretStr = SecretStr("")
    admin_principals: str = "org:*"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process settings, cached for the lifetime of the process."""
    return Settings()
