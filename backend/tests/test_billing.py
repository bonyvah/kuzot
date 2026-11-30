import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.billing.providers import stripe as stripe_provider
from app.core.config import settings
from app.models.billing import Subscription

STRIPE_SECRET = "whsec_test_secret"


async def _signup(client: AsyncClient) -> tuple[dict, str]:
    """Register a user; return their auth headers and personal org id."""
    email = f"billing-{uuid.uuid4().hex[:8]}@example.com"
    creds = {"email": email, "password": "Password123!"}
    assert (await client.post("/api/v1/auth/register", json=creds)).status_code == 201
    token = (await client.post("/api/v1/auth/login", json=creds)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    orgs = (await client.get("/api/v1/organizations/", headers=headers)).json()
    return headers, orgs[0]["id"]


async def _team_org(client: AsyncClient, headers: dict) -> str:
    res = await client.post(
        "/api/v1/organizations/", json={"name": "Billing Team", "org_type": "team"},
        headers=headers,
    )
    return res.json()["id"]


async def _pay_with_finik(client: AsyncClient, headers: dict, org_id: str) -> dict:
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "individual", "provider": "finik"}, headers=headers,
    )
    assert res.status_code == 201, res.text
    payment_id = res.json()["payment_id"]
    assert res.json()["checkout_url"].endswith(f"/billing/finik/{payment_id}")
    paid = await client.post(f"/api/v1/billing/finik-mock/{payment_id}/pay", headers=headers)
    assert paid.status_code == 200, paid.text
    return paid.json()


async def test_plans_list_prices_for_paid_plans(client: AsyncClient):
    plans = {p["id"]: p for p in (await client.get("/api/v1/billing/plans")).json()}
    assert set(plans) == {"free", "individual", "team"}
    assert plans["free"]["prices"] == []
    prices = {p["provider"]: p for p in plans["team"]["prices"]}
    assert prices["stripe"]["currency"] == "usd" and prices["stripe"]["amount_minor"] == 4900
    assert prices["finik"]["currency"] == "kgs" and prices["finik"]["period"] == "30 days"


async def test_overview_of_a_new_org(client: AsyncClient):
    headers, org_id = await _signup(client)
    res = await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["plan"] == "free"
    assert body["subscription"] is None
    assert body["usage"] == {"workspaces": 1, "competitors": 0, "members": 1}
    assert "finik" in body["providers"]


async def test_finik_mock_payment_upgrades_and_extends(client: AsyncClient):
    headers, org_id = await _signup(client)

    payment = await _pay_with_finik(client, headers, org_id)
    assert payment["status"] == "paid" and payment["currency"] == "kgs"

    body = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()
    assert body["plan"] == "individual"
    sub = body["subscription"]
    assert sub["provider"] == "finik" and sub["status"] == "active"
    assert sub["cancel_at_period_end"] is True
    first_end = datetime.fromisoformat(sub["current_period_end"])
    assert timedelta(days=29) < first_end - datetime.now(UTC) <= timedelta(days=30)
    assert len(body["payments"]) == 1

    # paying again adds 30 days on top of the current period
    await _pay_with_finik(client, headers, org_id)
    sub = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()["subscription"]
    assert datetime.fromisoformat(sub["current_period_end"]) - first_end == timedelta(days=30)


async def test_finik_mock_page_and_double_pay(client: AsyncClient):
    headers, org_id = await _signup(client)
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "individual", "provider": "finik"}, headers=headers,
    )
    payment_id = res.json()["payment_id"]

    page = (await client.get(f"/api/v1/billing/finik-mock/{payment_id}", headers=headers)).json()
    assert page["finik_request"]["CardType"] == "FINIK_QR"
    assert page["finik_request"]["PaymentId"] == payment_id
    assert page["finik_request"]["Amount"] == 1690

    assert (await client.post(f"/api/v1/billing/finik-mock/{payment_id}/pay", headers=headers)).status_code == 200
    again = await client.post(f"/api/v1/billing/finik-mock/{payment_id}/pay", headers=headers)
    assert again.status_code == 409

    # someone else's payment is not theirs to see
    other_headers, _ = await _signup(client)
    res = await client.get(f"/api/v1/billing/finik-mock/{payment_id}", headers=other_headers)
    assert res.status_code == 403


async def test_finik_webhook_signature_and_replay(client: AsyncClient, db):
    from app.billing.providers.finik import _sign

    headers, org_id = await _signup(client)
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "individual", "provider": "finik"}, headers=headers,
    )
    payment_id = res.json()["payment_id"]
    body = json.dumps({
        "id": "tx-1_DEBIT", "transactionId": f"tx-{payment_id}", "status": "success",
        "amount": 1690, "fields": {"amount": 1690, "paymentId": payment_id},
    }).encode()
    ts = str(int(time.time() * 1000))
    url = "/api/v1/billing/webhooks/finik"

    forged = await client.post(url, content=body, headers={"x-api-timestamp": ts, "signature": "0" * 64})
    assert forged.status_code == 400

    signed = {"x-api-timestamp": ts, "signature": _sign(ts, body)}
    first = await client.post(url, content=body, headers=signed)
    assert first.json() == {"received": True, "duplicate": False}
    replay = await client.post(url, content=body, headers=signed)
    assert replay.json() == {"received": True, "duplicate": True}

    sub = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()["subscription"]
    end = datetime.fromisoformat(sub["current_period_end"])
    assert end - datetime.now(UTC) <= timedelta(days=30)  # the replay added nothing

    stale_ts = str(int(time.time() * 1000) - 10 * 60 * 1000)
    stale = await client.post(url, content=body, headers={"x-api-timestamp": stale_ts, "signature": _sign(stale_ts, body)})
    assert stale.status_code == 400


async def test_finik_period_lapses_to_free(client: AsyncClient, db):
    headers, org_id = await _signup(client)
    await _pay_with_finik(client, headers, org_id)

    sub = await db.scalar(select(Subscription).where(Subscription.org_id == uuid.UUID(org_id)))
    sub.current_period_end = datetime.now(UTC) - timedelta(minutes=1)
    await db.commit()

    body = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()
    assert body["plan"] == "free"
    assert body["subscription"]["status"] == "canceled"


async def test_plan_must_match_org_type(client: AsyncClient):
    headers, org_id = await _signup(client)
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "team", "provider": "finik"}, headers=headers,
    )
    assert res.status_code == 400
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "free", "provider": "finik"}, headers=headers,
    )
    assert res.status_code == 400


async def test_stripe_unavailable_without_keys(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", None)
    headers, org_id = await _signup(client)
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "individual", "provider": "stripe"}, headers=headers,
    )
    assert res.status_code == 503
    assert (await client.post("/api/v1/billing/webhooks/stripe", content=b"{}")).status_code == 404


async def test_free_plan_limits_workspaces_until_upgrade(client: AsyncClient):
    headers, org_id = await _signup(client)
    url = f"/api/v1/organizations/{org_id}/workspaces"
    assert (await client.post(url, json={"name": "Second"}, headers=headers)).status_code == 201
    blocked = await client.post(url, json={"name": "Third"}, headers=headers)
    assert blocked.status_code == 402
    assert "Free plan allows 2 workspaces" in blocked.json()["detail"]

    await _pay_with_finik(client, headers, org_id)
    assert (await client.post(url, json={"name": "Third"}, headers=headers)).status_code == 201


# ── Stripe, with the API faked and webhooks signed like Stripe signs them ─────

@pytest.fixture
def fake_stripe(monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", STRIPE_SECRET)
    calls: dict[str, list] = {"checkout": [], "update": []}

    async def create_checkout(params):
        calls["checkout"].append(params)
        return SimpleNamespace(id=f"cs_test_{uuid.uuid4().hex}", url="https://checkout.stripe.com/c/pay/x")

    async def update_subscription(sub_id, params):
        calls["update"].append((sub_id, params))

    client = SimpleNamespace(v1=SimpleNamespace(
        checkout=SimpleNamespace(sessions=SimpleNamespace(create_async=create_checkout)),
        subscriptions=SimpleNamespace(update_async=update_subscription),
    ))
    monkeypatch.setattr(stripe_provider, "_client", lambda key: client)
    return calls


async def _stripe_event(client: AsyncClient, event_type: str, obj: dict, secret: str = STRIPE_SECRET):
    payload = json.dumps({"id": f"evt_{uuid.uuid4().hex}", "type": event_type, "data": {"object": obj}})
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.{payload}".encode(), hashlib.sha256).hexdigest()
    return await client.post(
        "/api/v1/billing/webhooks/stripe", content=payload,
        headers={"stripe-signature": f"t={ts},v1={sig}", "content-type": "application/json"},
    )


async def test_stripe_subscription_lifecycle(client: AsyncClient, fake_stripe):
    headers, _ = await _signup(client)
    org_id = await _team_org(client, headers)

    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "team", "provider": "stripe"}, headers=headers,
    )
    assert res.status_code == 201, res.text
    assert res.json()["checkout_url"].startswith("https://checkout.stripe.com/")
    params = fake_stripe["checkout"][0]
    assert params["mode"] == "subscription"
    assert params["line_items"][0]["price_data"]["unit_amount"] == 4900
    metadata = params["subscription_data"]["metadata"]
    assert metadata["org_id"] == org_id and metadata["plan"] == "team"
    before = await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)
    assert before.json()["plan"] == "free"  # nothing until Stripe confirms

    period_end = int(time.time()) + 30 * 86400
    sub_obj = {
        "id": "sub_test_1", "customer": "cus_test_1", "status": "active",
        "cancel_at_period_end": False, "metadata": metadata,
        "items": {"data": [{"current_period_end": period_end}]},
    }
    # Stripe may deliver the subscription before the checkout session
    assert (await _stripe_event(client, "customer.subscription.created", sub_obj)).status_code == 200
    payment_ref = await _latest_payment_ref(org_id)
    res = await _stripe_event(client, "checkout.session.completed", {
        "id": payment_ref, "mode": "subscription", "payment_status": "paid",
        "customer": "cus_test_1", "subscription": "sub_test_1", "metadata": metadata,
    })
    assert res.status_code == 200

    body = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()
    assert body["plan"] == "team"
    assert body["subscription"]["provider"] == "stripe"
    assert int(datetime.fromisoformat(body["subscription"]["current_period_end"]).timestamp()) == period_end
    assert body["payments"][0]["currency"] == "usd"

    # a renewing subscription can't be bought twice
    again = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "team", "provider": "stripe"}, headers=headers,
    )
    assert again.status_code == 409

    cancel = await client.post(f"/api/v1/organizations/{org_id}/billing/cancel", headers=headers)
    assert cancel.status_code == 200 and cancel.json()["cancel_at_period_end"] is True
    assert fake_stripe["update"] == [("sub_test_1", {"cancel_at_period_end": True})]

    await _stripe_event(client, "customer.subscription.deleted", {**sub_obj, "status": "canceled"})
    body = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()
    assert body["plan"] == "free"
    assert body["subscription"]["status"] == "canceled"


async def _latest_payment_ref(org_id: str) -> str:
    from app.models.billing import Payment
    from tests.conftest import TestingSessionLocal

    async with TestingSessionLocal() as session:
        return await session.scalar(
            select(Payment.provider_ref)
            .where(Payment.org_id == uuid.UUID(org_id))
            .order_by(Payment.created_at.desc())
        )


async def test_stripe_past_due_keeps_plan(client: AsyncClient, fake_stripe):
    headers, _ = await _signup(client)
    org_id = await _team_org(client, headers)
    metadata = {"org_id": org_id, "plan": "team"}
    sub_obj = {"id": "sub_test_2", "customer": "cus_2", "status": "active", "metadata": metadata}
    await _stripe_event(client, "customer.subscription.created", sub_obj)
    await _stripe_event(client, "customer.subscription.updated", {**sub_obj, "status": "past_due"})
    body = (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()
    assert body["plan"] == "team" and body["subscription"]["status"] == "past_due"

    # "incomplete" never granted anything, so it changes nothing either
    await _stripe_event(client, "customer.subscription.updated", {**sub_obj, "status": "incomplete"})
    assert (await client.get(f"/api/v1/organizations/{org_id}/billing", headers=headers)).json()["plan"] == "team"


async def test_stripe_rejects_bad_signature(client: AsyncClient, fake_stripe):
    res = await _stripe_event(client, "customer.subscription.created", {"id": "sub_x"}, secret="whsec_wrong")
    assert res.status_code == 400


async def test_members_cannot_buy(client: AsyncClient):
    owner_headers, _ = await _signup(client)
    org_id = await _team_org(client, owner_headers)
    member_headers, _ = await _signup(client)
    me = (await client.get("/api/v1/auth/me", headers=member_headers)).json()
    await client.post(
        f"/api/v1/organizations/{org_id}/members",
        json={"user_id": me["id"], "role": "member"}, headers=owner_headers,
    )
    res = await client.post(
        f"/api/v1/organizations/{org_id}/billing/checkout",
        json={"plan": "team", "provider": "finik"}, headers=member_headers,
    )
    assert res.status_code == 403
