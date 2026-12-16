from typing import Self

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from src.schemas.common import (
    CustomerType,
    ORMModel,
    PaginationResponse,
    PersonRole,
    PersonStatus,
    UTCDatetime,
    VerificationType,
)


class PersonResponse(ORMModel):
    person_id: int
    role: PersonRole
    username: str
    first_name: str
    middle_name: str | None
    last_name: str
    email: str
    status: PersonStatus
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class PhoneNumberResponse(ORMModel):
    phone_id: int
    person_id: int
    calling_code: str
    phone_number: str
    is_primary: bool


class PhoneSummaryResponse(ORMModel):
    phone_id: int
    calling_code: str
    phone_number: str
    is_primary: bool


class AddressResponse(ORMModel):
    address_id: int
    person_id: int
    title: str
    recipient_name: str
    recipient_phone: str
    country: str
    province: str
    district: str
    neighborhood: str
    street: str
    building_no: str
    apartment_no: str | None
    zip_code: str
    is_default: bool


class EArchiveResponse(ORMModel):
    earchive_id: int
    person_id: int
    customer_type: CustomerType
    company_title: str | None
    tc_no: str | None
    tax_office: str | None
    tax_number: str | None


class ProfileResponse(BaseModel):
    person: PersonResponse
    phones: list[PhoneSummaryResponse]
    addresses: list[AddressResponse]
    earchive: EArchiveResponse | None


class UpdateProfileRequest(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=255)
    middle_name: str | None = Field(default=None, max_length=255)
    last_name: str | None = Field(default=None, min_length=1, max_length=255)
    email: EmailStr | None = None
    current_password: str | None = None
    new_password: str | None = Field(default=None, min_length=1, max_length=1024)

    @field_validator("new_password")
    @classmethod
    def _validate_new_password(cls, value: str | None) -> str | None:
        if value is not None and (
            not value.strip() or len(value.encode("utf-8")) > 1024
        ):
            raise ValueError("new_password must be non-empty and at most 1024 bytes")
        return value

    @model_validator(mode="after")
    def _require_current_password(self) -> Self:
        if self.new_password is not None and not self.current_password:
            raise ValueError("current_password is required when new_password is set")
        return self


class UpdateProfileResponse(BaseModel):
    person: PersonResponse


class DeleteProfileResponse(BaseModel):
    message: str = "Account closed successfully"


class CreatePhoneRequest(BaseModel):
    calling_code: str = Field(pattern=r"^[0-9]{1,3}$")
    phone_number: str = Field(min_length=1, max_length=20)
    is_primary: bool = False


class UpdatePhoneRequest(BaseModel):
    is_primary: bool


class PhoneResponse(BaseModel):
    phone_number: PhoneNumberResponse


class AddressListResponse(BaseModel):
    addresses: list[AddressResponse]


class CreateAddressRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    recipient_name: str = Field(min_length=1, max_length=255)
    recipient_phone: str = Field(min_length=1, max_length=25)
    country: str = Field(min_length=1, max_length=100)
    province: str = Field(min_length=1, max_length=100)
    district: str = Field(min_length=1, max_length=100)
    neighborhood: str = Field(min_length=1, max_length=100)
    street: str = Field(min_length=1, max_length=150)
    building_no: str = Field(min_length=1, max_length=20)
    apartment_no: str | None = Field(default=None, max_length=20)
    zip_code: str = Field(min_length=1, max_length=20)
    is_default: bool | None = None


class UpdateAddressRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    recipient_name: str | None = Field(default=None, min_length=1, max_length=255)
    recipient_phone: str | None = Field(default=None, min_length=1, max_length=25)
    country: str | None = Field(default=None, min_length=1, max_length=100)
    province: str | None = Field(default=None, min_length=1, max_length=100)
    district: str | None = Field(default=None, min_length=1, max_length=100)
    neighborhood: str | None = Field(default=None, min_length=1, max_length=100)
    street: str | None = Field(default=None, min_length=1, max_length=150)
    building_no: str | None = Field(default=None, min_length=1, max_length=20)
    apartment_no: str | None = Field(default=None, max_length=20)
    zip_code: str | None = Field(default=None, min_length=1, max_length=20)
    is_default: bool | None = None


class AddressDetailResponse(BaseModel):
    address: AddressResponse


class UpsertEArchiveRequest(BaseModel):
    customer_type: CustomerType
    tc_no: str | None = Field(default=None, min_length=11, max_length=11)
    company_title: str | None = Field(default=None, min_length=1, max_length=255)
    tax_office: str | None = Field(default=None, min_length=1, max_length=100)
    tax_number: str | None = Field(default=None, min_length=1, max_length=10)

    @model_validator(mode="after")
    def _check_customer_type_fields(self) -> Self:
        company_fields = (self.company_title, self.tax_office, self.tax_number)
        if self.customer_type == "Individual":
            if self.tc_no is None or any(v is not None for v in company_fields):
                raise ValueError(
                    "Individual requires tc_no and must not set company_title, "
                    "tax_office or tax_number"
                )
        elif self.tc_no is not None or any(v is None for v in company_fields):
            raise ValueError(
                "Company requires company_title, tax_office and tax_number "
                "and must not set tc_no"
            )
        return self


class EArchiveDetailResponse(BaseModel):
    earchive: EArchiveResponse | None


class CreateVerificationRequest(BaseModel):
    type: VerificationType
    target_value: str = Field(min_length=1, max_length=255)


class CreateVerificationResponse(BaseModel):
    verification_id: int
    type: VerificationType
    target_value: str
    expires_at: UTCDatetime


class ConfirmVerificationRequest(BaseModel):
    verification_id: int
    code: str = Field(min_length=1)
    registration_email_verification_id: int | None = Field(default=None, gt=0)
    registration_phone_verification_id: int | None = Field(default=None, gt=0)


class ConfirmVerificationResponse(BaseModel):
    verification_id: int
    type: VerificationType
    target_value: str
    verified_at: UTCDatetime


class AccountListQuery(BaseModel):
    role: PersonRole | None = None
    status: PersonStatus | None = None
    search: str | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class AccountListResponse(BaseModel):
    items: list[PersonResponse]
    pagination: PaginationResponse


class UpdateAccountStatusRequest(BaseModel):
    status: PersonStatus


class UpdateAccountStatusResponse(BaseModel):
    person_id: int
    status: PersonStatus
    updated_at: UTCDatetime
