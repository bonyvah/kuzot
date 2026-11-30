from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.billing import service
from app.billing.plans import PLANS
from app.billing.providers import PROVIDERS
from app.billing.providers.base import InvalidWebhook
from app.billing.providers.finik import PERIOD_DAYS, FinikMockProvider, mock_enabled
from app.core.auth_dependencies import CurrentUser, require_org_role
from app.db.dependencies import DBSession
from app.models.billing import BillingProvider, Payment, PaymentStatus
from app.models.org_member import MemberRole
from app.models.organization import Organization
from app.schemas.billing import (
    BillingOverview,
    CheckoutRequest,
    CheckoutResponse,
    FinikMockPayment,
    PaymentPublic,
    PlanPrice,
    PlanPublic,
    SubscriptionPublic,
)

router = APIRouter(tags=["Billing"])

_PERIOD = {BillingProvider.STRIPE: "month", BillingProvider.FINIK: f"{PERIOD_DAYS} days"}


@router.get("/billing/plans", response_model=list[PlanPublic])
async def list_plans():
    return [
        PlanPublic(
            id=plan.id,
            name=plan.name,
            org_type=plan.org_type,
            limits=plan.limits,
            prices=[
                PlanPrice(provider=p.name, currency=p.currency,
                          amount_minor=p.price(plan), period=_PERIOD[p.name])
                for p in PROVIDERS.values()
                if plan.org_type is not None
            ],
        )
        for plan in PLANS.values()
    ]


async def _org(db: DBSession, org_id: UUID) -> Organization:
    org = await db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return org


@router.get("/organizations/{org_id}/billing", response_model=BillingOverview)
async def get_billing(org_id: UUID, current_user: CurrentUser, db: DBSession):
    await require_org_role(current_user, org_id, MemberRole.MEMBER, db)
    org = await _org(db, org_id)
    sub = await service.expire_if_due(db, org)
    payments = await db.scalars(
        select(Payment)
        .where(Payment.org_id == org_id, Payment.status == PaymentStatus.PAID)
        .order_by(Payment.created_at.desc())
        .limit(20)
    )
    return BillingOverview(
        plan=org.plan,
        subscription=SubscriptionPublic.model_validate(sub) if sub else None,
        limits=PLANS[org.plan].limits,
        usage=await service.usage(db, org_id),
        providers=[name for name, p in PROVIDERS.items() if p.available()],
        payments=[PaymentPublic.model_validate(p) for p in payments],
    )


@router.post(
    "/organizations/{org_id}/billing/checkout",
    response_model=CheckoutResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_checkout(
    org_id: UUID, body: CheckoutRequest, current_user: CurrentUser, db: DBSession
):
    await require_org_role(current_user, org_id, MemberRole.ADMIN, db)
    org = await _org(db, org_id)
    payment = await service.start_checkout(
        db, org=org, user=current_user, plan_id=body.plan, provider_name=body.provider
    )
    return CheckoutResponse(payment_id=payment.id, checkout_url=payment.checkout_url or "")


@router.post("/organizations/{org_id}/billing/cancel", response_model=SubscriptionPublic)
async def cancel_subscription(org_id: UUID, current_user: CurrentUser, db: DBSession):
    await require_org_role(current_user, org_id, MemberRole.ADMIN, db)
    return await service.cancel(db, await _org(db, org_id))


@router.post("/billing/webhooks/{provider}", include_in_schema=False)
async def webhook(provider: BillingProvider, request: Request, db: DBSession):
    if not PROVIDERS[provider].available():
        raise HTTPException(status_code=404, detail="Not found")
    try:
        result = await service.handle_webhook(db, provider, await request.body(), request.headers)
    except InvalidWebhook:
        raise HTTPException(status_code=400, detail="Invalid webhook")
    return {"received": True, "duplicate": result.duplicate}


# ── Finik mock: stands in for Finik's hosted QR page ─────────────────────────

async def _mock_payment(payment_id: UUID, current_user: CurrentUser, db: DBSession) -> Payment:
    if not mock_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    payment = await db.get(Payment, payment_id)
    if payment is None or payment.provider != BillingProvider.FINIK:
        raise HTTPException(status_code=404, detail="Payment not found")
    await require_org_role(current_user, payment.org_id, MemberRole.MEMBER, db)
    return payment


@router.get("/billing/finik-mock/{payment_id}", response_model=FinikMockPayment)
async def get_mock_payment(payment_id: UUID, current_user: CurrentUser, db: DBSession):
    payment = await _mock_payment(payment_id, current_user, db)
    org = await _org(db, payment.org_id)
    plan = PLANS[payment.plan]
    finik = PROVIDERS[BillingProvider.FINIK]
    assert isinstance(finik, FinikMockProvider)
    return FinikMockPayment(
        **PaymentPublic.model_validate(payment).model_dump(),
        plan_name=plan.name,
        org_name=org.name,
        finik_request=finik.payment_request(payment, plan),
    )


@router.post("/billing/finik-mock/{payment_id}/pay", response_model=PaymentPublic)
async def pay_mock_payment(payment_id: UUID, current_user: CurrentUser, db: DBSession):
    """Play the customer scanning the QR code: Finik then sends its signed webhook."""
    payment = await _mock_payment(payment_id, current_user, db)
    if payment.status != PaymentStatus.PENDING:
        raise HTTPException(status_code=409, detail="This payment is already complete")
    finik = PROVIDERS[BillingProvider.FINIK]
    assert isinstance(finik, FinikMockProvider)
    body, headers = finik.mock_webhook(payment)
    # through the same verification and processing as a real delivery
    await service.handle_webhook(db, BillingProvider.FINIK, body, headers)
    await db.refresh(payment)
    return payment
