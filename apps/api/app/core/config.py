"""Application configuration and security validation from environment variables."""

from __future__ import annotations

import ipaddress
import os
import secrets
from typing import Any
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SECRET_FRAGMENTS = (
    "development-secret-key",
    "your-secret-key",
    "change-in-production",
    "test-integration-secret-key",
    "default-secret",
    "changeme",
    "secret",
)

_DEFAULT_DB_PASSWORDS = frozenset({"arp_password", "postgres", "password", "changeme", "admin", ""})


class Settings(BaseSettings):
    """Application settings loaded from environment."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Environment & runtime
    APP_ENV: str = Field(default="development")
    DEBUG: bool = Field(default=False)
    REQUIRE_SCHEMA_HEAD_ON_STARTUP: bool = Field(default=False)

    # Database
    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://arp_user:arp_password@localhost:5432/arp_db"
    )
    POSTGRES_USER: str = Field(default="arp_user")
    POSTGRES_PASSWORD: str = Field(default="arp_password")
    POSTGRES_DB: str = Field(default="arp_db")
    POSTGRES_HOST: str = Field(default="localhost")
    POSTGRES_PORT: int = Field(default=5432)

    # Redis / Celery
    REDIS_HOST: str = Field(default="localhost")
    REDIS_PORT: int = Field(default=6379)
    REDIS_PASSWORD: str | None = Field(default=None)
    REDIS_URL: str | None = Field(default=None)
    CELERY_BROKER_URL: str | None = Field(default=None)
    CELERY_RESULT_BACKEND: str | None = Field(default=None)

    # Authentication & sessions
    SECRET_KEY: str = Field(
        default_factory=lambda: secrets.token_urlsafe(32),
        description="Secret key for JWT signing - MUST be explicitly configured in production",
    )
    ALGORITHM: str = Field(default="HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7)
    COOKIE_SECURE: bool | None = Field(default=None)

    # CORS & reverse proxy trust
    ALLOWED_ORIGINS: list[str] | str = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    TRUSTED_PROXY_IPS: list[str] | str = Field(default_factory=list)
    ALLOW_PRIVATE_WEBHOOKS: bool = Field(default=False)

    # API Key
    API_KEY_LENGTH: int = Field(default=32)

    # Rate Limiting
    RATE_LIMIT_ENABLED: bool = Field(default=True)
    RATE_LIMIT_REQUESTS: int = Field(default=100)
    RATE_LIMIT_WINDOW: int = Field(default=60)
    RATE_LIMIT_REGISTER_PER_MIN: int = Field(default=10)
    RATE_LIMIT_LOGIN_PER_MIN: int = Field(default=20)
    RATE_LIMIT_REFRESH_PER_MIN: int = Field(default=30)
    RATE_LIMIT_API_KEY_CREATE_PER_MIN: int = Field(default=20)
    RATE_LIMIT_INGEST_PER_MIN: int = Field(default=600)
    RATE_LIMIT_BATCH_INGEST_PER_MIN: int = Field(default=120)
    RATE_LIMIT_MANAGEMENT_READ_PER_MIN: int = Field(default=300)
    RATE_LIMIT_MANAGEMENT_WRITE_PER_MIN: int = Field(default=120)
    RATE_LIMIT_ANALYTICS_PER_MIN: int = Field(default=120)
    RATE_LIMIT_JOB_REPLAY_PER_MIN: int = Field(default=30)

    # Ingestion resource limits
    MAX_INGEST_BODY_BYTES: int = Field(default=2_097_152)  # 2 MiB
    MAX_BATCH_TRACES: int = Field(default=100)
    MAX_SPANS_PER_TRACE: int = Field(default=500)
    MAX_SPAN_DEPTH: int = Field(default=256)
    MAX_ATTRIBUTES_PER_SPAN: int = Field(default=64)
    MAX_ATTRIBUTE_VALUE_BYTES: int = Field(default=8192)
    MAX_METADATA_NESTING_DEPTH: int = Field(default=8)
    MAX_STRING_LENGTH: int = Field(default=4096)
    MAX_CONCURRENT_INGESTIONS: int = Field(default=32)

    # Outbox, workers & retention
    OUTBOX_BATCH_SIZE: int = Field(default=50)
    OUTBOX_POLL_INTERVAL_SECONDS: float = Field(default=1.0)
    OUTBOX_LEASE_SECONDS: int = Field(default=60)
    WORKER_MAX_ATTEMPTS: int = Field(default=5)
    TRACE_RETENTION_DAYS: int = Field(default=90)
    AUDIT_LOG_RETENTION_DAYS: int = Field(default=365)

    # Metrics protection
    METRICS_TOKEN: str | None = Field(default=None)

    # Production hardening, worker routing, & demo environment restrictions
    STRICT_PRODUCTION_SECRETS: bool = Field(default=False)
    SPLIT_WORKER_QUEUES: bool = Field(default=False)
    JSON_LOGS: bool = Field(default=False)
    ALLOW_PUBLIC_REGISTRATION: bool = Field(default=True)
    REGISTRATION_INVITE_CODE: str | None = Field(default=None)
    ALLOW_LEXICAL_FALLBACK_ON_NEURAL: bool = Field(default=False)
    DEMO_RESTRICTED_MODE: bool = Field(default=False)
    DEMO_MAX_EVAL_ITEMS: int = Field(default=50)
    DEMO_MAX_EXPERIMENT_BUDGET_USD: float = Field(default=1.0)

    # LLM Provider (optional demo)
    GROQ_API_KEY: str | None = Field(default=None)
    GROQ_BASE_URL: str = Field(default="https://api.groq.com/v1")

    @field_validator("APP_ENV")
    @classmethod
    def normalize_env(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in {"development", "test", "staging", "production"}:
            raise ValueError("APP_ENV must be one of development, test, staging, production")
        return normalized

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        return v

    @field_validator("ALLOWED_ORIGINS", "TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def parse_str_list(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                import json

                loaded = json.loads(stripped)
                return [str(item).strip() for item in loaded if str(item).strip()]
            return [part.strip() for part in stripped.split(",") if part.strip()]
        return [str(v)]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def effective_cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.is_production

    @property
    def redis_control_url(self) -> str:
        if self.REDIS_URL:
            return self.REDIS_URL
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/2"

    @property
    def celery_broker_url(self) -> str:
        if self.CELERY_BROKER_URL:
            return self.CELERY_BROKER_URL
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/0"

    @property
    def celery_result_backend(self) -> str:
        if self.CELERY_RESULT_BACKEND:
            return self.CELERY_RESULT_BACKEND
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/1"

    def trusted_proxy_networks(
        self,
    ) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for entry in self.TRUSTED_PROXY_IPS:
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError as exc:
                raise ValueError(f"Invalid TRUSTED_PROXY_IPS entry: {entry}") from exc
        return networks

    def validate_production_security(self, *, env_mapping: dict[str, str] | None = None) -> None:
        """Enforce strict configuration safety when APP_ENV=production."""
        if not self.is_production:
            return

        errors: list[str] = []
        env_map = env_mapping if env_mapping is not None else os.environ

        if "SECRET_KEY" not in env_map or not env_map.get("SECRET_KEY"):
            errors.append("SECRET_KEY must be explicitly provided in production")

        lower_key = self.SECRET_KEY.lower()
        if any(frag in lower_key for frag in _WEAK_SECRET_FRAGMENTS):
            errors.append("SECRET_KEY cannot use a default or placeholder value in production")
        if len(set(self.SECRET_KEY)) < 12:
            errors.append("SECRET_KEY lacks sufficient entropy in production")

        if self.DEBUG:
            errors.append("DEBUG must be false in production")

        if self.COOKIE_SECURE is not True:
            errors.append("COOKIE_SECURE must be explicitly true in production")

        if not self.ALLOWED_ORIGINS:
            errors.append("ALLOWED_ORIGINS must be explicitly configured in production")
        for origin in self.ALLOWED_ORIGINS:
            if origin == "*" or origin.startswith("http://"):
                errors.append(
                    f"Unsafe CORS origin '{origin}' is forbidden in production; "
                    "use explicit https:// origins"
                )

        parsed_db = urlparse(self.DATABASE_URL)
        db_password = parsed_db.password or ""
        if (
            self.POSTGRES_PASSWORD.lower() in _DEFAULT_DB_PASSWORDS
            or db_password.lower() in _DEFAULT_DB_PASSWORDS
        ):
            errors.append("Default or empty PostgreSQL credentials are forbidden in production")
        if parsed_db.hostname in {"0.0.0.0", "localhost", "127.0.0.1"}:
            errors.append(
                "DATABASE_URL host must point to private internal DB networking in production"
            )

        if self.REDIS_HOST in {"0.0.0.0"}:
            errors.append("REDIS_HOST cannot bind to public wildcard 0.0.0.0 in production")

        if self.ALLOW_LEXICAL_FALLBACK_ON_NEURAL:
            errors.append("ALLOW_LEXICAL_FALLBACK_ON_NEURAL must be false in production")

        if self.STRICT_PRODUCTION_SECRETS:
            redis_pw = self.REDIS_PASSWORD or ""
            if len(redis_pw) < 12 or redis_pw.lower() in _DEFAULT_DB_PASSWORDS:
                errors.append("Strong REDIS_PASSWORD (>=12 chars) is required in production")
            metrics_tok = self.METRICS_TOKEN or ""
            if len(metrics_tok) < 16 or any(
                frag in metrics_tok.lower() for frag in _WEAK_SECRET_FRAGMENTS
            ):
                errors.append("Strong METRICS_TOKEN (>=16 chars) is required in production")
            for origin in self.ALLOWED_ORIGINS:
                parsed_orig = urlparse(origin)
                if parsed_orig.hostname in {"localhost", "127.0.0.1"}:
                    errors.append(
                        f"Localhost origin '{origin}' is forbidden under STRICT_PRODUCTION_SECRETS"
                    )

        # Validate trusted proxy CIDRs eagerly
        try:
            self.trusted_proxy_networks()
        except ValueError as exc:
            errors.append(str(exc))

        if errors:
            raise ValueError("Unsafe production configuration: " + "; ".join(errors))


settings = Settings()
