"""Configuration loading for the mock server."""

from functools import lru_cache
from pathlib import Path

from pydantic import AnyHttpUrl, Field, SecretStr, TypeAdapter, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .logger import get_logger

logger = get_logger(__name__)
_URL_ADAPTER = TypeAdapter(AnyHttpUrl)


def _normalize_origin(url: AnyHttpUrl) -> str:
    """Return a canonical scheme/host/port origin for URL allowlisting."""
    host = url.host or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = {"http": 80, "https": 443}.get(url.scheme)
    port = f":{url.port}" if url.port is not None and url.port != default_port else ""
    return f"{url.scheme}://{host}{port}"


BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / "backend" / ".env"


class MockSettings(BaseSettings):
    """Environment-backed secrets required to sign mock webhooks.

    Attributes:
        MOCK_SERVER_URL: Public base URL used to construct mock response links.
        MOCK_CALLBACK_ALLOWED_ORIGINS: Comma-separated callback origins allowed
            for outbound webhook requests.
        MOCK_INBOX_TOKEN: Optional token required to inspect mock notifications.
        PAYMENT_WEBHOOK_SECRET: Secret used to sign payment callbacks.
        SHIPMENT_WEBHOOK_SECRET: Secret used to sign shipment callbacks.
    """

    MOCK_SERVER_URL: str = Field()
    MOCK_CALLBACK_ALLOWED_ORIGINS: str = "http://localhost:8000,http://127.0.0.1:8000"
    MOCK_INBOX_TOKEN: SecretStr | None = None
    PAYMENT_WEBHOOK_SECRET: SecretStr = Field(min_length=32)
    SHIPMENT_WEBHOOK_SECRET: SecretStr = Field(min_length=32)

    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )

    @field_validator("MOCK_CALLBACK_ALLOWED_ORIGINS")
    @classmethod
    def validate_callback_origins(cls, value: str) -> str:
        """Validate and canonicalize configured callback origins.

        Args:
            value: Comma-separated HTTP or HTTPS origins.

        Returns:
            A comma-separated list of canonical origins.

        Raises:
            ValueError: If an entry is not a bare HTTP(S) origin.
        """
        entries = [entry.strip() for entry in value.split(",") if entry.strip()]
        if not entries:
            raise ValueError("At least one callback origin must be configured")

        origins: list[str] = []
        for entry in entries:
            url = _URL_ADAPTER.validate_python(entry)
            if (
                url.username
                or url.password
                or url.path not in ("", "/")
                or url.query
                or url.fragment
            ):
                raise ValueError("Callback allowlist entries must be bare origins")
            origin = _normalize_origin(url)
            if origin not in origins:
                origins.append(origin)
        return ",".join(origins)

    def allows_callback_url(self, url: AnyHttpUrl) -> bool:
        """Check whether a callback URL's origin is explicitly allowed.

        Args:
            url: Callback destination supplied by a caller.

        Returns:
            Whether the destination matches a configured HTTP(S) origin.
        """
        if url.username or url.password:
            return False
        allowed_origins = set(self.MOCK_CALLBACK_ALLOWED_ORIGINS.split(","))
        return _normalize_origin(url) in allowed_origins


@lru_cache(maxsize=1)
def get_settings() -> MockSettings:
    """Load and cache mock server settings.

    Returns:
        The validated settings instance.
    """
    settings = MockSettings()
    logger.info("Mock server settings loaded", extra={"event": "settings.loaded"})
    return settings
