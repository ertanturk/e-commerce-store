from ..config.settings import get_settings
from .notification.base import NotificationProvider
from .notification.http_email import HttpEmailNotification
from .notification.http_sms import HttpSmsNotification
from .payment.base import PaymentProvider
from .payment.http_payment import HttpPaymentProvider
from .shipping.base import ShippingProvider
from .shipping.http_shipping import HttpShippingProvider


def get_payment_provider() -> PaymentProvider:
    settings = get_settings()
    return HttpPaymentProvider(base_url=settings.MOCK_SERVER_URL)


def get_shipping_provider() -> ShippingProvider:
    settings = get_settings()
    return HttpShippingProvider(base_url=settings.MOCK_SERVER_URL)


def get_email_provider() -> NotificationProvider:
    settings = get_settings()
    return HttpEmailNotification(base_url=settings.MOCK_SERVER_URL)


def get_sms_provider() -> NotificationProvider:
    settings = get_settings()
    return HttpSmsNotification(base_url=settings.MOCK_SERVER_URL)
