"""Informational pages linked from mock payment and shipment responses."""

from html import escape
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import HTMLResponse

from ..payment_state import get_payment_state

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
    payment_state = get_payment_state(payment_id)
    if payment_state is None:
        return HTMLResponse(
            "<!doctype html><html><body>"
            "<h1>Mock payment</h1>"
            f"<p>Payment {payment_id} is being simulated.</p>"
            "<p>The final result is delivered asynchronously to the merchant.</p>"
            "</body></html>"
        )

    return_url = escape(payment_state.return_url, quote=True)
    return HTMLResponse(
        '<!doctype html><html lang="en"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Payment processing</title></head><body>"
        "<h1>Mock payment</h1>"
        f'<p id="payment-status">Payment {payment_id} is processing. '
        "You will be returned to your order when it finishes.</p>"
        f'<p><a href="{return_url}">Return to your order</a></p>'
        "<script>"
        f"const statusUrl = '/checkout-sim/{payment_id}/status';"
        "async function checkPayment() {"
        "  try {"
        "    const response = await fetch(statusUrl, { cache: 'no-store' });"
        "    if (response.ok) {"
        "      const payment = await response.json();"
        "      if (payment.completed) {"
        "        document.getElementById('payment-status').textContent = "
        "          'Payment ' + payment.status.toLowerCase() + '. Returning to your order…';"
        "        window.location.replace(payment.return_url);"
        "        return;"
        "      }"
        "    }"
        "  } catch (error) { /* Retry while the mock callback is processing. */ }"
        "  window.setTimeout(checkPayment, 750);"
        "}"
        "checkPayment();"
        "</script></body></html>"
    )


@router.get("/checkout-sim/{payment_id}/status")
async def checkout_simulation_status(
    payment_id: Annotated[int, Path(ge=1)],
) -> dict[str, int | bool | str]:
    """Expose the completion state needed by the mock payment return page."""
    payment_state = get_payment_state(payment_id)
    if payment_state is None:
        raise HTTPException(status_code=404, detail="Payment state not found")
    return {
        "payment_id": payment_id,
        "completed": payment_state.completed,
        "status": payment_state.status,
        "callback_delivered": payment_state.callback_delivered,
        "return_url": payment_state.return_url,
    }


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
