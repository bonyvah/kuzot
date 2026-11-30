import { useEffect } from "react";

import { LandingFooter, LandingHeader } from "./landing/Chrome";
import { PricingSection } from "./landing/Pricing";
import "./LandingPage.css";

const FAQ = [
  {
    q: "Can I try Kuzot before paying?",
    a: "Yes. The Free plan has no time limit and needs no card. Upgrade from Plan and billing whenever you need more.",
  },
  {
    q: "What happens when I reach a limit?",
    a: "Everything you already track keeps working. Kuzot only stops you from adding more until you upgrade or remove something.",
  },
  {
    q: "How do I cancel?",
    a: "Card subscriptions can be canceled from Plan and billing. You keep the plan until the paid month ends, then move to Free. Finik payments never renew, so there is nothing to cancel.",
  },
  {
    q: "Which plan is for teams?",
    a: "Team, bought by a shared organization. Individual is for a personal organization, which only you can see.",
  },
  {
    q: "Can I pay in som?",
    a: "Yes. Choose KGS and pay with Finik by scanning a QR code with any Kyrgyz bank app. Each payment covers 30 days.",
  },
];

/** Public pricing page, reachable signed in or not. */
export function PricingPage() {
  useEffect(() => {
    document.title = "Pricing · Kuzot";
    return () => {
      document.title = "Kuzot";
    };
  }, []);

  return (
    <div className="landing">
      <LandingHeader />
      <main id="main">
        <section className="landing__section" aria-labelledby="pricing-title">
          <div className="landing__wrap">
            <PricingSection headingLevel={1} />
          </div>
        </section>
        <section className="landing__section landing__section--tint" aria-labelledby="pricing-faq-title">
          <div className="landing__wrap landing__narrow">
            <h2 id="pricing-faq-title" className="landing__h2">
              Billing questions
            </h2>
            <div className="faq">
              {FAQ.map((item) => (
                <details key={item.q} className="faq__item">
                  <summary>{item.q}</summary>
                  <p>{item.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>
      </main>
      <LandingFooter />
    </div>
  );
}
