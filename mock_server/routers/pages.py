"""Informational pages linked from mock payment and shipment responses."""

from html import escape
from typing import Annotated

from fastapi import APIRouter, Path, Query
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["Mock Pages"])


@router.get("/checkout-sim/{payment_id}", response_class=HTMLResponse)
async def checkout_simulation(
    payment_id: Annotated[int, Path(ge=1)],
) -> HTMLResponse:
    """Display the status of the asynchronous mock payment simulation.

    Args:
        payment_id: Identifier of the payment being simulated.

    Returns:
        A simple informational page; the final result is delivered by webhook.
    """
    return HTMLResponse(
        "<!doctype html><html><body>"
        "<h1>Mock payment</h1>"
        f"<p>Payment {payment_id} is being simulated.</p>"
        "<p>The final result is delivered asynchronously to the merchant.</p>"
        "</body></html>"
    )


@router.get("/track", response_class=HTMLResponse)
async def shipment_tracking(
    tracking_number: Annotated[str, Query(min_length=1, max_length=100)],
) -> HTMLResponse:
    """Display a safe informational page for a mock tracking number.

    Args:
        tracking_number: Tracking identifier returned when the shipment was queued.

    Returns:
        A page explaining that updates are delivered asynchronously by webhook.
    """
    safe_tracking_number = escape(tracking_number)
    return HTMLResponse(
        "<!doctype html><html><body>"
        "<h1>Mock shipment tracking</h1>"
        f"<p>Tracking number: {safe_tracking_number}</p>"
        "<p>Shipment updates are delivered asynchronously to the merchant.</p>"
        "</body></html>"
    )
