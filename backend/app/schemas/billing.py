from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.billing.plans import Resource
from app.models.billing import (
    BillingProvider,
    PaymentStatus,
    SubscriptionStatus,
)
from app.models.organization import OrgPlan, OrgType


class PlanPrice(BaseModel):
    provider: BillingProvider
    currency: str
    amount_minor: int
    period: str  # "month" for Stripe, "30 days" for Finik


class PlanPublic(BaseModel):
    id: OrgPlan
    name: str
    org_type: OrgType | None
    limits: dict[Resource, int]
    prices: list[PlanPrice]


class SubscriptionPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: BillingProvider
    plan: OrgPlan
    status: SubscriptionStatus
    current_period_end: datetime | None
    cancel_at_period_end: bool


class PaymentPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    provider: BillingProvider
    plan: OrgPlan
    amount_minor: int
    currency: str
    status: PaymentStatus
    created_at: datetime
    paid_at: datetime | None


class BillingOverview(BaseModel):
    plan: OrgPlan
    subscription: SubscriptionPublic | None
    limits: dict[Resource, int]
    usage: dict[Resource, int]
    providers: list[BillingProvider]  # the ones set up on this server
    payments: list[PaymentPublic]


class CheckoutRequest(BaseModel):
    plan: OrgPlan
    provider: BillingProvider


class CheckoutResponse(BaseModel):
    payment_id: UUID
    checkout_url: str


class FinikMockPayment(PaymentPublic):
    """What the mock QR page shows, including the request a real Finik call would send."""

    plan_name: str
    org_name: str
    finik_request: dict
