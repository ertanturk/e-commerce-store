import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal, NoReturn
from uuid import UUID

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import Person, PhoneNumber, Token, Verification
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.person_repository import (
    create_person,
    create_token,
    get_person_by_username,
    get_valid_token_by_hash,
    revoke_token,
    update_person_status,
)
from ...database.repositories.telemetry.session_repository import (
    create_events,
    end_session,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...providers.dependencies import get_email_provider, get_sms_provider
from ...providers.notification.base import VerificationRequest
from ...schemas.account import PersonResponse, PhoneNumberResponse
from ...schemas.auth import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    RegisterRequest,
    RegisterResponse,
)
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    UnauthorizedException,
)
from ...utils.security.argon import Argon2PasswordHasher
from ...utils.security.jwt import JWTTokenProvider
from ...utils.security.otp import OTP

logger = logging.getLogger(__name__)


class AuthenticationService:
    """Coordinate account registration, authentication, and identity events.

    Args:
        main_database: Async session for account, verification, and token data.
        telemetry_database: Async session for sessions and analytics events.
        argon2: Password hasher shared by authentication operations.
        otp: OTP generator and verifier.
        jwt: JWT provider for access token creation and hashing.
    """

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        argon2: Argon2PasswordHasher,
        otp: OTP,
        jwt: JWTTokenProvider,
    ) -> None:
        """Initialize the service with its database sessions and security tools.

        Args:
            main_database: Async session for account and authentication data.
            telemetry_database: Async session for telemetry sessions and events.
            argon2: Argon2 password hasher instance.
            otp: OTP service instance.
            jwt: JWT token provider instance.
        """
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.argon2 = argon2
        self.otp = otp
        self.jwt = jwt

    async def register(
        self,
        payload: RegisterRequest,
        session_token: UUID | None = None,
    ) -> RegisterResponse:
        """Create an account with pending contacts and send both verification codes.

        No access token is issued during registration. The caller must verify
        both contact methods before a later login can grant authenticated access.

        Args:
            payload: Validated registration details.
            session_token: Optional anonymous telemetry session to associate
                with the new person after the account transaction commits.

        Returns:
            Account details and the identifiers needed to verify both contacts.

        Raises:
            UnauthorizedException: The email address is already registered.
            ConflictException: The username or phone number is already in use.
            InternalServerException: Registration failed unexpectedly.
        """
        await self._check_registration_conflicts(payload)
        hashed_password = self.argon2.hash_password(payload.password)

        new_person = Person(
            username=payload.username,
            password_hash=hashed_password,
            first_name=payload.first_name,
            middle_name=payload.middle_name,
            last_name=payload.last_name,
            email=str(payload.email),
        )
        new_phone_number = PhoneNumber(
            calling_code=payload.calling_code,
            phone_number=payload.phone_number,
        )

        email_otp = self.otp.generate_otp()
        phone_otp = self.otp.generate_otp()
        expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=10)

        phone_number_verification = Verification(
            type="Phone",
            target_value=f"+{payload.calling_code}{payload.phone_number}",
            code_hash=self.otp.hash_otp(phone_otp),
            expires_at=expires_at,
        )
        email_verification = Verification(
            type="Email",
            target_value=str(payload.email),
            code_hash=self.otp.hash_otp(email_otp),
            expires_at=expires_at,
        )

        try:
            await create_person(
                self.main_database,
                new_person,
                new_phone_number,
                email_verification,
                phone_number_verification,
            )
            await self._send_verification_codes(
                email_target=str(payload.email),
                phone_target=phone_number_verification.target_value,
                email_code=email_otp,
                phone_code=phone_otp,
            )
            await self.main_database.commit()
        except IntegrityError as exc:
            await self._handle_registration_integrity_error(payload, exc)
        except BaseException:
            await self.main_database.rollback()
            raise

        await self._record_auth_event(
            session_token, new_person.person_id, event_type="register"
        )
        logger.info("Account registration completed")

        return RegisterResponse(
            person=PersonResponse(
                person_id=new_person.person_id,
                role=new_person.role,  # ty: ignore
                username=new_person.username,
                first_name=new_person.first_name,
                middle_name=new_person.middle_name,
                last_name=new_person.last_name,
                email=new_person.email,
                status=new_person.status,  # ty: ignore
                created_at=new_person.created_at,
                updated_at=new_person.updated_at,
            ),
            phone_number=PhoneNumberResponse(
                phone_id=new_phone_number.phone_id,
                person_id=new_phone_number.person_id,
                calling_code=new_phone_number.calling_code,
                phone_number=new_phone_number.phone_number,
                is_primary=new_phone_number.is_primary,
            ),
            email_verification_id=email_verification.verification_id,
            phone_verification_id=phone_number_verification.verification_id,
            verification_expires_at=expires_at,
        )

    async def login(
        self,
        payload: LoginRequest,
        ip_address: str | None,
        session_token: UUID | None = None,
    ) -> LoginResponse:
        """Authenticate a verified account and issue a bearer token.

        Args:
            payload: Username and raw password supplied by the client.
            ip_address: Client IP address stored with the token, if available.
            session_token: Optional active anonymous telemetry session to link.

        Returns:
            The authenticated person and a newly issued access token.

        Raises:
            UnauthorizedException: The account credentials are invalid.
            ForbiddenException: Contact verification is incomplete.
            InternalServerException: Account reactivation or token persistence fails.
        """
        # Check the person
        person = await get_person_by_username(self.main_database, payload.username)
        if person is None or person.status == "Deleted":
            logger.warning("Authentication rejected: invalid credentials")
            raise UnauthorizedException("Invalid username or password")

        # Verify password
        if not self.argon2.verify_password(payload.password, person.password_hash):
            logger.warning("Authentication rejected: invalid credentials")
            raise UnauthorizedException("Invalid username or password")

        # Verify that both verifications is complete
        if await self._get_pending_verification(person.person_id):
            logger.warning("Authentication rejected: contact verification incomplete")
            raise ForbiddenException(detail="Verification needs to be completed")

        # If the account is suspended re activate
        if person.status == "Inactive":
            try:
                await update_person_status(
                    self.main_database, person.person_id, "Active"
                )
                person.status = "Active"
            except Exception as e:
                logger.exception("Failed to reactivate account")
                raise InternalServerException(
                    detail="Failed to reactivate account"
                ) from e

        # Generate raw token
        raw_token, token_hash, expires_at = self.jwt.create_token(
            subject=str(person.person_id)
        )
        new_token = Token(
            person_id=person.person_id,
            token_hash=token_hash,
            expires_at=expires_at,
            ip_address=ip_address,
        )
        try:
            await create_token(self.main_database, new_token)
        except Exception as e:
            logger.exception("Failed to create token")
            raise InternalServerException(detail="Failed to create token") from e

        # Commit
        await self.main_database.commit()
        await self._record_auth_event(
            session_token, person.person_id, event_type="login"
        )
        logger.info("Authentication succeeded")

        # Return Response
        return LoginResponse(
            person=PersonResponse.model_validate(person),
            access_token=raw_token,
            expires_at=expires_at,
        )

    async def logout(
        self, raw_token: str, session_token: UUID | None = None
    ) -> LogoutResponse:
        """Revoke a bearer token and end its active telemetry session.

        Args:
            raw_token: Raw access token from the Authorization header.
            session_token: Optional telemetry session to close after logout.

        Returns:
            A success message after the token has been revoked.

        Raises:
            UnauthorizedException: The access token is invalid or expired.
            InternalServerException: Token revocation fails.
        """
        hashed_token = self.jwt.hash_token(raw_token)
        valid_token = await get_valid_token_by_hash(self.main_database, hashed_token)

        if valid_token is None:
            logger.warning("Logout rejected: invalid or expired token")
            raise UnauthorizedException(detail="Invalid token")

        _, person = valid_token
        try:
            if not await revoke_token(self.main_database, hashed_token):
                await self.main_database.rollback()
                raise UnauthorizedException(detail="Invalid token")
            await self.main_database.commit()
        except UnauthorizedException:
            raise
        except Exception as e:
            await self.main_database.rollback()
            logger.exception("Failed to revoke token")
            raise InternalServerException(detail="Failed to revoke token") from e

        await self._record_auth_event(
            session_token, person.person_id, event_type="logout"
        )
        logger.info("Logout completed")
        return LogoutResponse()

    async def _get_pending_verification(self, person_id: int) -> bool:
        """Return whether either primary contact still needs verification.

        Args:
            person_id: Account to check.

        Returns:
            ``True`` unless both the current email and primary phone are verified.
        """
        user_targets_sq = (
            select(
                Person.person_id,
                Person.email,
                func.concat(
                    "+", PhoneNumber.calling_code, PhoneNumber.phone_number
                ).label("full_phone"),
            )
            .join(PhoneNumber, Person.person_id == PhoneNumber.person_id)
            .where(
                Person.person_id == person_id,
                PhoneNumber.is_primary == True,
            )
            .subquery("user_targets")
        )

        stmt = (
            select(func.count(distinct(Verification.type)))
            .join(
                user_targets_sq, Verification.person_id == user_targets_sq.c.person_id
            )
            .where(
                or_(
                    and_(
                        Verification.type == "Email",
                        Verification.target_value == user_targets_sq.c.email,
                    ),
                    and_(
                        Verification.type == "Phone",
                        Verification.target_value == user_targets_sq.c.full_phone,
                    ),
                ),
                Verification.verified_at.is_not(None),
            )
        )

        result = await self.main_database.execute(stmt)
        verified_count = result.scalar_one()

        return verified_count != 2

    async def _send_verification_codes(
        self,
        *,
        email_target: str,
        phone_target: str,
        email_code: str,
        phone_code: str,
    ) -> None:
        """Send generated OTPs through the configured notification providers.

        Args:
            email_target: Address receiving the email OTP.
            phone_target: E.164-like phone target receiving the SMS OTP.
            email_code: Raw email OTP; never written to logs or telemetry.
            phone_code: Raw phone OTP; never written to logs or telemetry.
        """
        results = await asyncio.gather(
            get_email_provider().send_verification_code(
                VerificationRequest(
                    channel="Email", target=email_target, code=email_code
                )
            ),
            get_sms_provider().send_verification_code(
                VerificationRequest(
                    channel="Phone", target=phone_target, code=phone_code
                )
            ),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _record_auth_event(
        self,
        session_token: UUID | None,
        person_id: int,
        *,
        event_type: Literal["register", "login", "logout"],
    ) -> None:
        """Link a session and persist an auth event without blocking auth success.

        Registration and login associate an anonymous session with the account.
        Logout records its event and closes the active session. Telemetry writes
        are best-effort because the account database is the source of truth.

        Args:
            session_token: Optional public token identifying the telemetry session.
            person_id: Authenticated or newly created account identifier.
            event_type: Authentication event to persist.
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
                    "Skipped auth event for a session owned by another person"
                )
                return

            if telemetry_session.person_id is None:
                if event_type == "logout":
                    await self.telemetry_database.rollback()
                    return
                linked_session = await link_session_person(
                    self.telemetry_database,
                    telemetry_session.session_id,
                    person_id,
                )
                if linked_session is None:
                    await self.telemetry_database.rollback()
                    return

            event_time = datetime.now(UTC).replace(tzinfo=None)
            event = Event(
                session_id=telemetry_session.session_id,
                person_id=person_id,
                event_type=event_type,
                page_url=f"/auth/{event_type}",
                occurred_at=event_time,
            )
            await create_events(self.telemetry_database, [event])

            if event_type == "logout":
                await end_session(
                    self.telemetry_database,
                    session_token,
                    person_id=person_id,
                )
            else:
                await update_session_last_seen(
                    self.telemetry_database,
                    telemetry_session.session_id,
                    event_time,
                )
            await self.telemetry_database.commit()
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to persist authentication telemetry event")

    async def _check_registration_conflicts(self, payload: RegisterRequest) -> None:
        """Reject existing registration identifiers before password hashing.

        Args:
            payload: Validated registration details to check.

        Raises:
            UnauthorizedException: The email address is already registered.
            ConflictException: The username or phone number is already in use.
        """
        stmt = (
            select(
                Person.email,
                Person.username,
                PhoneNumber.calling_code,
                PhoneNumber.phone_number,
            )
            .outerjoin(PhoneNumber, PhoneNumber.person_id == Person.person_id)
            .where(
                or_(
                    Person.email == str(payload.email),
                    Person.username == payload.username,
                    (
                        (PhoneNumber.calling_code == payload.calling_code)
                        & (PhoneNumber.phone_number == payload.phone_number)
                    ),
                )
            )
        )
        matches = (await self.main_database.execute(stmt)).all()

        if any(row.email == str(payload.email) for row in matches):
            raise UnauthorizedException("User is already registered.")

        if any(
            row.username == payload.username
            or (
                row.calling_code == payload.calling_code
                and row.phone_number == payload.phone_number
            )
            for row in matches
        ):
            raise ConflictException("Username or phone number is already in use.")

    async def _handle_registration_integrity_error(
        self, payload: RegisterRequest, exc: IntegrityError
    ) -> NoReturn:
        """Translate uniqueness races into the same errors as preflight checks.

        Args:
            payload: Registration values involved in the failed insert.
            exc: Database integrity error raised during persistence.

        Raises:
            UnauthorizedException: The email address is already registered.
            ConflictException: The username or phone number is already in use.
            InternalServerException: No matching uniqueness conflict is found.
        """
        await self.main_database.rollback()
        try:
            await self._check_registration_conflicts(payload)
        except (UnauthorizedException, ConflictException) as conflict:
            raise conflict from exc

        logger.exception("Unexpected IntegrityError during registration")
        raise InternalServerException("Failed to register user.") from exc
