from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # App & Runtime
    APP_NAME: str = "VTON SaaS API"
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    CORS_ALLOWED_ORIGINS: str = "*"

    DAILY_SPEND_CAP_LKR: Decimal = Decimal("5000.00")
    DISCORD_WEBHOOK_URL: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""

    # Try-On Safety & Cost Controls
    MOCK_AI_MODE: bool = True
    IMAGE_RETENTION_MINUTES: int = Field(default=30, ge=5, le=120)
    MAX_CONCURRENT_TRYONS_GLOBAL: int = Field(default=5, ge=1, le=100)
    MAX_CONCURRENT_TRYONS_PER_STORE: int = Field(default=2, ge=1, le=20)
    AI_TIMEOUT_SECONDS: int = Field(default=25, ge=5, le=90)

    # Database (Required — default නැති නිසා .env එකේ අනිවාර්යයෙන් තියෙන්න ඕනේ)
    DATABASE_URL: str
    DB_USE_PGBOUNCER: bool = False  # Supabase port 6543 නම් True කරන්න

  
    GEMINI_IMAGE_MODEL: str = ""
    GEMINI_VISION_MODEL: str = ""
    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"
    RESULTS_DIR: str = "generated_results"
    
    # AI Provider Keys (Backend only)
    GEMINI_API_KEY: str = ""
    FASHN_API_KEY: str = ""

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