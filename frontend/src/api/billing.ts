import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { keys } from "./queries";

export type PlanId = "free" | "individual" | "team";
export type Provider = "stripe" | "finik";
export type Resource = "workspaces" | "competitors" | "members";
export type Limits = Record<Resource, number>;

export interface PlanPrice {
  provider: Provider;
  currency: string;
  amount_minor: number;
  period: string;
}

export interface Plan {
  id: PlanId;
  name: string;
  org_type: "personal" | "team" | null;
  limits: Limits;
  prices: PlanPrice[];
}

export interface Subscription {
  provider: Provider;
  plan: PlanId;
  status: "active" | "past_due" | "canceled";
  current_period_end: string | null;
  cancel_at_period_end: boolean;
}

export interface Payment {
  id: string;
  org_id: string;
  provider: Provider;
  plan: PlanId;
  amount_minor: number;
  currency: string;
  status: "pending" | "paid";
  created_at: string;
  paid_at: string | null;
}

export interface BillingOverview {
  plan: PlanId;
  subscription: Subscription | null;
  limits: Limits;
  usage: Limits;
  providers: Provider[];
  payments: Payment[];
}

export interface FinikMockPayment extends Payment {
  plan_name: string;
  org_name: string;
  finik_request: Record<string, unknown>;
}

export const billingKeys = {
  plans: ["billing", "plans"] as const,
  overview: (orgId: string) => ["organizations", orgId, "billing"] as const,
  finik: (paymentId: string) => ["billing", "finik", paymentId] as const,
};

export const billingApi = {
  plans: () => api<Plan[]>("/billing/plans", { auth: false }),
  overview: (orgId: string) => api<BillingOverview>(`/organizations/${orgId}/billing`),
  checkout: (orgId: string, plan: PlanId, provider: Provider) =>
    api<{ payment_id: string; checkout_url: string }>(`/organizations/${orgId}/billing/checkout`, {
      method: "POST",
      body: { plan, provider },
    }),
  cancel: (orgId: string) => api<Subscription>(`/organizations/${orgId}/billing/cancel`, { method: "POST" }),
  finikPayment: (paymentId: string) => api<FinikMockPayment>(`/billing/finik-mock/${paymentId}`),
  finikPay: (paymentId: string) => api<Payment>(`/billing/finik-mock/${paymentId}/pay`, { method: "POST" }),
};

export function usePlans() {
  return useQuery({ queryKey: billingKeys.plans, queryFn: billingApi.plans, staleTime: Infinity });
}

/** While `awaitingPayment`, poll: the provider's webhook may land a few seconds after the redirect. */
export function useBilling(orgId: string, awaitingPayment = false) {
  return useQuery({
    queryKey: billingKeys.overview(orgId),
    queryFn: () => billingApi.overview(orgId),
    refetchInterval: awaitingPayment ? 2000 : false,
  });
}

export function useCheckout(orgId: string) {
  return useMutation({
    mutationFn: ({ plan, provider }: { plan: PlanId; provider: Provider }) =>
      billingApi.checkout(orgId, plan, provider),
    // Stripe's page is on another site; Finik's mock page is ours. Either way, leave.
    onSuccess: ({ checkout_url }) => window.location.assign(checkout_url),
  });
}

function useRefreshBilling(orgId: string) {
  const qc = useQueryClient();
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: billingKeys.overview(orgId) }),
      // the plan also shows on the organization itself
      qc.invalidateQueries({ queryKey: keys.organizations, exact: true }),
    ]);
}

export function useCancelSubscription(orgId: string) {
  const refresh = useRefreshBilling(orgId);
  return useMutation({ mutationFn: () => billingApi.cancel(orgId), onSuccess: refresh });
}

export function useFinikPayment(paymentId: string) {
  return useQuery({ queryKey: billingKeys.finik(paymentId), queryFn: () => billingApi.finikPayment(paymentId) });
}

export function useFinikPay(paymentId: string, orgId: string | undefined) {
  const refresh = useRefreshBilling(orgId ?? "");
  return useMutation({ mutationFn: () => billingApi.finikPay(paymentId), onSuccess: refresh });
}

export function formatMoney(amountMinor: number, currency: string): string {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: currency.toUpperCase(),
    maximumFractionDigits: amountMinor % 100 === 0 ? 0 : 2,
  }).format(amountMinor / 100);
}
