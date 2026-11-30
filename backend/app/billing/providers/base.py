"""What every payment provider implements, and what its webhooks turn into."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from app.billing.plans import Plan
from app.models.billing import (
    BillingProvider,
    Payment,
    Subscription,
    SubscriptionStatus,
)
from app.models.organization import OrgPlan


class InvalidWebhook(Exception):
    """Bad signature or malformed body. Answer 400 so nobody can forge events."""


class ProviderError(Exception):
    """The provider refused a request or could not be reached."""


@dataclass(frozen=True)
class Checkout:
    provider_ref: str
    url: str


class EventKind(StrEnum):
    CHECKOUT_PAID = "checkout_paid"
    SUBSCRIPTION_UPDATED = "subscription_updated"
    SUBSCRIPTION_ENDED = "subscription_ended"
    IGNORED = "ignored"


@dataclass(frozen=True)
class BillingEvent:
    """A verified provider event in provider-neutral terms."""

    event_id: str
    event_type: str
    kind: EventKind
    payment_ref: str | None = None  # Payment.provider_ref
    org_id: UUID | None = None
    plan: OrgPlan | None = None
    customer_id: str | None = None
    subscription_id: str | None = None
    status: SubscriptionStatus | None = None
    current_period_end: datetime | None = None
    cancel_at_period_end: bool | None = None


class PaymentProvider(Protocol):
    name: BillingProvider
    currency: str

    def available(self) -> bool: ...

    def price(self, plan: Plan) -> int:
        """Amount in minor units of `currency`."""
        ...

    async def create_checkout(
        self, *, payment: Payment, plan: Plan, customer_email: str,
        customer_id: str | None,
    ) -> Checkout: ...

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> BillingEvent:
        """Verify the signature and translate the event. Raises InvalidWebhook."""
        ...

    async def cancel(self, subscription: Subscription) -> None:
        """Stop renewal; the plan stays until the paid period ends."""
        ...
