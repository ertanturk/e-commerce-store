import logging
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import and_, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import (
    Address,
    EArchive,
    Person,
    PhoneNumber,
    Verification,
)
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.order_repository import account_has_in_flight_orders
from ...database.repositories.main.person_repository import (
    close_person_account,
    confirm_verification,
    create_address,
    create_phone_number,
    create_verification,
    delete_address,
    delete_phone_number,
    get_earchive,
    get_person_by_email,
    get_valid_token_by_hash,
    increment_verification_attempts,
    list_addresses,
    list_people,
    list_phone_numbers,
    set_primary_phone_number,
    update_address,
    update_person_profile,
    update_person_status,
    upsert_earchive,
)
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...providers.dependencies import get_email_provider, get_sms_provider
from ...providers.notification.base import VerificationRequest
from ...schemas.account import (
    AccountListQuery,
    AccountListResponse,
    AddressDetailResponse,
    AddressListResponse,
    ConfirmVerificationRequest,
    ConfirmVerificationResponse,
    CreateAddressRequest,
    CreatePhoneRequest,
    CreateVerificationRequest,
    CreateVerificationResponse,
    DeleteProfileResponse,
    EArchiveDetailResponse,
    PersonResponse,
    PhoneResponse,
    ProfileResponse,
    UpdateAccountStatusRequest,
    UpdateAccountStatusResponse,
    UpdateAddressRequest,
    UpdatePhoneRequest,
    UpdateProfileRequest,
    UpdateProfileResponse,
    UpsertEArchiveRequest,
)
from ...schemas.common import MessageResponse, PersonStatus, VerificationType
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.argon import Argon2PasswordHasher
from ...utils.security.jwt import JWTTokenProvider
from ...utils.security.otp import OTP

logger = logging.getLogger(__name__)


class AccountsService:
    """Manage customer profile, identity, and administrator account operations.

    Args:
        main_database: Session for account and order data.
        telemetry_database: Session for telemetry sessions and events.
        argon2: Password hasher used when a customer changes a password.
        otp: OTP generator and verifier for contact verification.
        jwt: Provider used to hash and validate bearer tokens.
    """

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        argon2: Argon2PasswordHasher,
        otp: OTP,
        jwt: JWTTokenProvider,
    ) -> None:
        """Bind the request-scoped sessions and shared security providers."""
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.argon2 = argon2
        self.otp = otp
        self.jwt = jwt

    async def me_get(
        self, raw_token: str, session_token: UUID | None = None
    ) -> ProfileResponse:
        """Return the authenticated profile and record a profile-view event.

        Args:
            raw_token: Bearer token from the request.
            session_token: Optional active telemetry session to associate with the
                person and the ``page_view`` event.

        Returns:
            The person, phone numbers, addresses, and optional billing profile.

        Raises:
            UnauthorizedException: The bearer token is invalid or expired.
            InternalServerException: Profile data could not be loaded.
        """
        person = await self._get_authenticated_person(raw_token)
        try:
            phones = await list_phone_numbers(self.main_database, person.person_id)
            addresses = await list_addresses(self.main_database, person.person_id)
            earchive = await get_earchive(self.main_database, person.person_id)
        except Exception as exc:
            logger.exception("Failed to load account profile")
            raise InternalServerException("Failed to load account profile") from exc

        await self._record_profile_view(session_token, person.person_id)
        logger.info("Account profile retrieved")
        return ProfileResponse(
            person=PersonResponse.model_validate(person),
            phones=phones,
            addresses=addresses,
            earchive=earchive,
        )

    async def me_patch(
        self, raw_token: str, payload: UpdateProfileRequest
    ) -> UpdateProfileResponse:
        """Update profile fields and optionally replace the account password.

        Args:
            raw_token: Bearer token from the request.
            payload: Explicit profile fields and optional password change.

        Returns:
            The updated person profile.

        Raises:
            UnauthorizedException: The bearer token is invalid or expired.
            ConflictException: The email is in use or has not been verified.
            ForbiddenException: The current password does not match.
            InternalServerException: The profile update failed.
        """
        person = await self._get_authenticated_person(raw_token)
        changes = payload.model_dump(
            exclude_unset=True,
            exclude={"current_password", "new_password"},
        )

        if payload.email is not None:
            new_email = str(payload.email)
            if new_email != person.email:
                existing_person = await get_person_by_email(
                    self.main_database, new_email
                )
                if (
                    existing_person is not None
                    and existing_person.person_id != person.person_id
                ):
                    raise ConflictException("Email address is already in use")

                verified_email = await self.main_database.scalar(
                    select(Verification.verification_id).where(
                        Verification.person_id == person.person_id,
                        Verification.type == "Email",
                        Verification.target_value == new_email,
                        Verification.verified_at.is_not(None),
                    )
                )
                if verified_email is None:
                    raise ConflictException("Email address has not been verified")
                changes["email"] = new_email

        if payload.new_password is not None:
            if not self.argon2.verify_password(
                payload.current_password or "", person.password_hash
            ):
                logger.warning("Profile password update rejected")
                raise ForbiddenException("Current password does not match")
            try:
                changes["password_hash"] = self.argon2.hash_password(
                    payload.new_password
                )
            except ValueError as exc:
                raise ConflictException("New password is invalid") from exc

        try:
            updated_person = await update_person_profile(
                self.main_database, person.person_id, changes
            )
            if updated_person is None:
                raise NotFoundException("Account not found")
            await self.main_database.refresh(updated_person)
            await self.main_database.commit()
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Profile update conflicted with an account constraint")
            raise ConflictException(
                "Profile update conflicts with existing data"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update account profile")
            raise InternalServerException("Failed to update profile") from exc

        logger.info("Account profile updated")
        return UpdateProfileResponse(
            person=PersonResponse.model_validate(updated_person)
        )

    async def me_delete(self, raw_token: str) -> DeleteProfileResponse:
        """Soft-delete the authenticated account when no active orders remain.

        Args:
            raw_token: Bearer token from the request.

        Returns:
            The account-closure confirmation.

        Raises:
            UnauthorizedException: The bearer token is invalid or expired.
            ConflictException: The account has an in-flight order.
            InternalServerException: The account could not be closed.
        """
        person = await self._get_authenticated_person(raw_token)
        if await account_has_in_flight_orders(self.main_database, person.person_id):
            raise ConflictException("Cannot close an account with active orders")

        try:
            closed_person = await close_person_account(
                self.main_database, person.person_id
            )
            if closed_person is None:
                raise NotFoundException("Account not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to close account")
            raise InternalServerException("Failed to close account") from exc

        logger.info("Account closed")
        return DeleteProfileResponse()

    async def me_deactivate(self, raw_token: str) -> MessageResponse:
        """Temporarily suspend the authenticated account and revoke its tokens."""
        person = await self._get_authenticated_person(raw_token)
        try:
            inactive_person = await update_person_status(
                self.main_database, person.person_id, "Inactive"
            )
            if inactive_person is None:
                raise NotFoundException("Account not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to suspend account")
            raise InternalServerException("Failed to suspend account") from exc

        logger.info("Account suspended")
        return MessageResponse(message="Account suspended successfully")

    async def me_phone_post(
        self, raw_token: str, payload: CreatePhoneRequest
    ) -> PhoneResponse:
        """Add a phone number to the authenticated account.

        Args:
            raw_token: Bearer token from the request.
            payload: Phone number and optional primary-phone flag.

        Returns:
            The created phone number.
        """
        person = await self._get_authenticated_person(raw_token)
        existing_phone_id = await self.main_database.scalar(
            select(PhoneNumber.phone_id).where(
                PhoneNumber.calling_code == payload.calling_code,
                PhoneNumber.phone_number == payload.phone_number,
            )
        )
        if existing_phone_id is not None:
            raise ConflictException("Phone number is already registered")

        phone = PhoneNumber(
            person_id=person.person_id,
            calling_code=payload.calling_code,
            phone_number=payload.phone_number,
            is_primary=payload.is_primary,
        )
        try:
            await create_phone_number(self.main_database, phone)
            await self.main_database.commit()
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Phone number creation conflicted with a unique constraint")
            raise ConflictException("Phone number is already registered") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to add phone number")
            raise InternalServerException("Failed to add phone number") from exc

        logger.info("Phone number added")
        return PhoneResponse(phone_number=phone)

    async def me_phone_patch(
        self, raw_token: str, phone_id: int, payload: UpdatePhoneRequest
    ) -> PhoneResponse:
        """Set an owned phone number as the account's primary number.

        Args:
            raw_token: Bearer token from the request.
            phone_id: Phone number identifier to promote.
            payload: Requested primary status.

        Returns:
            The updated phone number.

        Raises:
            NotFoundException: The phone is not owned by the account.
        """
        person = await self._get_authenticated_person(raw_token)
        if not payload.is_primary:
            raise ConflictException("A phone update must select the primary number")
        try:
            phone = await set_primary_phone_number(
                self.main_database, person.person_id, phone_id
            )
            if phone is None:
                raise NotFoundException("Phone number not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update primary phone number")
            raise InternalServerException("Failed to update phone number") from exc

        logger.info("Primary phone number updated")
        return PhoneResponse(phone_number=phone)

    async def me_phone_delete(self, raw_token: str, phone_id: int) -> MessageResponse:
        """Delete an owned phone number unless it is primary with alternatives.

        Args:
            raw_token: Bearer token from the request.
            phone_id: Phone number identifier to delete.

        Returns:
            A phone-deletion confirmation.

        Raises:
            NotFoundException: The phone is not owned by the account.
            ConflictException: A primary phone cannot be removed while another
                phone exists; promote another phone first.
        """
        person = await self._get_authenticated_person(raw_token)
        phone = await self.main_database.scalar(
            select(PhoneNumber).where(
                PhoneNumber.person_id == person.person_id,
                PhoneNumber.phone_id == phone_id,
            )
        )
        if phone is None:
            raise NotFoundException("Phone number not found")

        try:
            deleted = await delete_phone_number(
                self.main_database, person.person_id, phone_id
            )
            if not deleted:
                raise ConflictException(
                    "Promote another phone number before deleting the primary number"
                )
            await self.main_database.commit()
        except ConflictException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete phone number")
            raise InternalServerException("Failed to delete phone number") from exc

        logger.info("Phone number deleted")
        return MessageResponse(message="Phone number deleted")

    async def me_addresses_get(self, raw_token: str) -> AddressListResponse:
        """List addresses owned by the authenticated account.

        Args:
            raw_token: Bearer token from the request.

        Returns:
            The account's addresses, with the default address first.
        """
        person = await self._get_authenticated_person(raw_token)
        try:
            addresses = await list_addresses(self.main_database, person.person_id)
        except Exception as exc:
            logger.exception("Failed to list account addresses")
            raise InternalServerException("Failed to list addresses") from exc
        logger.info("Account addresses retrieved")
        return AddressListResponse(addresses=addresses)

    async def me_addresses_post(
        self, raw_token: str, payload: CreateAddressRequest
    ) -> AddressDetailResponse:
        """Create an address for the authenticated account.

        Args:
            raw_token: Bearer token from the request.
            payload: Address fields and optional default selection.

        Returns:
            The created address.
        """
        person = await self._get_authenticated_person(raw_token)
        address_values = payload.model_dump(exclude={"is_default"})
        address = Address(person_id=person.person_id, **address_values)
        if payload.is_default is not None:
            address.is_default = payload.is_default
        try:
            await create_address(self.main_database, address)
            await self.main_database.commit()
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Address creation conflicted with a database constraint")
            raise ConflictException("Address could not be created") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create account address")
            raise InternalServerException("Failed to create address") from exc

        logger.info("Account address created")
        return AddressDetailResponse(address=address)

    async def me_addresses_patch(
        self, raw_token: str, address_id: int, payload: UpdateAddressRequest
    ) -> AddressDetailResponse:
        """Update an address owned by the authenticated account.

        Args:
            raw_token: Bearer token from the request.
            address_id: Address identifier to update.
            payload: Fields supplied for the partial update.

        Returns:
            The updated address.

        Raises:
            NotFoundException: The address is not owned by the account.
        """
        person = await self._get_authenticated_person(raw_token)
        changes = payload.model_dump(exclude_unset=True)
        if changes.get("is_default") is None:
            changes.pop("is_default", None)
        try:
            address = await update_address(
                self.main_database, person.person_id, address_id, changes
            )
            if address is None:
                raise NotFoundException("Address not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException(
                "Address update conflicts with existing data"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update account address")
            raise InternalServerException("Failed to update address") from exc

        logger.info("Account address updated")
        return AddressDetailResponse(address=address)

    async def me_addresses_delete(
        self, raw_token: str, address_id: int
    ) -> MessageResponse:
        """Delete an address owned by the authenticated account.

        Args:
            raw_token: Bearer token from the request.
            address_id: Address identifier to delete.

        Returns:
            An address-deletion confirmation.

        Raises:
            NotFoundException: The address is not owned by the account.
        """
        person = await self._get_authenticated_person(raw_token)
        try:
            deleted = await delete_address(
                self.main_database, person.person_id, address_id
            )
            if not deleted:
                raise NotFoundException("Address not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete account address")
            raise InternalServerException("Failed to delete address") from exc

        logger.info("Account address deleted")
        return MessageResponse(message="Address deleted")

    async def me_earchive_get(self, raw_token: str) -> EArchiveDetailResponse:
        """Return the authenticated account's optional billing profile.

        Args:
            raw_token: Bearer token from the request.

        Returns:
            The billing profile, or ``None`` if it is not configured.
        """
        person = await self._get_authenticated_person(raw_token)
        try:
            earchive = await get_earchive(self.main_database, person.person_id)
        except Exception as exc:
            logger.exception("Failed to retrieve billing profile")
            raise InternalServerException("Failed to retrieve billing profile") from exc
        logger.info("Billing profile retrieved")
        return EArchiveDetailResponse(earchive=earchive)

    async def me_earchive_put(
        self, raw_token: str, payload: UpsertEArchiveRequest
    ) -> EArchiveDetailResponse:
        """Create or replace the authenticated account's billing profile.

        Args:
            raw_token: Bearer token from the request.
            payload: Validated Individual or Company billing fields.

        Returns:
            The persisted billing profile.
        """
        person = await self._get_authenticated_person(raw_token)
        earchive = EArchive(person_id=person.person_id, **payload.model_dump())
        try:
            saved = await upsert_earchive(self.main_database, earchive)
            await self.main_database.commit()
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException(
                "Billing profile conflicts with account data"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to save billing profile")
            raise InternalServerException("Failed to save billing profile") from exc

        logger.info("Billing profile saved")
        return EArchiveDetailResponse(earchive=saved)

    async def me_verifications_post(
        self, raw_token: str, payload: CreateVerificationRequest
    ) -> CreateVerificationResponse:
        """Generate, persist, and dispatch a contact verification code.

        Args:
            raw_token: Bearer token from the request.
            payload: Verification type and destination.

        Returns:
            Verification identifier, destination, and expiry. The raw OTP is
            delivered out of band and is never returned or logged.
        """
        person = await self._get_authenticated_person(raw_token)
        code = self.otp.generate_otp()
        expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=10)
        verification = Verification(
            person_id=person.person_id,
            type=payload.type,
            target_value=payload.target_value,
            code_hash=self.otp.hash_otp(code),
            expires_at=expires_at,
        )

        try:
            await create_verification(self.main_database, verification)
            provider = (
                get_email_provider() if payload.type == "Email" else get_sms_provider()
            )
            await provider.send_verification_code(
                VerificationRequest(
                    channel=payload.type,
                    target=payload.target_value,
                    code=code,
                )
            )
            await self.main_database.commit()
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create or dispatch a contact verification")
            raise InternalServerException("Failed to send verification code") from exc

        logger.info("Contact verification code dispatched")
        return CreateVerificationResponse(
            verification_id=verification.verification_id,
            type=payload.type,
            target_value=verification.target_value,
            expires_at=expires_at,
        )

    async def _get_registration_verification(
        self, payload: ConfirmVerificationRequest
    ) -> Verification:
        """Resolve only the original email/phone pair for a pending registration.

        Both IDs must identify the first verification rows for the person's
        current email and primary phone. This prevents a later account-level
        verification request from using the unauthenticated registration path.
        """
        email_id = payload.registration_email_verification_id
        phone_id = payload.registration_phone_verification_id
        if email_id is None or phone_id is None:
            raise UnauthorizedException(
                "Bearer token or registration verification IDs are required"
            )
        if email_id == phone_id or payload.verification_id not in {email_id, phone_id}:
            raise NotFoundException("Verification record not found")

        result = await self.main_database.scalars(
            select(Verification).where(
                Verification.verification_id.in_((email_id, phone_id))
            )
        )
        supplied_pair = result.all()
        if len(supplied_pair) != 2:
            raise NotFoundException("Verification record not found")

        records_by_type = {record.type: record for record in supplied_pair}
        email_verification = records_by_type.get("Email")
        phone_verification = records_by_type.get("Phone")
        if (
            email_verification is None
            or phone_verification is None
            or email_verification.person_id != phone_verification.person_id
        ):
            raise NotFoundException("Verification record not found")

        person = await self.main_database.get(Person, email_verification.person_id)
        primary_phone = await self.main_database.scalar(
            select(PhoneNumber).where(
                PhoneNumber.person_id == email_verification.person_id,
                PhoneNumber.is_primary == true(),
            )
        )
        if (
            person is None
            or person.status != "Active"
            or person.role != "Customer"
            or primary_phone is None
            or email_verification.target_value != person.email
            or phone_verification.target_value
            != f"+{primary_phone.calling_code}{primary_phone.phone_number}"
            or (
                email_verification.verified_at is not None
                and phone_verification.verified_at is not None
            )
        ):
            raise NotFoundException("Verification record not found")

        initial_result = await self.main_database.scalars(
            select(Verification)
            .where(
                Verification.person_id == person.person_id,
                or_(
                    and_(
                        Verification.type == "Email",
                        Verification.target_value == person.email,
                    ),
                    and_(
                        Verification.type == "Phone",
                        Verification.target_value
                        == f"+{primary_phone.calling_code}{primary_phone.phone_number}",
                    ),
                ),
            )
            .order_by(Verification.verification_id.asc())
        )
        first_by_type: dict[str, Verification] = {}
        for record in initial_result.all():
            first_by_type.setdefault(record.type, record)

        if (
            first_by_type.get("Email") is None
            or first_by_type.get("Phone") is None
            or first_by_type["Email"].verification_id != email_id
            or first_by_type["Phone"].verification_id != phone_id
        ):
            raise NotFoundException("Verification record not found")

        return (
            email_verification
            if payload.verification_id == email_id
            else phone_verification
        )

    async def me_verifications_confirm_post(
        self, raw_token: str | None, payload: ConfirmVerificationRequest
    ) -> ConfirmVerificationResponse:
        """Confirm a contact OTP for an authenticated user or a registration pair.

        Authenticated requests may confirm only a verification owned by the
        bearer-token user. Unauthenticated requests must provide both IDs from
        the initial registration response; they are accepted only when they
        identify the initial email/phone pair for the same pending account.

        Args:
            raw_token: Optional bearer token from the request.
            payload: Verification ID, OTP, and optional registration pair IDs.

        Returns:
            The confirmed verification record.

        Raises:
            UnauthorizedException: No bearer token or registration pair was supplied.
            NotFoundException: The verification does not belong to the account or
                is not part of its initial registration pair.
            ConflictException: It is expired, already used, or out of attempts.
            ForbiddenException: The submitted code is incorrect.
        """
        if raw_token is not None:
            person = await self._get_authenticated_person(raw_token)
            verification = await self.main_database.scalar(
                select(Verification).where(
                    Verification.person_id == person.person_id,
                    Verification.verification_id == payload.verification_id,
                )
            )
        else:
            verification = await self._get_registration_verification(payload)
        if verification is None:
            raise NotFoundException("Verification record not found")

        if verification.verified_at is not None:
            return ConfirmVerificationResponse(
                verification_id=verification.verification_id,
                type=cast(VerificationType, verification.type),
                target_value=verification.target_value,
                verified_at=verification.verified_at,
            )

        expires_at = verification.expires_at
        if expires_at.tzinfo is not None:
            expires_at = expires_at.astimezone(UTC).replace(tzinfo=None)
        if (
            expires_at <= datetime.now(UTC).replace(tzinfo=None)
            or verification.attempt_count >= 5
        ):
            raise ConflictException("Verification expired or maximum attempts exceeded")

        if not self.otp.verify_otp(payload.code, verification.code_hash):
            try:
                await increment_verification_attempts(
                    self.main_database, verification.verification_id
                )
                await self.main_database.commit()
            except Exception as exc:
                await self.main_database.rollback()
                logger.exception("Failed to record an invalid verification attempt")
                raise InternalServerException("Failed to confirm verification") from exc
            logger.warning("Contact verification rejected: invalid code")
            raise ForbiddenException("Invalid verification code")

        try:
            confirmed = await confirm_verification(
                self.main_database, verification.person_id, verification.verification_id
            )
            if confirmed is None:
                await self.main_database.rollback()
                raise ConflictException("Verification is no longer pending")
            await self.main_database.refresh(confirmed, attribute_names=["verified_at"])
            await self.main_database.commit()
        except ConflictException:
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Contact destination is already verified") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to confirm contact verification")
            raise InternalServerException("Failed to confirm verification") from exc

        if confirmed.verified_at is None:
            logger.error("Confirmed verification has no confirmation timestamp")
            raise InternalServerException("Failed to confirm verification")
        logger.info("Contact verification confirmed")
        return ConfirmVerificationResponse(
            verification_id=confirmed.verification_id,
            type=cast(VerificationType, confirmed.type),
            target_value=confirmed.target_value,
            verified_at=confirmed.verified_at,
        )

    async def accounts_get(
        self, raw_token: str, query: AccountListQuery
    ) -> AccountListResponse:
        """List accounts for an administrator with filters and pagination.

        Args:
            raw_token: Bearer token from the request.
            query: Optional role, status, and search filters with page limits.

        Returns:
            Matching accounts and pagination metadata.

        Raises:
            ForbiddenException: The authenticated account is not an administrator.
        """
        await self._get_admin_person(raw_token)
        try:
            people, total = await list_people(
                self.main_database,
                role=query.role,
                status=query.status,
                search=query.search,
                page=query.page,
                limit=query.limit,
            )
        except Exception as exc:
            logger.exception("Failed to list accounts")
            raise InternalServerException("Failed to list accounts") from exc

        pages = (total + query.limit - 1) // query.limit
        logger.info("Admin account list retrieved")
        return AccountListResponse(
            items=[PersonResponse.model_validate(person) for person in people],
            pagination={
                "page": query.page,
                "limit": query.limit,
                "total_items": total,
                "total_pages": pages,
            },
        )

    async def accounts_status_patch(
        self,
        raw_token: str,
        person_id: int,
        payload: UpdateAccountStatusRequest,
    ) -> UpdateAccountStatusResponse:
        """Change an account status as an administrator.

        Args:
            raw_token: Bearer token from the request.
            person_id: Account whose status is changed.
            payload: New account status.

        Returns:
            The updated account status and timestamp.

        Raises:
            ForbiddenException: The authenticated account is not an administrator.
            NotFoundException: The target account does not exist.
        """
        await self._get_admin_person(raw_token)
        try:
            person = await update_person_status(
                self.main_database, person_id, payload.status
            )
            if person is None:
                raise NotFoundException("Account not found")
            await self.main_database.refresh(person, attribute_names=["updated_at"])
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update account status")
            raise InternalServerException("Failed to update account status") from exc

        logger.info("Account status updated")
        if person.updated_at is None:
            logger.error("Updated account status has no modification timestamp")
            raise InternalServerException("Failed to update account status")
        return UpdateAccountStatusResponse(
            person_id=person.person_id,
            status=cast(PersonStatus, person.status),
            updated_at=person.updated_at,
        )

    async def _get_authenticated_person(self, raw_token: str) -> Person:
        """Resolve an active person from a raw bearer token.

        Args:
            raw_token: Unhashed access token supplied by the caller.

        Returns:
            The active person represented by the token.

        Raises:
            UnauthorizedException: The token is invalid, revoked, or expired.
            InternalServerException: Token validation could not be completed.
        """
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate account access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            logger.warning("Account request rejected: invalid or expired token")
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _get_admin_person(self, raw_token: str) -> Person:
        """Resolve the bearer token and require the administrator role.

        Args:
            raw_token: Unhashed access token supplied by the caller.

        Returns:
            The authenticated administrator.

        Raises:
            ForbiddenException: The person is not an administrator.
        """
        person = await self._get_authenticated_person(raw_token)
        if person.role != "Admin":
            logger.warning(
                "Admin account operation rejected: administrator role required"
            )
            raise ForbiddenException("Admin role required")
        return person

    async def _record_profile_view(
        self, session_token: UUID | None, person_id: int
    ) -> None:
        """Link the active session and persist a profile page-view event.

        Telemetry is best-effort: a telemetry database failure does not prevent
        the account profile from being returned.

        Args:
            session_token: Optional public telemetry session token.
            person_id: Authenticated account viewing the profile.
        """
        if session_token is None:
            return
        try:
            telemetry_session = await get_session_by_token(
                self.telemetry_database, session_token
            )
            if telemetry_session is None:
                await self.telemetry_database.rollback()
                return
            if telemetry_session.person_id not in (None, person_id):
                await self.telemetry_database.rollback()
                logger.warning(
                    "Skipped profile-view event for a session owned by another person"
                )
                return
            if telemetry_session.person_id is None:
                linked = await link_session_person(
                    self.telemetry_database,
                    telemetry_session.session_id,
                    person_id,
                )
                if linked is None:
                    await self.telemetry_database.rollback()
                    return

            event_time = datetime.now(UTC).replace(tzinfo=None)
            event = Event(
                session_id=telemetry_session.session_id,
                person_id=person_id,
                event_type="page_view",
                page_url="/accounts/me",
                occurred_at=event_time,
            )
            await create_events(self.telemetry_database, [event])
            await update_session_last_seen(
                self.telemetry_database, telemetry_session.session_id, event_time
            )
            await self.telemetry_database.commit()
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record account profile view")
