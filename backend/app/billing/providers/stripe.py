"""Stripe: monthly USD subscriptions through hosted Checkout.

Card details never touch Kuzot: Checkout collects them on stripe.com and the
webhook tells us what happened. Use test-mode keys (sk_test_...) and card
4242 4242 4242 4242 to try it.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import cache
from typing import Any
from uuid import UUID

import stripe

from app.billing.plans import Plan
from app.billing.providers.base import (
    BillingEvent,
    Checkout,
    EventKind,
    InvalidWebhook,
    ProviderError,
)
from app.core.config import settings
from app.models.billing import (
    BillingProvider,
    Payment,
    Subscription,
    SubscriptionStatus,
)
from app.models.organization import OrgPlan

# Stripe statuses that still grant the plan. "incomplete" means the first
# payment hasn't gone through, so it grants nothing yet.
_STATUS = {
    "active": SubscriptionStatus.ACTIVE,
    "trialing": SubscriptionStatus.ACTIVE,
    "past_due": SubscriptionStatus.PAST_DUE,
    "unpaid": SubscriptionStatus.CANCELED,
    "canceled": SubscriptionStatus.CANCELED,
    "incomplete_expired": SubscriptionStatus.CANCELED,
}


@cache
def _client(api_key: str) -> stripe.StripeClient:
    return stripe.StripeClient(api_key, http_client=stripe.HTTPXClient())


def _ts(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None


def _period_end(sub: dict[str, Any]) -> datetime | None:
    # newer API versions moved the billing period onto subscription items
    if sub.get("current_period_end"):
        return _ts(sub["current_period_end"])
    items = (sub.get("items") or {}).get("data") or []
    return _ts(items[0].get("current_period_end")) if items else None


def _metadata(obj: dict[str, Any]) -> tuple[UUID | None, OrgPlan | None]:
    md = obj.get("metadata") or {}
    try:
        org_id = UUID(md["org_id"]) if md.get("org_id") else None
        plan = OrgPlan(md["plan"]) if md.get("plan") else None
    except ValueError:
        return None, None
    return org_id, plan


class StripeProvider:
    name = BillingProvider.STRIPE
    currency = "usd"

    def available(self) -> bool:
        return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET)

    def price(self, plan: Plan) -> int:
        return plan.usd_cents

    async def create_checkout(
        self, *, payment: Payment, plan: Plan, customer_email: str,
        customer_id: str | None,
    ) -> Checkout:
        metadata = {
            "org_id": str(payment.org_id),
            "plan": plan.id.value,
            "payment_id": str(payment.id),
        }
        params: dict[str, Any] = {
            "mode": "subscription",
            "line_items": [{
                "quantity": 1,
                "price_data": {
                    "currency": self.currency,
                    "unit_amount": self.price(plan),
                    "recurring": {"interval": "month"},
                    "product_data": {"name": f"Kuzot {plan.name}"},
                },
            }],
            "client_reference_id": str(payment.id),
            "metadata": metadata,
            # copied onto the subscription, so its own events carry the org too
            "subscription_data": {"metadata": metadata},
            "success_url": f"{settings.APP_URL}/billing?checkout=success",
            "cancel_url": f"{settings.APP_URL}/billing?checkout=canceled",
        }
        if customer_id:
            params["customer"] = customer_id
        else:
            params["customer_email"] = customer_email
        try:
            session = await _client(settings.STRIPE_SECRET_KEY or "").v1.checkout.sessions.create_async(
                params=params  # type: ignore[arg-type]
            )
        except stripe.StripeError as exc:
            raise ProviderError(exc.user_message or "Stripe refused the checkout") from exc
        if not session.url:
            raise ProviderError("Stripe returned no checkout URL")
        return Checkout(provider_ref=session.id, url=session.url)

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> BillingEvent:
        try:
            stripe.WebhookSignature.verify_header(
                body.decode(),
                headers.get("stripe-signature", ""),
                settings.STRIPE_WEBHOOK_SECRET or "",
            )
            event = json.loads(body)
            obj: dict[str, Any] = event["data"]["object"]
            event_id: str = event["id"]
            event_type: str = event["type"]
        except (stripe.SignatureVerificationError, ValueError, KeyError, TypeError) as exc:
            raise InvalidWebhook(str(exc)) from exc

        def ignored() -> BillingEvent:
            return BillingEvent(event_id, event_type, EventKind.IGNORED)

        org_id, plan = _metadata(obj)

        if event_type == "checkout.session.completed":
            if obj.get("mode") != "subscription" or obj.get("payment_status") != "paid":
                return ignored()
            return BillingEvent(
                event_id, event_type, EventKind.CHECKOUT_PAID,
                payment_ref=obj["id"], org_id=org_id, plan=plan,
                customer_id=obj.get("customer"),
                subscription_id=obj.get("subscription"),
                status=SubscriptionStatus.ACTIVE,
            )

        if event_type in ("customer.subscription.created", "customer.subscription.updated"):
            status = _STATUS.get(obj.get("status", ""))
            if status is None:
                return ignored()
            return BillingEvent(
                event_id, event_type,
                EventKind.SUBSCRIPTION_ENDED if status == SubscriptionStatus.CANCELED
                else EventKind.SUBSCRIPTION_UPDATED,
                org_id=org_id, plan=plan,
                customer_id=obj.get("customer"),
                subscription_id=obj["id"],
                status=status,
                current_period_end=_period_end(obj),
                cancel_at_period_end=bool(obj.get("cancel_at_period_end")),
            )

        if event_type == "customer.subscription.deleted":
            return BillingEvent(
                event_id, event_type, EventKind.SUBSCRIPTION_ENDED,
                org_id=org_id, subscription_id=obj["id"],
                status=SubscriptionStatus.CANCELED,
            )

        return ignored()

    async def cancel(self, subscription: Subscription) -> None:
        if not subscription.provider_subscription_id:
            return
        try:
            await _client(settings.STRIPE_SECRET_KEY or "").v1.subscriptions.update_async(
                subscription.provider_subscription_id,
                params={"cancel_at_period_end": True},
            )
        except stripe.StripeError as exc:
            raise ProviderError(exc.user_message or "Stripe refused the cancellation") from exc
