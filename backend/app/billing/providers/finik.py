"""Finik (Kyrgyzstan): one-off KGS payments by QR code, mocked.

The real API needs a merchant contract, so this adapter speaks Finik's shapes
without the network (https://finik.kg/documentation/web-sdk/):

- create payment: POST /v1/payment with Amount, CardType "FINIK_QR",
  PaymentId, RedirectUrl and Data {accountId, name_en, webhookUrl}; Finik
  answers 302 to its QR page. Here the "QR page" is our own /billing/finik page.
- webhook: sent only after a successful payment, with id, transactionId,
  status, amount and fields.paymentId; deduplicated by transactionId.

Swapping in the real client means: send `payment_request()` signed with our RSA
key (headers signature, x-api-key, x-api-timestamp), read the Location header,
and verify webhooks against Finik's RSA public key instead of the HMAC below.
"""

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Mapping
from typing import Any

from app.billing.plans import Plan
from app.billing.providers.base import (
    BillingEvent,
    Checkout,
    EventKind,
    InvalidWebhook,
)
from app.core.config import settings
from app.models.billing import (
    BillingProvider,
    Payment,
    Subscription,
    SubscriptionStatus,
)

# Finik payments buy this many days; they never renew by themselves
PERIOD_DAYS = 30
_TIMESTAMP_TOLERANCE_MS = 5 * 60 * 1000


def mock_enabled() -> bool:
    if settings.FINIK_MOCK is not None:
        return settings.FINIK_MOCK
    return settings.APP_ENV != "prod"


def _sign(timestamp: str, body: bytes) -> str:
    message = timestamp.encode() + b"." + body
    return hmac.new(settings.FINIK_WEBHOOK_SECRET.encode(), message, hashlib.sha256).hexdigest()


class FinikMockProvider:
    name = BillingProvider.FINIK
    currency = "kgs"

    def available(self) -> bool:
        return mock_enabled()

    def price(self, plan: Plan) -> int:
        return plan.kgs_tyiyn

    def payment_request(self, payment: Payment, plan: Plan) -> dict[str, Any]:
        """The body the real adapter would POST to /v1/payment."""
        return {
            "Amount": payment.amount_minor / 100,  # whole soms
            "CardType": "FINIK_QR",
            "PaymentId": str(payment.id),
            "RedirectUrl": f"{settings.APP_URL}/billing?checkout=success",
            "Lang": "en",
            "Data": {
                "accountId": settings.FINIK_ACCOUNT_ID,
                "name_en": f"Kuzot {plan.name}",
                "description": f"Kuzot {plan.name}, {PERIOD_DAYS} days",
                "webhookUrl": f"{settings.APP_URL}/api/v1/billing/webhooks/finik",
            },
        }

    async def create_checkout(
        self, *, payment: Payment, plan: Plan, customer_email: str,
        customer_id: str | None,
    ) -> Checkout:
        request = self.payment_request(payment, plan)
        return Checkout(
            provider_ref=request["PaymentId"],
            url=f"{settings.APP_URL}/billing/finik/{payment.id}",
        )

    def mock_webhook(self, payment: Payment) -> tuple[bytes, dict[str, str]]:
        """The signed webhook Finik sends once the customer pays."""
        now_ms = int(time.time() * 1000)
        transaction_id = str(uuid.uuid4())
        body = json.dumps({
            "id": f"{transaction_id}_DEBIT",
            "transactionId": transaction_id,
            "status": "SUCCEEDED",
            "amount": payment.amount_minor / 100,
            "fields": {
                "amount": payment.amount_minor / 100,
                "paymentId": payment.provider_ref,
            },
            "requestDate": now_ms,
            "transactionDate": now_ms,
        }).encode()
        timestamp = str(now_ms)
        return body, {"x-api-timestamp": timestamp, "signature": _sign(timestamp, body)}

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> BillingEvent:
        timestamp = headers.get("x-api-timestamp", "")
        signature = headers.get("signature", "")
        if not hmac.compare_digest(_sign(timestamp, body), signature):
            raise InvalidWebhook("bad signature")
        try:
            if abs(time.time() * 1000 - int(timestamp)) > _TIMESTAMP_TOLERANCE_MS:
                raise InvalidWebhook("stale timestamp")
            event = json.loads(body)
            transaction_id = str(event["transactionId"])
            status = str(event["status"]).lower()  # Finik's casing varies
            payment_ref = str(event["fields"]["paymentId"])
        except (ValueError, KeyError, TypeError) as exc:
            raise InvalidWebhook(str(exc)) from exc

        if status not in ("success", "succeeded"):
            return BillingEvent(transaction_id, status, EventKind.IGNORED)
        return BillingEvent(
            transaction_id, "payment.succeeded", EventKind.CHECKOUT_PAID,
            payment_ref=payment_ref,
            status=SubscriptionStatus.ACTIVE,
            cancel_at_period_end=True,
        )

    async def cancel(self, subscription: Subscription) -> None:
        # nothing renews, so there is nothing to stop at Finik
        return None
