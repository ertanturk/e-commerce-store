import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from ...config.settings import get_token_settings
from ..exceptions.exceptions import UnauthorizedException


class JWTTokenProvider:
    def __init__(self) -> None:
        self._settings = get_token_settings()

    def create_token(
        self, subject: str, extra_claims: dict[str, Any] | None = None
    ) -> tuple[str, str, datetime]:
        now = datetime.now(UTC).replace(tzinfo=None)
        expires_at = now + timedelta(minutes=self._settings.ACCESS_TOKEN_EXPIRE_MINUTES)

        payload: dict[str, Any] = {
            "sub": subject,
            "iat": now,
            "exp": expires_at,
            "jti": secrets.token_hex(16),
        }
        if extra_claims:
            payload.update(extra_claims)

        raw_token = jwt.encode(
            payload,
            self._settings.JWT_SECRET_KEY.get_secret_value(),
            algorithm=self._settings.JWT_ALGORITHM,
        )
        token_hash = self.hash_token(raw_token)
        return raw_token, token_hash, expires_at

    def verify_token(self, raw_token: str) -> dict[str, Any]:
        try:
            return jwt.decode(
                raw_token,
                self._settings.JWT_SECRET_KEY.get_secret_value(),
                algorithms=[self._settings.JWT_ALGORITHM],
                options={"require": ["exp", "iat", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise UnauthorizedException("Invalid or expired token") from exc

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
