from pydantic import BaseModel, EmailStr, Field, field_validator

from src.schemas.account import PersonResponse, PhoneNumberResponse
from src.schemas.common import UTCDatetime
from src.utils.security.argon import MAX_PASSWORD_BYTES


class RegisterRequest(BaseModel):
    username: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1)
    first_name: str = Field(min_length=1, max_length=255)
    middle_name: str | None = Field(default=None, max_length=255)
    last_name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    calling_code: str = Field(pattern=r"^[0-9]{1,3}$")
    phone_number: str = Field(min_length=1, max_length=20)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        """Reject passwords that the Argon2 hasher cannot safely process."""
        if not value.strip():
            raise ValueError("Password cannot be empty or whitespace only")
        if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError(f"Password cannot exceed {MAX_PASSWORD_BYTES} UTF-8 bytes")
        return value


class RegisterResponse(BaseModel):
    person: PersonResponse
    phone_number: PhoneNumberResponse
    email_verification_id: int
    phone_verification_id: int
    verification_expires_at: UTCDatetime
    message: str = "Verification codes sent; verify both contacts before logging in."


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1)


class LoginResponse(BaseModel):
    person: PersonResponse
    access_token: str
    expires_at: UTCDatetime


class LogoutResponse(BaseModel):
    message: str = "Logged out successfully"
