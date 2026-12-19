"""Async persistence interfaces for accounts and identity records."""

from collections.abc import Mapping
from typing import Literal

from sqlalchemy import func, or_, select, text, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from src.database.models.main.main_model import (
    Address,
    Cart,
    EArchive,
    Person,
    PhoneNumber,
    Token,
    Verification,
    Wishlist,
)


async def create_person(
    session: AsyncSession,
    person: Person,
    phone: PhoneNumber,
    email_verification: Verification,
    phone_verification: Verification,
) -> Person:
    """Create a person record during registration.

    Args:
        session: Database session for the registration transaction.
        person: Person record with a hashed password.
        phone: Phone number record.
        email_verification: Email verification record.
        phone_verification: Phone verification record.

    Returns:
        The persisted person record.
    """
    person.status = person.status or "Active"
    session.add(person)
    await session.flush()
    phone.person_id = person.person_id
    phone.is_primary = True
    email_verification.person_id = person.person_id
    phone_verification.person_id = person.person_id
    session.add_all([phone, email_verification, phone_verification])
    session.add_all(
        [Cart(person_id=person.person_id), Wishlist(person_id=person.person_id)]
    )
    await session.flush()
    return person


async def get_person_by_id(session: AsyncSession, person_id: int) -> Person | None:
    """Find a person by primary key.

    Args:
        session: Database session to query.
        person_id: Person identifier.

    Returns:
        The person record, or ``None`` when it does not exist.
    """
    return await session.scalar(select(Person).where(Person.person_id == person_id))


async def get_person_by_username(session: AsyncSession, username: str) -> Person | None:
    """Find a person by their unique username for authentication.

    Args:
        session: Database session to query.
        username: Username supplied during login.

    Returns:
        The person record, or ``None`` when it does not exist.
    """
    return await session.scalar(select(Person).where(Person.username == username))


async def get_person_by_email(session: AsyncSession, email: str) -> Person | None:
    """Find a person by their unique email address.

    Args:
        session: Database session to query.
        email: Email address to look up.

    Returns:
        The person record, or ``None`` when it does not exist.
    """
    return await session.scalar(select(Person).where(Person.email == email))


async def update_person_profile(
    session: AsyncSession, person_id: int, changes: Mapping[str, object]
) -> Person | None:
    """Update a person's profile fields and modification timestamp.

    Args:
        session: Database session for the update.
        person_id: Person whose profile is updated.
        changes: Fields explicitly supplied by the profile request.

    Returns:
        The updated person, or ``None`` when the person does not exist.
    """
    person = await get_person_by_id(session, person_id)
    if person is None:
        return None
    allowed_fields = {
        "first_name",
        "middle_name",
        "last_name",
        "email",
        "password_hash",
    }
    for field, value in changes.items():
        if field in allowed_fields:
            setattr(person, field, value)
    person.updated_at = func.sysutcdatetime()
    await session.flush()
    return person


async def close_person_account(session: AsyncSession, person_id: int) -> Person | None:
    """Soft-delete an account and revoke its active tokens.

    The API layer must reject accounts with in-flight orders before calling
    this operation.

    Args:
        session: Database session for the account closure transaction.
        person_id: Account to close.

    Returns:
        The updated person, or ``None`` when the person does not exist.
    """
    person = await get_person_by_id(session, person_id)
    if person is None:
        return None
    person.status = "Deleted"
    person.updated_at = func.sysutcdatetime()
    await session.execute(
        update(Token)
        .where(Token.person_id == person_id, Token.revoked_at.is_(None))
        .values(revoked_at=func.sysutcdatetime())
    )
    await session.flush()
    return person


async def list_people(
    session: AsyncSession,
    *,
    role: str | None = None,
    status: str | None = None,
    search: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Person], int]:
    """List accounts matching optional filters and pagination.

    Args:
        session: Database session to query.
        role: Optional account role filter.
        status: Optional account status filter.
        search: Optional match against username, email, and names.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        A tuple containing matching people and the total number of matches.
    """
    filters = []
    if role is not None:
        filters.append(Person.role == role)
    if status is not None:
        filters.append(Person.status == status)
    if search:
        pattern = f"%{search}%"
        filters.append(
            or_(
                Person.username.ilike(pattern),
                Person.email.ilike(pattern),
                Person.first_name.ilike(pattern),
                Person.last_name.ilike(pattern),
            )
        )
    count_stmt = select(func.count()).select_from(Person).where(*filters)
    total = await session.scalar(count_stmt) or 0
    stmt = (
        select(Person)
        .options(
            load_only(
                Person.person_id,
                Person.role,
                Person.username,
                Person.first_name,
                Person.middle_name,
                Person.last_name,
                Person.email,
                Person.status,
                Person.created_at,
                Person.updated_at,
            )
        )
        .where(*filters)
        .order_by(Person.created_at.desc(), Person.person_id.desc())
        .offset(max(page - 1, 0) * limit)
        .limit(limit)
    )
    people = list((await session.scalars(stmt)).all())
    return people, total


async def update_person_status(
    session: AsyncSession,
    person_id: int,
    status: Literal["Active", "Inactive", "Deleted"],
) -> Person | None:
    """Update account status and revoke tokens when disabling an account.

    Args:
        session: Database session for the update.
        person_id: Person whose status is changed.
        status: New account status.

    Returns:
        The updated person, or ``None`` when the person does not exist.
    """
    person = await get_person_by_id(session, person_id)
    if person is None:
        return None
    person.status = status
    person.updated_at = func.sysutcdatetime()
    if status in {"Inactive", "Deleted"}:
        await session.execute(
            update(Token)
            .where(Token.person_id == person_id, Token.revoked_at.is_(None))
            .values(revoked_at=func.sysutcdatetime())
        )
    await session.flush()
    return person


async def list_phone_numbers(
    session: AsyncSession, person_id: int
) -> list[PhoneNumber]:
    """List phone numbers owned by a person.

    Args:
        session: Database session to query.
        person_id: Owner of the phone numbers.

    Returns:
        The person's phone records.
    """
    stmt = (
        select(PhoneNumber)
        .where(PhoneNumber.person_id == person_id)
        .order_by(PhoneNumber.is_primary.desc(), PhoneNumber.phone_id.asc())
    )
    return list((await session.scalars(stmt)).all())


async def get_phone_number(
    session: AsyncSession, person_id: int, phone_id: int
) -> PhoneNumber | None:
    """Find a phone number belonging to a specific person.

    Args:
        session: Database session to query.
        person_id: Expected phone owner.
        phone_id: Phone number identifier.

    Returns:
        The owned phone record, or ``None`` when it is not found.
    """
    stmt = select(PhoneNumber).where(
        PhoneNumber.person_id == person_id,
        PhoneNumber.phone_id == phone_id,
    )
    return await session.scalar(stmt)


async def create_phone_number(
    session: AsyncSession, phone_number: PhoneNumber
) -> PhoneNumber:
    """Create a phone number record.

    Args:
        session: Database session for the insert.
        phone_number: Phone record to persist.

    Returns:
        The persisted phone record.
    """
    if phone_number.is_primary:
        await session.execute(
            update(PhoneNumber)
            .where(
                PhoneNumber.person_id == phone_number.person_id,
                PhoneNumber.is_primary == true(),
            )
            .values(is_primary=False)
        )
    session.add(phone_number)
    await session.flush()
    return phone_number


async def set_primary_phone_number(
    session: AsyncSession, person_id: int, phone_id: int
) -> PhoneNumber | None:
    """Promote an owned phone and clear the person's previous primary phone.

    Args:
        session: Database session for the primary-phone transaction.
        person_id: Owner of the phone number.
        phone_id: Phone number to promote.

    Returns:
        The promoted phone, or ``None`` when it is not owned by the person.
    """
    phone = await get_phone_number(session, person_id, phone_id)
    if phone is None:
        return None
    await session.execute(
        update(PhoneNumber)
        .where(
            PhoneNumber.person_id == person_id,
            PhoneNumber.is_primary == true(),
            PhoneNumber.phone_id != phone_id,
        )
        .values(is_primary=False)
    )
    phone.is_primary = True
    await session.flush()
    return phone


async def delete_phone_number(
    session: AsyncSession, person_id: int, phone_id: int
) -> bool:
    """Delete an owned phone number subject to primary-phone rules.

    Args:
        session: Database session for the deletion.
        person_id: Owner of the phone number.
        phone_id: Phone number to delete.

    Returns:
        Whether a phone number was deleted.
    """
    phone = await get_phone_number(session, person_id, phone_id)
    if phone is None:
        return False
    if phone.is_primary:
        other_phone_id = await session.scalar(
            select(PhoneNumber.phone_id).where(
                PhoneNumber.person_id == person_id,
                PhoneNumber.phone_id != phone_id,
            )
        )
        if other_phone_id is not None:
            return False
    await session.delete(phone)
    await session.flush()
    return True


async def list_addresses(session: AsyncSession, person_id: int) -> list[Address]:
    """List a person's addresses with the default address first.

    Args:
        session: Database session to query.
        person_id: Owner of the addresses.

    Returns:
        Address records ordered by default status and identifier.
    """
    stmt = (
        select(Address)
        .where(Address.person_id == person_id)
        .order_by(Address.is_default.desc(), Address.address_id.asc())
    )
    return list((await session.scalars(stmt)).all())


async def get_address(
    session: AsyncSession, person_id: int, address_id: int
) -> Address | None:
    """Find an address belonging to a specific person.

    Args:
        session: Database session to query.
        person_id: Expected address owner.
        address_id: Address identifier.

    Returns:
        The owned address, or ``None`` when it is not found.
    """
    stmt = select(Address).where(
        Address.person_id == person_id,
        Address.address_id == address_id,
    )
    return await session.scalar(stmt)


async def create_address(session: AsyncSession, address: Address) -> Address:
    """Create an address record.

    Args:
        session: Database session for the insert.
        address: Address record to persist.

    Returns:
        The persisted address record.
    """
    existing_count = await session.scalar(
        select(func.count())
        .select_from(Address)
        .where(Address.person_id == address.person_id)
    )
    if address.is_default or not existing_count:
        await session.execute(
            update(Address)
            .where(
                Address.person_id == address.person_id,
                Address.is_default == true(),
            )
            .values(is_default=False)
        )
        address.is_default = True
    session.add(address)
    await session.flush()
    return address


async def update_address(
    session: AsyncSession,
    person_id: int,
    address_id: int,
    changes: Mapping[str, object],
) -> Address | None:
    """Update an address owned by a person.

    Args:
        session: Database session for the update.
        person_id: Expected address owner.
        address_id: Address to update.
        changes: Fields explicitly supplied by the address request.

    Returns:
        The updated address, or ``None`` when it is not owned by the person.
    """
    address = await get_address(session, person_id, address_id)
    if address is None:
        return None
    if changes.get("is_default") is True:
        await session.execute(
            update(Address)
            .where(
                Address.person_id == person_id,
                Address.address_id != address_id,
                Address.is_default == true(),
            )
            .values(is_default=False)
        )
    allowed_fields = {
        "title",
        "recipient_name",
        "recipient_phone",
        "country",
        "province",
        "district",
        "neighborhood",
        "street",
        "building_no",
        "apartment_no",
        "zip_code",
        "is_default",
    }
    for field, value in changes.items():
        if field in allowed_fields:
            setattr(address, field, value)
    await session.flush()
    return address


async def delete_address(
    session: AsyncSession, person_id: int, address_id: int
) -> bool:
    """Delete an address belonging to a specific person.

    Args:
        session: Database session for the deletion.
        person_id: Expected address owner.
        address_id: Address to delete.

    Returns:
        Whether an address was deleted.
    """
    address = await get_address(session, person_id, address_id)
    if address is None:
        return False
    await session.delete(address)
    await session.flush()
    return True


async def get_earchive(session: AsyncSession, person_id: int) -> EArchive | None:
    """Get the optional billing profile for a person.

    Args:
        session: Database session to query.
        person_id: Owner of the billing profile.

    Returns:
        The billing profile, or ``None`` when it is not configured.
    """
    return await session.scalar(select(EArchive).where(EArchive.person_id == person_id))


async def upsert_earchive(session: AsyncSession, earchive: EArchive) -> EArchive:
    """Create or update a person's unique billing profile.

    Args:
        session: Database session for the upsert.
        earchive: Billing profile values to persist.

    Returns:
        The persisted billing profile.
    """
    existing = await get_earchive(session, earchive.person_id)
    if existing is None:
        session.add(earchive)
        await session.flush()
        return earchive
    for field in (
        "customer_type",
        "company_title",
        "tc_no",
        "tax_office",
        "tax_number",
    ):
        setattr(existing, field, getattr(earchive, field))
    await session.flush()
    return existing


async def create_verification(
    session: AsyncSession, verification: Verification
) -> Verification:
    """Persist a verification request containing a code hash.

    Args:
        session: Database session for the insert.
        verification: Verification record with a hashed code and expiry.

    Returns:
        The persisted verification record.
    """
    session.add(verification)
    await session.flush()
    return verification


async def get_pending_verification(
    session: AsyncSession, person_id: int, verification_id: int
) -> Verification | None:
    """Find an unconfirmed verification owned by a person.

    Args:
        session: Database session to query.
        person_id: Expected verification owner.
        verification_id: Verification identifier.

    Returns:
        An eligible verification record, or ``None`` when it is unavailable.
    """
    stmt = select(Verification).where(
        Verification.person_id == person_id,
        Verification.verification_id == verification_id,
        Verification.verified_at.is_(None),
        Verification.expires_at > func.sysutcdatetime(),
        Verification.attempt_count < 5,
    )
    return await session.scalar(stmt)


async def increment_verification_attempts(
    session: AsyncSession, verification_id: int
) -> Verification | None:
    """Increment the failed-attempt counter for a verification.

    Args:
        session: Database session for the update.
        verification_id: Verification whose attempt count is incremented.

    Returns:
        The updated verification, or ``None`` when it does not exist.
    """
    stmt = (
        update(Verification)
        .where(
            Verification.verification_id == verification_id,
            Verification.verified_at.is_(None),
            Verification.attempt_count < 5,
        )
        .values(attempt_count=Verification.attempt_count + 1)
        .returning(Verification)
    )
    result = await session.scalar(stmt)
    await session.flush()
    return result


async def confirm_verification(
    session: AsyncSession, person_id: int, verification_id: int
) -> Verification | None:
    """Mark an eligible verification as confirmed.

    Args:
        session: Database session for the confirmation.
        person_id: Expected verification owner.
        verification_id: Verification to confirm.

    Returns:
        The confirmed record, or ``None`` when it is unavailable.
    """
    verification = await get_pending_verification(session, person_id, verification_id)
    if verification is None:
        return None
    verification.verified_at = func.sysutcdatetime()
    await session.flush()
    return verification


async def create_token(session: AsyncSession, token: Token) -> Token:
    """Persist a token record containing only a token hash.

    Args:
        session: Database session for the insert.
        token: Token record with expiry and client metadata.

    Returns:
        The persisted token record.
    """
    session.add(token)
    await session.flush()
    return token


async def get_valid_token_by_hash(
    session: AsyncSession, token_hash: str
) -> tuple[Token, Person] | None:
    """Find an unexpired token belonging to an active person.

    Args:
        session: Database session to query.
        token_hash: Hash of the presented bearer token.

    Returns:
        The token and its person, or ``None`` when authentication fails.
    """
    stmt = (
        select(Token, Person)
        .join(Person, Person.person_id == Token.person_id)
        .where(
            Token.token_hash == token_hash,
            Token.revoked_at.is_(None),
            Token.expires_at > func.sysutcdatetime(),
            Person.status == "Active",
        )
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    await session.execute(
        text("EXEC sp_set_session_context N'person_id', :pid"),
        {"pid": row[1].person_id},
    )
    return (row[0], row[1])


async def revoke_token(session: AsyncSession, token_hash: str) -> bool:
    """Revoke a token by setting its revocation timestamp.

    Args:
        session: Database session for the update.
        token_hash: Hash of the token to revoke.

    Returns:
        Whether an active token was revoked.
    """
    stmt = (
        update(Token)
        .where(Token.token_hash == token_hash, Token.revoked_at.is_(None))
        .values(revoked_at=func.sysutcdatetime())
        .returning(Token.token_id)
    )
    result = await session.scalar(stmt)
    await session.flush()
    return result is not None


async def revoke_active_tokens(session: AsyncSession, person_id: int) -> int:
    """Revoke all active tokens belonging to a person.

    Args:
        session: Database session for the update.
        person_id: Owner of the tokens to revoke.

    Returns:
        The number of tokens revoked.
    """
    stmt = (
        update(Token)
        .where(Token.person_id == person_id, Token.revoked_at.is_(None))
        .values(revoked_at=func.sysutcdatetime())
        .returning(Token.token_id)
    )
    result = await session.execute(stmt)
    await session.flush()
    return len(result.scalars().all())
