import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgres import Base
from app.models.organization import OrgPlan


class BillingProvider(enum.StrEnum):
    STRIPE = "stripe"
    FINIK = "finik"


class SubscriptionStatus(enum.StrEnum):
    ACTIVE = "active"
    PAST_DUE = "past_due"  # a renewal failed; the plan stays while the provider retries
    CANCELED = "canceled"


class PaymentStatus(enum.StrEnum):
    PENDING = "pending"
    PAID = "paid"


class Subscription(Base):
    """The paid plan an organization is on. At most one per organization."""

    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), unique=True
    )
    provider: Mapped[BillingProvider] = mapped_column(
        SAEnum(BillingProvider, native_enum=False)
    )
    plan: Mapped[OrgPlan] = mapped_column(SAEnum(OrgPlan, native_enum=False))
    status: Mapped[SubscriptionStatus] = mapped_column(
        SAEnum(SubscriptionStatus, native_enum=False)
    )
    provider_customer_id: Mapped[str | None] = mapped_column(String(255))
    provider_subscription_id: Mapped[str | None] = mapped_column(
        String(255), index=True
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # Finik payments never renew, so their subscriptions always end at period end
    cancel_at_period_end: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class Payment(Base):
    """One checkout attempt: a Stripe Checkout Session or a Finik QR payment."""

    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    provider: Mapped[BillingProvider] = mapped_column(
        SAEnum(BillingProvider, native_enum=False)
    )
    plan: Mapped[OrgPlan] = mapped_column(SAEnum(OrgPlan, native_enum=False))
    # minor units: US cents, or tyiyn for KGS
    amount_minor: Mapped[int]
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[PaymentStatus] = mapped_column(
        SAEnum(PaymentStatus, native_enum=False), default=PaymentStatus.PENDING
    )
    # Stripe Checkout Session id, or the PaymentId we gave Finik
    provider_ref: Mapped[str | None] = mapped_column(String(255), unique=True)
    checkout_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookEvent(Base):
    """Provider events already handled. Webhooks arrive at least once."""

    __tablename__ = "webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    provider: Mapped[BillingProvider] = mapped_column(
        SAEnum(BillingProvider, native_enum=False)
    )
    event_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
