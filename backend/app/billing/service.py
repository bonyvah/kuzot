"""Billing rules shared by every provider: checkout, webhooks, plan limits."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import PLANS, Plan, Resource
from app.billing.providers import get_provider
from app.billing.providers.base import BillingEvent, EventKind, ProviderError
from app.billing.providers.finik import PERIOD_DAYS
from app.models.billing import (
    BillingProvider,
    Payment,
    PaymentStatus,
    Subscription,
    SubscriptionStatus,
    WebhookEvent,
)
from app.models.competitor import Competitor
from app.models.org_member import OrgMember
from app.models.organization import Organization, OrgPlan
from app.models.user import User
from app.models.workspace import Workspace

log = structlog.get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


async def get_subscription(db: AsyncSession, org_id: UUID) -> Subscription | None:
    result = await db.execute(select(Subscription).where(Subscription.org_id == org_id))
    return result.scalar_one_or_none()


def _grants_plan(sub: Subscription | None) -> bool:
    return sub is not None and sub.status != SubscriptionStatus.CANCELED


async def expire_if_due(db: AsyncSession, org: Organization) -> Subscription | None:
    """End a subscription whose paid period is over and that won't renew.

    Stripe tells us when a subscription ends; Finik has no such event, so its
    periods lapse here, whenever the org's billing is read or its limits checked.
    """
    sub = await get_subscription(db, org.id)
    if (
        _grants_plan(sub)
        and sub.cancel_at_period_end  # type: ignore[union-attr]
        and sub.current_period_end is not None  # type: ignore[union-attr]
        and sub.current_period_end <= _now()  # type: ignore[union-attr]
    ):
        sub.status = SubscriptionStatus.CANCELED  # type: ignore[union-attr]
        org.plan = OrgPlan.FREE
        await db.commit()
    return sub


# ── Limits ───────────────────────────────────────────────────────────────────

async def usage(db: AsyncSession, org_id: UUID) -> dict[Resource, int]:
    workspaces = await db.scalar(
        select(func.count()).select_from(Workspace).where(Workspace.org_id == org_id)
    )
    competitors = await db.scalar(
        select(func.count())
        .select_from(Competitor)
        .join(Workspace, Workspace.id == Competitor.workspace_id)
        .where(Workspace.org_id == org_id)
    )
    members = await db.scalar(
        select(func.count()).select_from(OrgMember).where(OrgMember.org_id == org_id)
    )
    return {
        "workspaces": workspaces or 0,
        "competitors": competitors or 0,
        "members": members or 0,
    }


_NOUN: dict[Resource, str] = {
    "workspaces": "workspace",
    "competitors": "competitor",
    "members": "member",
}


async def ensure_within_limit(db: AsyncSession, org_id: UUID, resource: Resource) -> None:
    """Raise 402 when adding one more `resource` would exceed the org's plan."""
    org = await db.get(Organization, org_id)
    if org is None:
        return
    await expire_if_due(db, org)
    plan = PLANS[org.plan]
    limit = plan.limits[resource]
    if (await usage(db, org_id))[resource] < limit:
        return
    noun = _NOUN[resource] if limit == 1 else resource
    raise HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail=f"The {plan.name} plan allows {limit} {noun}. Upgrade to add more.",
    )


# ── Checkout ─────────────────────────────────────────────────────────────────

def _purchasable(org: Organization, plan_id: OrgPlan) -> Plan:
    plan = PLANS[plan_id]
    if plan.org_type is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The Free plan can't be bought")
    if plan.org_type != org.org_type:
        kind = "personal" if org.org_type == "personal" else "shared"
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"The {plan.name} plan isn't available for {kind} organizations",
        )
    return plan


async def start_checkout(
    db: AsyncSession, *, org: Organization, user: User,
    plan_id: OrgPlan, provider_name: BillingProvider,
) -> Payment:
    provider = get_provider(provider_name)
    if not provider.available():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"{provider_name.capitalize()} payments aren't set up",
        )
    plan = _purchasable(org, plan_id)

    sub = await expire_if_due(db, org)
    customer_id = None
    if _grants_plan(sub):
        assert sub is not None
        # A Finik period can be extended by paying again; a renewing Stripe
        # subscription can't be stacked with anything.
        renewing = sub.provider == BillingProvider.STRIPE and not sub.cancel_at_period_end
        if renewing or sub.provider != provider_name or sub.plan != plan.id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This organization already has an active subscription",
            )
    if sub is not None and sub.provider == provider_name:
        customer_id = sub.provider_customer_id

    payment = Payment(
        org_id=org.id,
        created_by_user_id=user.id,
        provider=provider_name,
        plan=plan.id,
        amount_minor=provider.price(plan),
        currency=provider.currency,
        status=PaymentStatus.PENDING,
    )
    db.add(payment)
    await db.flush()  # the provider needs payment.id
    try:
        checkout = await provider.create_checkout(
            payment=payment, plan=plan, customer_email=user.email, customer_id=customer_id,
        )
    except ProviderError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    payment.provider_ref = checkout.provider_ref
    payment.checkout_url = checkout.url
    await db.commit()
    return payment


async def cancel(db: AsyncSession, org: Organization) -> Subscription:
    sub = await expire_if_due(db, org)
    if not _grants_plan(sub):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active subscription")
    assert sub is not None
    try:
        await get_provider(sub.provider).cancel(sub)
    except ProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    sub.cancel_at_period_end = True
    await db.commit()
    return sub


# ── Webhooks ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class WebhookResult:
    duplicate: bool
    kind: EventKind


async def handle_webhook(
    db: AsyncSession, provider_name: BillingProvider,
    body: bytes, headers: Mapping[str, str],
) -> WebhookResult:
    """Verify, deduplicate and apply one provider event. Raises InvalidWebhook."""
    event = get_provider(provider_name).parse_webhook(body, headers)

    # The unique (provider, event_id) row commits with the event's effects, so
    # a redelivery, even a concurrent one, is applied once.
    db.add(WebhookEvent(provider=provider_name, event_id=event.event_id, event_type=event.event_type))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return WebhookResult(duplicate=True, kind=event.kind)

    await _apply(db, provider_name, event)
    await db.commit()
    log.info("billing.webhook", provider=provider_name, type=event.event_type, kind=event.kind)
    return WebhookResult(duplicate=False, kind=event.kind)


async def _apply(db: AsyncSession, provider_name: BillingProvider, event: BillingEvent) -> None:
    if event.kind == EventKind.CHECKOUT_PAID:
        await _checkout_paid(db, provider_name, event)
    elif event.kind in (EventKind.SUBSCRIPTION_UPDATED, EventKind.SUBSCRIPTION_ENDED):
        await _subscription_changed(db, provider_name, event)


async def _checkout_paid(db: AsyncSession, provider_name: BillingProvider, event: BillingEvent) -> None:
    payment = None
    if event.payment_ref:
        payment = await db.scalar(
            select(Payment).where(
                Payment.provider == provider_name, Payment.provider_ref == event.payment_ref
            )
        )
    if payment is None:
        log.warning("billing.unknown_payment", provider=provider_name, ref=event.payment_ref)
        return
    if payment.status != PaymentStatus.PAID:
        payment.status = PaymentStatus.PAID
        payment.paid_at = _now()

    org = await db.get(Organization, payment.org_id)
    if org is None:
        return
    sub = await get_subscription(db, org.id)
    if sub is None:
        sub = Subscription(org_id=org.id, provider=provider_name, plan=payment.plan,
                           status=SubscriptionStatus.ACTIVE, cancel_at_period_end=False)
        db.add(sub)
    same_provider = sub.provider == provider_name

    if provider_name == BillingProvider.FINIK:
        # pay again before the period ends and the new days are added on top
        start = _now()
        if (_grants_plan(sub) and same_provider
                and sub.current_period_end and sub.current_period_end > start):
            start = sub.current_period_end
        sub.current_period_end = start + timedelta(days=PERIOD_DAYS)
        sub.provider_subscription_id = None
        sub.cancel_at_period_end = True
    else:
        if not same_provider:
            sub.current_period_end = None  # the subscription event will fill it in
            sub.cancel_at_period_end = False
        sub.provider_subscription_id = event.subscription_id or (
            sub.provider_subscription_id if same_provider else None
        )

    sub.provider_customer_id = event.customer_id or (
        sub.provider_customer_id if same_provider else None
    )
    sub.provider = provider_name
    sub.plan = payment.plan
    sub.status = SubscriptionStatus.ACTIVE
    org.plan = payment.plan


async def _subscription_changed(
    db: AsyncSession, provider_name: BillingProvider, event: BillingEvent
) -> None:
    sub = None
    if event.subscription_id:
        sub = await db.scalar(
            select(Subscription).where(
                Subscription.provider == provider_name,
                Subscription.provider_subscription_id == event.subscription_id,
            )
        )
    if sub is None and event.org_id is not None:
        # Stripe may send subscription.created before checkout.session.completed
        sub = await get_subscription(db, event.org_id)
        if sub is not None and _grants_plan(sub) and (
            sub.provider != provider_name
            or (sub.provider_subscription_id not in (None, event.subscription_id))
        ):
            log.warning("billing.subscription_conflict", org_id=event.org_id,
                        subscription=event.subscription_id)
            return
    if sub is None:
        if event.kind == EventKind.SUBSCRIPTION_ENDED or event.org_id is None or event.plan is None:
            return
        sub = Subscription(org_id=event.org_id, provider=provider_name, plan=event.plan,
                           status=SubscriptionStatus.ACTIVE, cancel_at_period_end=False)
        db.add(sub)

    org = await db.get(Organization, sub.org_id)
    if org is None:
        return
    sub.provider = provider_name
    sub.provider_subscription_id = event.subscription_id or sub.provider_subscription_id
    sub.provider_customer_id = event.customer_id or sub.provider_customer_id
    if event.status is not None:
        sub.status = event.status
    if event.current_period_end is not None:
        sub.current_period_end = event.current_period_end
    if event.cancel_at_period_end is not None:
        sub.cancel_at_period_end = event.cancel_at_period_end
    if event.plan is not None:
        sub.plan = event.plan

    org.plan = sub.plan if _grants_plan(sub) else OrgPlan.FREE
