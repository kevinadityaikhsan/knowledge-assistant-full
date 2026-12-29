"""Settings read from environment variables."""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_env: str = "development"

    mongodb_uri: str
    mongodb_db: str = "knowledge"
    neo4j_uri: str = "bolt://neo4j:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str
    redis_url: str = "redis://redis:6379/0"

    s3_endpoint: str = "http://rustfs:9000"
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str = "knowledge-assistant"

    litellm_url: str = "http://litellm:4000"
    litellm_api_key: str
    # mock answers every model call in process with canned responses.
    llm_mode: Literal["live", "mock"] = "live"
    embedding_url: str = "http://embedding:8000"
    mem0_url: str = "http://mem0:8000"
    mem0_api_key: str = ""
    mem0_admin_password: str = ""
    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str = ""
    memory_directory: str = "/var/lib/knowledge-memory"
    memory_collection: str = "personal_memories"
    max_saved_memories: int = Field(default=100, ge=1)
    gotenberg_url: str = "http://gotenberg:3000"
    mlflow_tracking_uri: str = ""

    # Used by the API only, so the worker leaves them empty.
    jwt_secret: str = ""
    first_admin_email: str = ""
    first_admin_password: str = ""
    first_admin_name: str = "Admin"
    cookie_secure: bool = True

    access_token_minutes: int = 15
    refresh_token_days: int = 7
    file_link_minutes: int = 5

    user_daily_cost_limit_usd: float = 1.00
    llm_concurrency: int = Field(default=8, ge=1)
    # Each provider account's limits, in the units its provider publishes, which every call shares.
    openai_requests_per_minute: int = Field(default=5_000, gt=0)
    openai_tokens_per_minute: int = Field(default=2_000_000, gt=0)
    typesafe_requests_per_second: int = Field(default=80, gt=0)
    typesafe_tokens_per_second: int = Field(default=100_000, gt=0)
    # The LiteLLM config, which states each alias's model, tier, time and price for the API too.
    litellm_config: str = "/etc/litellm/config.yaml"

    chat_compaction_tokens: int = Field(default=16_000, ge=4096)
    max_pending_uploads: int = 5
    max_upload_bytes: int = 20 * 1024 * 1024
    max_pages: int = 100

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def repeats_provider_faults(self) -> bool:
        """Whether a call a provider fails in passing is asked again, as development never does."""
        # Development raises a provider's first fault, so each one is seen at its cause.
        return not self.is_development


settings = Settings()
