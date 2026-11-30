import { useState } from "react";
import { Link } from "react-router";

import { formatMoney, usePlans, type Plan, type Provider } from "../../api/billing";
import { useAuth } from "../../auth/AuthProvider";
import "./Pricing.css";

type Currency = "usd" | "kgs";

const CURRENCIES: { id: Currency; label: string; provider: Provider }[] = [
  { id: "usd", label: "USD", provider: "stripe" },
  { id: "kgs", label: "KGS", provider: "finik" },
];

const PITCH: Record<string, string> = {
  free: "Try Kuzot on a couple of competitors.",
  individual: "For founders and analysts working on their own.",
  team: "For product and marketing teams sharing research.",
};

// What every plan gets; the limits come from the API.
const INCLUDED = ["Scheduled scraping and change history", "Semantic search", "AI reports with citations"];

function membersLine(plan: Plan): string {
  if (plan.org_type === "personal") return "Just you";
  if (plan.org_type === "team") return `Up to ${plan.limits.members} members`;
  return `Up to ${plan.limits.members} members in a shared organization`;
}

/** The plans side by side, priced in USD (card) or KGS (Finik QR). */
export function PricingSection({ headingLevel = 2 }: { headingLevel?: 1 | 2 }) {
  const plans = usePlans();
  const { state } = useAuth();
  const signedIn = state.status === "authenticated";
  const [currency, setCurrency] = useState<Currency>("usd");
  const provider = CURRENCIES.find((c) => c.id === currency)!.provider;
  const Heading = headingLevel === 1 ? "h1" : "h2";

  return (
    <div className="pricing">
      <div className="pricing__intro">
        <Heading id="pricing-title" className="landing__h2">
          Simple plans that grow with you
        </Heading>
        <p className="landing__lead">Start free. Upgrade when you track more competitors or bring your team.</p>
        <div className="pricing__toggle" role="group" aria-label="Currency">
          {CURRENCIES.map((c) => (
            <button
              key={c.id}
              type="button"
              className="pricing__toggle-btn"
              aria-pressed={currency === c.id}
              onClick={() => setCurrency(c.id)}
            >
              {c.label}
            </button>
          ))}
        </div>
      </div>

      {plans.isLoading && <p className="pricing__note">Loading plans…</p>}
      {plans.error && <p className="pricing__note">Plans couldn't be loaded. Refresh to try again.</p>}
      {plans.data && (
        <div className="pricing__grid">
          {plans.data.map((plan) => {
            const price = plan.prices.find((p) => p.provider === provider);
            const featured = plan.id === "team";
            return (
              <article
                key={plan.id}
                className={`pricing__card${featured ? " pricing__card--featured" : ""}`}
                aria-labelledby={`plan-${plan.id}`}
              >
                {featured && <span className="badge pricing__badge">For teams</span>}
                <h3 id={`plan-${plan.id}`} className="pricing__name">
                  {plan.name}
                </h3>
                <p className="pricing__pitch">{PITCH[plan.id]}</p>
                <p className="pricing__price">
                  <span className="pricing__amount">
                    {price ? formatMoney(price.amount_minor, price.currency) : formatMoney(0, currency)}
                  </span>
                  <span className="pricing__period">{price ? ` / ${price.period}` : " forever"}</span>
                </p>
                <Link
                  to={signedIn ? "/billing" : "/signup"}
                  className={`landing__btn pricing__cta${featured ? "" : " landing__btn--tonal"}`}
                >
                  {signedIn ? (price ? `Get ${plan.name}` : "Open Kuzot") : price ? `Start with ${plan.name}` : "Start for free"}
                </Link>
                <ul className="pricing__features">
                  <li>
                    <span>
                      <strong>{plan.limits.competitors}</strong> competitors
                    </span>
                  </li>
                  <li>
                    <span>
                      <strong>{plan.limits.workspaces}</strong> workspaces
                    </span>
                  </li>
                  <li>
                    <span>{membersLine(plan)}</span>
                  </li>
                  {INCLUDED.map((f) => (
                    <li key={f}>
                      <span>{f}</span>
                    </li>
                  ))}
                </ul>
              </article>
            );
          })}
        </div>
      )}

      <p className="pricing__note">
        {currency === "usd"
          ? "Paid by card, renews monthly. Cancel any time; the plan stays until the period ends."
          : "Paid with Finik by QR from any Kyrgyz bank app. Each payment covers 30 days and never renews by itself."}
      </p>
    </div>
  );
}
