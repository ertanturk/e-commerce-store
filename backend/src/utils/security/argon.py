from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

MAX_PASSWORD_BYTES = 1024


@lru_cache(maxsize=1)
def _get_hasher() -> PasswordHasher:
    return PasswordHasher()


class Argon2PasswordHasher:
    def __init__(self) -> None:
        self._hasher = _get_hasher()

    def hash_password(self, password: str) -> str:
        if not password or not password.strip():
            raise ValueError("Password cannot be empty or whitespace only")
        if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError("Password exceeds maximum allowed length")
        return self._hasher.hash(password)

    def verify_password(self, password: str, hashed_password: str) -> bool:
        if not password or not password.strip():
            return False
        if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            return False
        try:
            return self._hasher.verify(hashed_password, password)
        except VerifyMismatchError, InvalidHashError:
            return False

    def needs_rehash(self, hashed_password: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(hashed_password)
        except InvalidHashError:
            return False
