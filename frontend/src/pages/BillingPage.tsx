import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import {
  formatMoney,
  useBilling,
  useCancelSubscription,
  useCheckout,
  usePlans,
  type BillingOverview,
  type Plan,
  type PlanPrice,
  type Provider,
  type Resource,
} from "../api/billing";
import { errorText } from "../api/client";
import type { Organization } from "../api/monitoring";
import { useMembers } from "../api/queries";
import { useUser } from "../auth/AuthProvider";
import { Button } from "../components/Button";
import { Chip } from "../components/Chip";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { formatDate } from "../format";
import { useOrg } from "../org/OrgProvider";
import "./Billing.css";
import "./Page.css";

const RESOURCE_LABEL: Record<Resource, string> = {
  workspaces: "Workspaces",
  competitors: "Competitors",
  members: "Members",
};

const PROVIDER_LABEL: Record<Provider, string> = {
  stripe: "Card (Stripe)",
  finik: "Finik QR",
};

/** Personal orgs never have other members, so their member limit means nothing. */
function resourcesFor(org: Organization): Resource[] {
  const all = Object.keys(RESOURCE_LABEL) as Resource[];
  return org.org_type === "personal" ? all.filter((r) => r !== "members") : all;
}

// Polling for the webhook stops after this long; the page then says to refresh.
const AWAIT_MS = 30_000;

/** The current organization's plan, usage against its limits, and upgrades. */
export function BillingPage() {
  const { current, isLoading } = useOrg();
  if (isLoading) return <p className="page page__note">Loading…</p>;
  if (!current) return <p className="page page__note">You don't belong to any organization.</p>;
  return <Billing key={current.id} org={current} />;
}

function Billing({ org }: { org: Organization }) {
  const user = useUser();
  const [params, setParams] = useSearchParams();
  const returned = params.get("checkout");
  const [awaiting, setAwaiting] = useState(returned === "success");

  const billing = useBilling(org.id, awaiting);
  const plans = usePlans();
  const members = useMembers(org.id);
  const role = members.data?.find((m) => m.user_id === user.id)?.role;
  const canManage = role === "owner" || role === "admin";

  const paidPlan = billing.data?.plan !== "free";
  useEffect(() => {
    if (!awaiting) return;
    if (paidPlan) return setAwaiting(false);
    const timer = setTimeout(() => setAwaiting(false), AWAIT_MS);
    return () => clearTimeout(timer);
  }, [awaiting, paidPlan]);

  const dismiss = () => setParams({}, { replace: true });

  return (
    <div className="page">
      <div className="page__head">
        <div className="page__heading">
          <h1 className="page__title">Plan and billing</h1>
          <p className="page__subtitle">{org.name}</p>
        </div>
      </div>

      {returned === "success" && (
        <Notice onDismiss={dismiss}>
          {awaiting
            ? "Payment received. Waiting for the provider to confirm it…"
            : paidPlan
              ? "Payment confirmed. Your new plan is active."
              : "We haven't heard from the payment provider yet. Refresh in a minute."}
        </Notice>
      )}
      {returned === "canceled" && <Notice onDismiss={dismiss}>Checkout canceled. Nothing was charged.</Notice>}

      {billing.isLoading && <p className="page__note">Loading…</p>}
      {billing.error && <p className="page__error">{errorText(billing.error)}</p>}
      {billing.data && (
        <>
          <CurrentPlan org={org} billing={billing.data} plans={plans.data ?? []} canManage={canManage} />
          <Upgrade org={org} billing={billing.data} plans={plans.data ?? []} canManage={canManage} />
          <Payments billing={billing.data} plans={plans.data ?? []} />
        </>
      )}
    </div>
  );
}

function Notice({ children, onDismiss }: { children: React.ReactNode; onDismiss: () => void }) {
  return (
    <div className="billing-notice" role="status">
      <span>{children}</span>
      <Button variant="text" onClick={onDismiss}>
        Dismiss
      </Button>
    </div>
  );
}

function planName(plans: Plan[], id: string) {
  return plans.find((p) => p.id === id)?.name ?? id;
}

function CurrentPlan({
  org,
  billing,
  plans,
  canManage,
}: {
  org: Organization;
  billing: BillingOverview;
  plans: Plan[];
  canManage: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const cancel = useCancelSubscription(org.id);
  const sub = billing.subscription?.status === "canceled" ? null : billing.subscription;
  const renews = sub && !sub.cancel_at_period_end;

  return (
    <section className="page__section" aria-labelledby="current-title">
      <div className="page__section-head">
        <h2 id="current-title" className="page__section-title">
          Current plan
        </h2>
      </div>
      <div className="billing-current">
        <div className="billing-current__plan">
          <span className="billing-current__name">{planName(plans, billing.plan)}</span>
          {sub?.status === "past_due" && <Chip tone="warning">Payment failed, retrying</Chip>}
          {sub && (
            <span className="page__note">
              {renews ? "Renews" : "Ends"} {formatDate(sub.current_period_end)} · paid with {PROVIDER_LABEL[sub.provider]}
            </span>
          )}
          {!sub && <span className="page__note">No subscription</span>}
          {canManage && renews && (
            <Button variant="text" onClick={() => setConfirming(true)}>
              Cancel subscription
            </Button>
          )}
        </div>
        <ul className="billing-usage">
          {resourcesFor(org).map((r) => {
            const used = billing.usage[r];
            const limit = billing.limits[r];
            const full = used >= limit;
            return (
              <li key={r} className="billing-usage__row">
                <span>{RESOURCE_LABEL[r]}</span>
                <span className={full ? "billing-usage__count billing-usage__count--full" : "billing-usage__count"}>
                  {used} of {limit}
                </span>
                <meter className="billing-usage__meter" min={0} max={limit} value={Math.min(used, limit)} />
              </li>
            );
          })}
        </ul>
      </div>
      {confirming && (
        <ConfirmDialog
          title="Cancel subscription?"
          confirmLabel="Cancel subscription"
          onConfirm={async () => {
            await cancel.mutateAsync();
            setConfirming(false);
          }}
          onClose={() => setConfirming(false)}
        >
          {`You keep the ${planName(plans, billing.plan)} plan until ${formatDate(sub?.current_period_end ?? null)}, then move to Free. Nothing is refunded.`}
        </ConfirmDialog>
      )}
    </section>
  );
}

function Upgrade({
  org,
  billing,
  plans,
  canManage,
}: {
  org: Organization;
  billing: BillingOverview;
  plans: Plan[];
  canManage: boolean;
}) {
  const checkout = useCheckout(org.id);
  const offer = plans.find((p) => p.org_type === org.org_type);
  if (!offer) return null;

  const sub = billing.subscription?.status === "canceled" ? null : billing.subscription;
  // A renewing Stripe subscription is already all there is to buy.
  if (sub && !sub.cancel_at_period_end) return null;
  const prices = offer.prices.filter(
    (p) => billing.providers.includes(p.provider) && (!sub || sub.provider === p.provider),
  );
  const free = plans.find((p) => p.id === "free");

  return (
    <section className="page__section" aria-labelledby="upgrade-title">
      <div className="page__section-head">
        <h2 id="upgrade-title" className="page__section-title">
          {sub ? `Extend ${offer.name}` : `Upgrade to ${offer.name}`}
        </h2>
      </div>
      <div className="billing-offer">
        <ul className="billing-offer__limits">
          {resourcesFor(org).map((r) => (
            <li key={r}>
              <strong>{offer.limits[r]}</strong> {RESOURCE_LABEL[r].toLowerCase()}
              {free && <span className="page__note"> (Free: {free.limits[r]})</span>}
            </li>
          ))}
        </ul>
        {prices.length === 0 && <p className="page__note">Payments aren't set up on this server.</p>}
        {!canManage && prices.length > 0 && (
          <p className="page__note">Only owners and admins can change the plan.</p>
        )}
        <div className="billing-offer__prices">
          {prices.map((price) => (
            <PriceOption
              key={price.provider}
              price={price}
              disabled={!canManage || checkout.isPending}
              pending={checkout.isPending && checkout.variables?.provider === price.provider}
              onBuy={() => checkout.mutate({ plan: offer.id, provider: price.provider })}
            />
          ))}
        </div>
        {checkout.error && <p className="page__error">{errorText(checkout.error)}</p>}
      </div>
    </section>
  );
}

function PriceOption({
  price,
  disabled,
  pending,
  onBuy,
}: {
  price: PlanPrice;
  disabled: boolean;
  pending: boolean;
  onBuy: () => void;
}) {
  return (
    <div className="billing-price">
      <div>
        <span className="billing-price__amount">{formatMoney(price.amount_minor, price.currency)}</span>
        <span className="page__note"> / {price.period}</span>
      </div>
      <p className="page__note billing-price__how">
        {price.provider === "stripe" ? "Card, renews monthly. Test mode." : "QR payment in KGS, no auto-renewal. Mock."}
      </p>
      <Button onClick={onBuy} disabled={disabled}>
        {pending ? "Opening checkout…" : `Pay with ${PROVIDER_LABEL[price.provider]}`}
      </Button>
    </div>
  );
}

function Payments({ billing, plans }: { billing: BillingOverview; plans: Plan[] }) {
  if (billing.payments.length === 0) return null;
  return (
    <section className="page__section" aria-labelledby="payments-title">
      <div className="page__section-head">
        <h2 id="payments-title" className="page__section-title">
          Payments
        </h2>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Plan</th>
              <th scope="col">Method</th>
              <th scope="col">Amount</th>
            </tr>
          </thead>
          <tbody>
            {billing.payments.map((p) => (
              <tr key={p.id}>
                <td>{formatDate(p.paid_at ?? p.created_at)}</td>
                <td>{planName(plans, p.plan)}</td>
                <td>{PROVIDER_LABEL[p.provider]}</td>
                <td>{formatMoney(p.amount_minor, p.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
