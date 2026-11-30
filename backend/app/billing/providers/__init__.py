from app.billing.providers.base import PaymentProvider
from app.billing.providers.finik import FinikMockProvider
from app.billing.providers.stripe import StripeProvider
from app.models.billing import BillingProvider

PROVIDERS: dict[BillingProvider, PaymentProvider] = {
    BillingProvider.STRIPE: StripeProvider(),
    BillingProvider.FINIK: FinikMockProvider(),
}


def get_provider(name: BillingProvider) -> PaymentProvider:
    return PROVIDERS[name]
