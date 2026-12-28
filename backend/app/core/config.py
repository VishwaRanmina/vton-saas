from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # App & Runtime
    APP_NAME: str = "VTON SaaS API"
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    CORS_ALLOWED_ORIGINS: str = ""

    # Storage and provider routing
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    S3_ENDPOINT_URL: str = ""
    S3_BUCKET: str = ""
    S3_ACCESS_KEY_ID: str = Field(default="", repr=False)
    S3_SECRET_ACCESS_KEY: str = Field(default="", repr=False)
    STORAGE_URL_SIGNING_KEY: str = Field(default="local-development-only", repr=False)
    STORAGE_URL_EXPIRY_SECONDS: int = Field(default=900, ge=60, le=86400)
    PRIMARY_PROVIDER: Literal["fashn", "gemini"] = "gemini"
    PROVIDER_FALLBACK_ENABLED: bool = False
    FASHN_API_BASE_URL: str = "https://api.fashn.ai"
    FASHN_POLL_INTERVAL_SECONDS: float = Field(default=2.0, ge=0.1, le=10.0)
    PROVIDER_TIMEOUT_SECONDS: int = Field(default=150, ge=5, le=300)
    FASHN_ESTIMATED_COST_LKR: Decimal = Decimal("0.00")
    GEMINI_ESTIMATED_COST_LKR: Decimal = Decimal("0.00")

    # Request abuse protection and integrations
    TRUST_PROXY_HEADERS: bool = False
    TRUSTED_PROXY_IPS: list[str] = Field(default_factory=list)
    TRUSTED_PROXY_COUNT: int = Field(default=1, ge=1, le=16)
    TURNSTILE_ENABLED: bool = False
    TURNSTILE_SECRET_KEY: str = Field(default="", repr=False)
    MAX_REQUEST_BODY_BYTES: int = Field(default=16 * 1024 * 1024, ge=1024, le=32 * 1024 * 1024)
    ASYNC_TRYON_JOBS: bool = True
    JOB_TIMEOUT_SECONDS: int = Field(default=180, ge=10, le=900)
    SHOPIFY_API_SECRET: str = Field(default="", repr=False)

    DAILY_SPEND_CAP_LKR: Decimal = Decimal("5000.00")
    DISCORD_WEBHOOK_URL: str = Field(default="", repr=False)
    TELEGRAM_BOT_TOKEN: str = Field(default="", repr=False)
    TELEGRAM_CHAT_ID: str = ""

    # Try-On Safety & Cost Controls
    MOCK_AI_MODE: bool = True
    AUTO_DELETE_MINUTES: int = Field(
        default=15,
        ge=5,
        le=120,
        validation_alias=AliasChoices("AUTO_DELETE_MINUTES", "IMAGE_RETENTION_MINUTES"),
    )
    ALLOW_EMPTY_ALLOWED_DOMAINS: bool = False
    MAX_CONCURRENT_TRYONS_GLOBAL: int = Field(default=5, ge=1, le=100)
    MAX_CONCURRENT_TRYONS_PER_STORE: int = Field(default=2, ge=1, le=20)
    AI_TIMEOUT_SECONDS: int = Field(default=25, ge=5, le=90)

    # Database (Required — default නැති නිසා .env එකේ අනිවාර්යයෙන් තියෙන්න ඕනේ)
    DATABASE_URL: str = Field(repr=False)
    DB_USE_PGBOUNCER: bool = False  # Supabase port 6543 නම් True කරන්න

  
    GEMINI_IMAGE_MODEL: str = ""
    GEMINI_VISION_MODEL: str = ""
    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"
    RESULTS_DIR: str = "generated_results"
    
    # AI Provider Keys (Backend only)
    GEMINI_API_KEY: str = Field(default="", repr=False)
    FASHN_API_KEY: str = Field(default="", repr=False)

    # Admin CORS (Comma-separated string in .env)
    ALLOWED_ADMIN_ORIGINS: str = ""

    # Ops Alerts

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_async_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must start with 'postgresql+asyncpg://' for async SQLAlchemy."
            )
        return value

    @property
    def admin_origins_list(self) -> list[str]:
        if not self.ALLOWED_ADMIN_ORIGINS.strip():
            return []
        return [
            origin.strip()
            for origin in self.ALLOWED_ADMIN_ORIGINS.split(",")
            if origin.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
