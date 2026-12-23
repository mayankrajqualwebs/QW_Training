"""
Standalone Configuration for Document Completion Studio
=====================================================
Independent environment variables (separate DB, JWT secret, storage provider, port, CORS).
Production safeguards reject local storage and mock AI at startup.
"""

from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "Document Completion Studio API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: Literal["development", "test", "production"] = "development"

    # Independent PostgreSQL databases
    DATABASE_URL: str
    TEST_DATABASE_URL: str | None = None

    # Independent JWT secret
    JWT_SECRET: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Explicit storage provider selection (never falls back to local in production)
    STORAGE_PROVIDER: Literal["s3", "local"] = "s3"
    LOCAL_STORAGE_DIR: str = "./storage_data"

    # Independent S3 storage configuration (used when STORAGE_PROVIDER=s3)
    AWS_REGION: str | None = None
    AWS_S3_BUCKET: str | None = None
    AWS_PROFILE: str | None = None

    # AI provider configuration
    AI_PROVIDER: Literal["gemini", "mock"] = "gemini"
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"

    # Frontend CORS origins (comma-separated)
    CORS_ORIGINS: str = "http://localhost:5174,http://127.0.0.1:5174"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_production_safeguards(self) -> "Settings":
        if self.ENVIRONMENT == "production":
            if self.STORAGE_PROVIDER == "local":
                raise ValueError(
                    "STORAGE_PROVIDER=local is forbidden when ENVIRONMENT=production."
                )
            if self.AI_PROVIDER == "mock":
                raise ValueError(
                    "AI_PROVIDER=mock is forbidden when ENVIRONMENT=production."
                )
            if not self.AWS_S3_BUCKET or not self.AWS_REGION:
                raise ValueError(
                    "AWS_S3_BUCKET and AWS_REGION are required when ENVIRONMENT=production."
                )
            if not self.GEMINI_API_KEY:
                raise ValueError(
                    "GEMINI_API_KEY is required when ENVIRONMENT=production."
                )
        return self


settings = Settings()
