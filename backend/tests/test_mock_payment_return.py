from unittest.mock import AsyncMock

import pytest
from mock_server.jobs import payment as payment_job
from mock_server.payment_state import (
    forget_payment,
    start_payment,
)
from mock_server.routers.pages import (
    checkout_simulation,
    checkout_simulation_status,
)
from mock_server.schemas import MockPaymentRequest


@pytest.mark.asyncio
async def test_mock_checkout_redirects_after_payment_webhook(monkeypatch):
    payment_id = 98
    return_url = "http://localhost:8000/account/orders/42"
    request = MockPaymentRequest(
        payment_id=payment_id,
        amount="12.00",
        method="Credit Card",
        installment_count=1,
        callback_url="http://localhost:8000/api/v1/payments/webhook",
        return_url=return_url,
    )
    start_payment(payment_id, return_url)

    class AsyncClientContext:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(payment_job.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(payment_job.random, "random", lambda: 0.0)
    monkeypatch.setattr(payment_job, "sign_payload", lambda _payload: ("sig", b"{}"))
    webhook = AsyncMock()
    monkeypatch.setattr(payment_job, "post_signed_webhook", webhook)
    monkeypatch.setattr(payment_job.httpx, "AsyncClient", lambda: AsyncClientContext())

    try:
        page = await checkout_simulation(payment_id)
        assert "checkPayment" in page.body.decode()
        assert return_url in page.body.decode()
        assert (await checkout_simulation_status(payment_id))["completed"] is False

        await payment_job.process_payment(request)

        status = await checkout_simulation_status(payment_id)
        assert status == {
            "payment_id": payment_id,
            "completed": True,
            "status": "Succeeded",
            "callback_delivered": True,
            "return_url": return_url,
        }
        webhook.assert_awaited_once()
    finally:
        forget_payment(payment_id)
