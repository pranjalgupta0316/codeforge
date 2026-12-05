"""Application settings loaded from environment variables.

All secrets come from the environment; nothing secret has a usable default in
production (``Settings.validate_production`` refuses to start otherwise).
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-insecure-secret-change-me"  # noqa: S105 - placeholder, rejected in production


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CODEFORGE_", extra="ignore")

    environment: str = "development"  # development | test | production
    database_url: str = "sqlite:///./codeforge.db"
    redis_url: str | None = None  # when set, background jobs go to Celery
    secret_key: str = DEV_SECRET
    # Fernet key used to encrypt GitHub tokens at rest. Derived from secret_key if unset.
    token_encryption_key: str | None = None

    frontend_url: str = "http://localhost:5173"
    backend_public_url: str = "http://localhost:8000"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_api_url: str = "https://api.github.com"
    github_oauth_url: str = "https://github.com"

    access_token_ttl_minutes: int = 60 * 12
    cookie_secure: bool = False

    # Repository analysis limits (protect the worker from huge/malicious archives)
    max_archive_bytes: int = 80 * 1024 * 1024
    max_extracted_bytes: int = 300 * 1024 * 1024
    max_files_analyzed: int = 5000
    max_file_bytes_parsed: int = 400 * 1024

    # Sandboxed test execution (requires a Docker daemon on the worker host)
    sandbox_enabled: bool = False
    sandbox_timeout_seconds: int = 600
    sandbox_memory: str = "1g"
    sandbox_cpus: str = "1.0"

    auth_rate_limit_per_minute: int = 10

    # Single-container deployments: serve the built SPA from this directory (same origin as /api).
    static_dir: str | None = None
    # Explicit opt-in for demo hosting without a managed database: allows SQLite in production
    # and tells the UI that data is not durable. Never enable for real use.
    ephemeral_storage: bool = False

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def validate_production(self) -> None:
        if not self.is_production:
            return
        problems = []
        if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
            problems.append("CODEFORGE_SECRET_KEY must be set to a random value of 32+ chars")
        if self.database_url.startswith("sqlite") and not self.ephemeral_storage:
            problems.append("CODEFORGE_DATABASE_URL must point to PostgreSQL in production")
        if not self.cookie_secure:
            problems.append("CODEFORGE_COOKIE_SECURE must be true in production")
        if problems:
            raise RuntimeError("Invalid production configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
