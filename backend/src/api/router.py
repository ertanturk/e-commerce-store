"""Aggregate all API routers under one application router."""

from fastapi import APIRouter

from .routers.accounts import router as accounts_router
from .routers.authentication import router as authentication_router
from .routers.catalog import router_categories, router_products
from .routers.comments import router as comments_router
from .routers.orders import router as orders_router
from .routers.payments import router as payments_router
from .routers.promotions import router as promotions_router
from .routers.shipments import router as shipments_router
from .routers.shopping import router_cart, router_wishlist
from .routers.telemetry import router as telemetry_router

router = APIRouter()
router.include_router(authentication_router)
router.include_router(accounts_router)
router.include_router(router_categories)
router.include_router(router_products)
router.include_router(router_cart)
router.include_router(router_wishlist)
router.include_router(promotions_router)
router.include_router(orders_router)
router.include_router(payments_router)
router.include_router(shipments_router)
router.include_router(comments_router)
router.include_router(telemetry_router)
