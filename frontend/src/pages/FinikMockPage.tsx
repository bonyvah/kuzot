import { useMemo } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { formatMoney, useFinikPay, useFinikPayment } from "../api/billing";
import { errorText } from "../api/client";
import { Button } from "../components/Button";
import { Chip } from "../components/Chip";
import "./Billing.css";
import "./Page.css";

/**
 * Stands in for Finik's hosted QR page until there is a merchant contract.
 * "Pay" plays the customer scanning the code: the backend then sends itself
 * the signed webhook Finik would send.
 */
export function FinikMockPage() {
  const { paymentId = "" } = useParams();
  const navigate = useNavigate();
  const payment = useFinikPayment(paymentId);
  const pay = useFinikPay(paymentId, payment.data?.org_id);

  if (payment.isLoading) return <p className="page page__note">Loading…</p>;
  if (payment.error || !payment.data) {
    return (
      <div className="page">
        <p className="page__error">{errorText(payment.error)}</p>
        <Link to="/billing">Back to billing</Link>
      </div>
    );
  }
  const p = payment.data;
  const paid = p.status === "paid";

  return (
    <div className="page">
      <div className="finik">
        <Chip tone="warning">Test payment, no money moves</Chip>
        <h1 className="page__title">Pay with Finik</h1>
        <p className="page__note">
          Kuzot {p.plan_name} for {p.org_name}, 30 days
        </p>
        <span className="finik__amount">{formatMoney(p.amount_minor, p.currency)}</span>
        <FakeQr seed={p.id} />
        <p className="page__note">Scan with the Finik app or any Kyrgyz bank app.</p>
        {paid ? (
          <Button onClick={() => navigate("/billing?checkout=success")}>Paid. Back to billing</Button>
        ) : (
          <div className="finik__actions">
            <Button
              disabled={pay.isPending}
              onClick={() => pay.mutate(undefined, { onSuccess: () => navigate("/billing?checkout=success") })}
            >
              {pay.isPending ? "Paying…" : "Simulate successful payment"}
            </Button>
            <Button variant="text" onClick={() => navigate("/billing?checkout=canceled")}>
              Cancel
            </Button>
          </div>
        )}
        {pay.error && <p className="page__error">{errorText(pay.error)}</p>}
        <details>
          <summary>Request a real Finik integration would send</summary>
          <pre>{JSON.stringify(p.finik_request, null, 2)}</pre>
        </details>
      </div>
    </div>
  );
}

/** A QR-looking grid derived from the payment id. It encodes nothing. */
function FakeQr({ seed }: { seed: string }) {
  const size = 25;
  const cells = useMemo(() => {
    let h = 2166136261;
    for (const ch of seed) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
    // mulberry32: an even scatter, unlike stepping the hash per cell
    const random = () => {
      h = (h + 0x6d2b79f5) | 0;
      let t = Math.imul(h ^ (h >>> 15), 1 | h);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const out: [number, number][] = [];
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        if (!inFinder(x, y, size) && random() < 0.5) out.push([x, y]);
      }
    }
    return out;
  }, [seed]);

  return (
    <svg className="finik__qr" viewBox={`0 0 ${size} ${size}`} role="img" aria-label="Payment QR code (test)">
      {cells.map(([x, y]) => (
        <rect key={`${x}-${y}`} x={x} y={y} width={1} height={1} fill="#000" />
      ))}
      {[
        [0, 0],
        [size - 7, 0],
        [0, size - 7],
      ].map(([x, y]) => (
        <g key={`${x}-${y}`}>
          <rect x={x + 0.5} y={y + 0.5} width={6} height={6} fill="none" stroke="#000" strokeWidth={1} />
          <rect x={x + 2} y={y + 2} width={3} height={3} fill="#000" />
        </g>
      ))}
    </svg>
  );
}

function inFinder(x: number, y: number, size: number) {
  const near = (v: number, start: number) => v >= start && v < start + 8;
  return (near(x, 0) && near(y, 0)) || (near(x, size - 8) && near(y, 0)) || (near(x, 0) && near(y, size - 8));
}
