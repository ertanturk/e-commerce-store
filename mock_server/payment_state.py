"""In-memory state used by the mock checkout return page."""

from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

MAX_PAYMENT_STATES = 1_000


@dataclass(slots=True)
class PaymentState:
    return_url: str
    status: Literal["Pending", "Succeeded", "Failed"] = "Pending"
    completed: bool = False
    callback_delivered: bool = False


_payment_states: OrderedDict[int, PaymentState] = OrderedDict()


def start_payment(payment_id: int, return_url: str) -> None:
    """Remember the validated order URL while this mock payment is processed."""
    _payment_states[payment_id] = PaymentState(return_url=return_url)
    _payment_states.move_to_end(payment_id)
    while len(_payment_states) > MAX_PAYMENT_STATES:
        _payment_states.popitem(last=False)


def complete_payment(
    payment_id: int, status: Literal["Succeeded", "Failed"], callback_delivered: bool
) -> None:
    """Mark payment processing complete after webhook delivery or final failure."""
    payment_state = _payment_states.get(payment_id)
    if payment_state is None:
        return
    payment_state.status = status
    payment_state.completed = True
    payment_state.callback_delivered = callback_delivered
    _payment_states.move_to_end(payment_id)


def get_payment_state(payment_id: int) -> PaymentState | None:
    """Return the current state for a mock checkout page, if it is tracked."""
    return _payment_states.get(payment_id)


def forget_payment(payment_id: int) -> None:
    """Remove state when a queued payment could not be accepted."""
    _payment_states.pop(payment_id, None)
