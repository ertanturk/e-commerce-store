"""FastAPI dependencies shared by API routers."""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database.repositories.connection import get_main_session, get_telemetry_session
from ..providers.dependencies import get_shipping_provider
from ..utils.security.argon import Argon2PasswordHasher
from ..utils.security.jwt import JWTTokenProvider
from ..utils.security.otp import OTP
from ..utils.security.signature import SignatureVerifier
from .services.accounts import AccountsService
from .services.authentication import AuthenticationService
from .services.catalog import CatalogService
from .services.orders import OrdersService
from .services.payments import PaymentsService
from .services.promotions import PromotionsService
from .services.reviews import ReviewsService
from .services.shipments import ShipmentsService
from .services.shopping import ShoppingService
from .services.telemetry import TelemetryService


@lru_cache
def get_argon2_hasher() -> Argon2PasswordHasher:
    return Argon2PasswordHasher()


@lru_cache
def get_otp_service() -> OTP:
    return OTP()


@lru_cache
def get_jwt_provider() -> JWTTokenProvider:
    return JWTTokenProvider()


def get_authentication_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    argon2: Annotated[Argon2PasswordHasher, Depends(get_argon2_hasher)],
    otp: Annotated[OTP, Depends(get_otp_service)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> AuthenticationService:
    """Build an authentication service using request-scoped database sessions.

    Args:
        main_database: Session for account and authentication data.
        telemetry_database: Session for telemetry sessions and events.
        argon2: Argon2 password hasher instance.
        otp: OTP service instance.
        jwt_provider: JWT token provider instance.

    Returns:
        An authentication service bound to both request-scoped sessions.
    """
    return AuthenticationService(
        main_database, telemetry_database, argon2, otp, jwt_provider
    )


AuthenticationServiceDep = Annotated[
    AuthenticationService, Depends(get_authentication_service)
]


def get_accounts_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    argon2: Annotated[Argon2PasswordHasher, Depends(get_argon2_hasher)],
    otp: Annotated[OTP, Depends(get_otp_service)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> AccountsService:
    """Build an account service with request-scoped sessions and shared providers.

    Args:
        main_database: Session for account and order data.
        telemetry_database: Session for telemetry sessions and events.
        argon2: Password hasher used for password changes.
        otp: One-time-code generator and verifier.
        jwt_provider: Access-token hashing and validation provider.

    Returns:
        An account service bound to these dependencies.
    """
    return AccountsService(main_database, telemetry_database, argon2, otp, jwt_provider)


AccountsServiceDep = Annotated[AccountsService, Depends(get_accounts_service)]


def get_catalog_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> CatalogService:
    """Build a catalog service with a request-scoped session and shared JWT provider.

    Args:
        main_database: Session for catalog data.
        telemetry_database: Session for browsing events.
        jwt_provider: Access-token hashing and validation provider.

    Returns:
        A catalog service bound to these dependencies.
    """
    return CatalogService(main_database, telemetry_database, jwt_provider)


CatalogServiceDep = Annotated[CatalogService, Depends(get_catalog_service)]


def get_shopping_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> ShoppingService:
    """Build a shopping service with request-scoped data and shared JWT access.

    Args:
        main_database: Session for cart, wishlist, and product data.
        telemetry_database: Session for shopping events.
        jwt_provider: Access-token hashing and validation provider.

    Returns:
        A shopping service bound to these dependencies.
    """
    return ShoppingService(main_database, telemetry_database, jwt_provider)


ShoppingServiceDep = Annotated[ShoppingService, Depends(get_shopping_service)]


def get_promotions_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> PromotionsService:
    """Build a promotions service with request-scoped data and shared JWT access.

    Args:
        main_database: Session for coupons and shopping cart data.

        jwt_provider: Access-token hashing and validation provider.

    Returns:
        A promotions service bound to these dependencies.
    """
    return PromotionsService(main_database, jwt_provider)


PromotionsServiceDep = Annotated[PromotionsService, Depends(get_promotions_service)]


@lru_cache
def get_signature_verifier() -> SignatureVerifier:
    return SignatureVerifier()


def get_payments_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
    verifier: Annotated[SignatureVerifier, Depends(get_signature_verifier)],
) -> PaymentsService:
    """Build the payment service with request-scoped databases and shared security.

    Args:
        main_database: Session for orders and payment records.
        telemetry_database: Session for checkout telemetry.
        jwt_provider: Access-token hashing and validation provider.
        verifier: HMAC verifier for signed provider callbacks.

    Returns:
        A payment service bound to these dependencies.
    """
    shipments = ShipmentsService(
        main_database, jwt_provider, verifier, get_shipping_provider()
    )
    return PaymentsService(
        main_database, telemetry_database, jwt_provider, verifier, shipments
    )


PaymentsServiceDep = Annotated[PaymentsService, Depends(get_payments_service)]


def get_orders_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> OrdersService:
    """Build an order service with request-scoped persistence sessions."""
    return OrdersService(main_database, telemetry_database, jwt_provider)


OrdersServiceDep = Annotated[OrdersService, Depends(get_orders_service)]


def get_reviews_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> ReviewsService:
    """Build a review service using the request-scoped application database."""
    return ReviewsService(main_database, telemetry_database, jwt_provider)


ReviewsServiceDep = Annotated[ReviewsService, Depends(get_reviews_service)]


def get_shipments_service(
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
    verifier: Annotated[SignatureVerifier, Depends(get_signature_verifier)],
) -> ShipmentsService:
    """Build a shipment service with request-scoped storage and HMAC verification."""
    return ShipmentsService(
        main_database, jwt_provider, verifier, get_shipping_provider()
    )


ShipmentsServiceDep = Annotated[ShipmentsService, Depends(get_shipments_service)]


def get_telemetry_service(
    telemetry_database: Annotated[AsyncSession, Depends(get_telemetry_session)],
    main_database: Annotated[AsyncSession, Depends(get_main_session)],
    jwt_provider: Annotated[JWTTokenProvider, Depends(get_jwt_provider)],
) -> TelemetryService:
    """Build telemetry operations with both data stores and token validation."""
    return TelemetryService(telemetry_database, main_database, jwt_provider)


TelemetryServiceDep = Annotated[TelemetryService, Depends(get_telemetry_service)]
