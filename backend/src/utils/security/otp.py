import hashlib
import hmac
import secrets

from ...config.settings import OTPSettings, get_otp_settings


class OTP:
    def __init__(self, settings: OTPSettings | None = None) -> None:
        self._settings = settings or get_otp_settings()
        self._secret_key = self._settings.OTP_SECRET_KEY.get_secret_value().encode(
            "utf-8"
        )
        self._length = self._settings.OTP_LENGTH

    def generate_otp(self) -> str:
        """Generates a cryptographically secure numeric OTP with leading zeros."""
        return f"{secrets.randbelow(10**self._length):0{self._length}d}"

    def hash_otp(self, otp: str) -> str:
        """Creates an HMAC-SHA256 hex digest of the OTP."""
        return hmac.new(
            self._secret_key,
            otp.strip().encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def verify_otp(self, plain_otp: str, hashed_otp: str) -> bool:
        """Verifies a plain OTP against a stored hash in constant time."""
        if not plain_otp or not hashed_otp:
            return False

        expected_hash = self.hash_otp(plain_otp)
        return hmac.compare_digest(expected_hash, hashed_otp)
