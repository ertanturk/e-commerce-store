from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

ENV_PATH = Path(__file__).parent.parent.parent / ".env"
ALGORITHM = Literal["HS256", "HS384", "HS512"]


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = Field(default=1433, ge=1, le=65535)
    DB_DRIVER: str = "ODBC Driver 18 for SQL Server"
    DB_USER: str | None = None
    DB_PASSWORD: SecretStr | None = None

    MAIN_DB_NAME: str
    TELEMETRY_DB_NAME: str
    LOG_DB_NAME: str

    MAIN_DB_POOL_SIZE: int = Field(default=5, ge=1)
    MAIN_DB_MAX_OVERFLOW: int = Field(default=5, ge=0)

    TELEMETRY_DB_POOL_SIZE: int = Field(default=3, ge=1)
    TELEMETRY_DB_MAX_OVERFLOW: int = Field(default=3, ge=0)

    LOG_DB_POOL_SIZE: int = Field(default=1, ge=1)
    LOG_DB_MAX_OVERFLOW: int = Field(default=2, ge=0)

    def build_url(self, database_name: str) -> URL:
        use_windows_auth = not self.DB_USER and not self.DB_PASSWORD
        return URL.create(
            drivername="mssql+aioodbc",
            username=self.DB_USER or None,
            password=(
                self.DB_PASSWORD.get_secret_value()
                if self.DB_USER and self.DB_PASSWORD
                else None
            ),
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=database_name,
            query={
                "driver": self.DB_DRIVER,
                "ColumnEncryption": "Enabled",
                "TrustServerCertificate": "yes",
                "Trusted_Connection": "yes" if use_windows_auth else "no",
            },
        )


class MockSettings(BaseSettings):
    """Environment-backed secrets required to sign mock webhooks.

    Attributes:
        MOCK_SERVER_URL: Base URL for the mock provider service.
        APP_BASE_URL: Public base URL for this API, including its version prefix.
        PAYMENT_WEBHOOK_SECRET: Secret used to sign payment callbacks.
        SHIPMENT_WEBHOOK_SECRET: Secret used to sign shipment callbacks.
    """

    MOCK_SERVER_URL: str = Field()
    APP_BASE_URL: AnyHttpUrl
    PAYMENT_WEBHOOK_SECRET: SecretStr = Field(min_length=32)
    SHIPMENT_WEBHOOK_SECRET: SecretStr = Field(min_length=32)

    @property
    def PAYMENT_WEBHOOK_URL(self) -> str:
        """Return the payment callback URL under the configured API base URL."""
        return f"{str(self.APP_BASE_URL).rstrip('/')}/payments/webhook"

    @property
    def SHIPMENT_WEBHOOK_URL(self) -> str:
        """Return the shipment callback URL under the configured API base URL."""
        return f"{str(self.APP_BASE_URL).rstrip('/')}/shipments/webhook"

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )


class TokenSettings(BaseSettings):
    """Settings for JWT token generation.

    Attributes:
        JWT_SECRET_KEY: Secret key used to sign JWT tokens.
        JWT_ALGORITHM: Algorithm used to sign JWT tokens.
    """

    JWT_SECRET_KEY: SecretStr = Field(min_length=32)
    JWT_ALGORITHM: ALGORITHM = Field(default="HS256")
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=30)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15)

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )


class OTPSettings(BaseSettings):
    OTP_SECRET_KEY: SecretStr = Field(min_length=32)
    OTP_LENGTH: int = Field(default=6)

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )


class WebsiteSettings(BaseSettings):
    """Environment-backed configuration for the server-rendered storefront."""

    BRAND_NAME: str = "Handmade Creations"
    CONTACT_EMAIL: str = ""
    WHATSAPP_PHONE_E164: str = ""
    PUBLIC_SITE_URL: AnyHttpUrl | None = None
    APP_ENV: str = "development"

    @field_validator("PUBLIC_SITE_URL", mode="before")
    @classmethod
    def _empty_public_site_url_is_unset(cls, value: object) -> object:
        if value is None or str(value).strip().casefold() in {"", "none", "null"}:
            return None
        return value

    model_config = SettingsConfigDict(
        env_file=ENV_PATH,
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_website_settings() -> WebsiteSettings:
    return WebsiteSettings()


@lru_cache(maxsize=1)
def get_token_settings() -> TokenSettings:
    return TokenSettings()


@lru_cache(maxsize=1)
def get_settings() -> MockSettings:
    return MockSettings()


@lru_cache(maxsize=1)
def get_db_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache(maxsize=1)
def get_otp_settings() -> OTPSettings:
    return OTPSettings()
