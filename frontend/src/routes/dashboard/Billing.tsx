import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Bento, Cell, SegmentBar, SkeletonTiles, type Segment } from "../../components/dashboard";
import { api, isApiError, type PlanSettings } from "../../lib/api";
import s from "./Billing.module.css";

/** The counters that cost money, in the order they are explained. A session bumps
    `sessions_created` or `fast_pass_sessions` and never both (#215), so the two are
    disjoint: a fast pass is listed beside verifications rather than inside them
    because it bills on its own rate (G7.2), and adding them is the month's real
    total — the same sum the server caps on. */
const METERED: { key: string; label: string }[] = [
  { key: "sessions_created", label: "Verifications" },
  { key: "fast_pass_sessions", label: "Fast passes" },
  { key: "credentials_issued", label: "Credentials issued" },
];

const PLAN_LABEL: Record<PlanSettings["plan"], string> = {
  starter: "Starter",
  growth: "Growth",
  enterprise: "Enterprise",
};

/** First of next month, in the tenant's own locale. The cap is a calendar-month
    window on the server (`usage/{customer}_{YYYYMM}`), so this is a fact and not
    a guess. */
function resetsOn(): string {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth() + 1, 1)
    .toLocaleDateString(undefined, { day: "numeric", month: "long" });
}

/** Billing: what this month has used against the plan's ceiling, and a way out
    to Stripe for everything Stripe already renders. No amounts are shown — the
    only authoritative figure lives on the invoice. */
export function Billing() {
  const [plan, setPlan] = useState<PlanSettings | null>(null);
  const [usage, setUsage] = useState<Record<string, number> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const [portalError, setPortalError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setPlan(null);
    setUsage(null);
    try {
      const [settings, insights] = await Promise.all([api.planSettings(), api.insights()]);
      setPlan(settings);
      setUsage(insights.usage);
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load billing.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /** Fetched on the click, not on load: a portal session expires, and a tenant
      who leaves this tab open would otherwise follow a dead link. */
  const openPortal = useCallback(async () => {
    setPortalError(null);
    setOpening(true);
    try {
      const { url } = await api.billingPortal();
      window.location.assign(url);
    } catch (e) {
      setPortalError(isApiError(e) ? e.message : "Couldn't reach Stripe. Try again.");
      setOpening(false);
    }
  }, []);

  const verifications = usage?.sessions_created ?? 0;
  const fastPasses = usage?.fast_pass_sessions ?? 0;
  const counted = verifications + fastPasses;
  const cap = plan?.effective_monthly_cap ?? null;
  const remaining = cap === null ? null : Math.max(0, cap - counted);

  // The bar is the same SegmentBar the Overview decision mix uses; the ceiling
  // is just a third segment. An uncapped tenant has no remainder to draw, so
  // the bar becomes a plain split of what they used.
  const segments: Segment[] = [
    { key: "verifications", label: "Verifications", value: verifications, color: "var(--forest)" },
    { key: "fast_pass", label: "Fast passes", value: fastPasses, color: "var(--primary)" },
    ...(remaining !== null ? [{ key: "left", label: "Left", value: remaining, color: "var(--canvas-soft)" }] : []),
  ];

  // Every metered line shows, including the zeroes: "fast passes: 0" is an
  // answer, and a row that disappears at zero is a row nobody can find.
  const metered = METERED.map((m) => ({ ...m, value: usage?.[m.key] ?? 0 }));

  return (
    <DashboardShell
      title="Billing"
      actions={
        <Button onClick={() => void openPortal()} loading={opening}>
          Manage in Stripe
        </Button>
      }
    >
      {error ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load billing"
          body={error}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : !plan || !usage ? (
        <SkeletonTiles />
      ) : (
        <>
          <p className={`t-caption ${s.period}`}>This calendar month</p>

          <div className={s.blocks}>
            <Bento>
              <Cell span={8} title="Usage">
                <p className={s.headline}>
                  <span className={s.headlineValue}>{counted.toLocaleString()}</span>
                  {cap !== null ? (
                    <span className={s.headlineOf}>of {cap.toLocaleString()}</span>
                  ) : (
                    <span className={s.headlineOf}>uncapped</span>
                  )}
                </p>

                <SegmentBar segments={segments} />

                {cap !== null && remaining === 0 ? (
                  <p className={s.warn}>
                    Cap reached. New verifications are refused until {resetsOn()}.
                  </p>
                ) : (
                  <p className={s.note}>
                    {cap !== null ? `${remaining?.toLocaleString()} left. ` : ""}
                    Resets {resetsOn()}. Fast passes are billed on their own rate.
                  </p>
                )}

                <table className={s.counts}>
                  <thead>
                    <tr>
                      <th>Metered this month</th>
                      <th>Count</th>
                    </tr>
                  </thead>
                  <tbody>
                    {metered.map((m) => (
                      <tr key={m.key}>
                        <td>{m.label}</td>
                        <td>{m.value.toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className={s.note}>
                  Counts, not amounts. The figure that is owed is the one on the invoice.
                </p>
              </Cell>

              <Cell span={4} tone="forest" title="Plan">
                <div className={s.plan}>
                  <p className={s.headline}>
                    <span className={s.headlineValue}>{PLAN_LABEL[plan.plan]}</span>
                  </p>
                  <p className={s.note}>
                    {cap === null
                      ? "Uncapped verifications."
                      : `${cap.toLocaleString()} verifications a month${
                          plan.monthly_cap !== null ? ", set for your account" : ""
                        }.`}
                  </p>
                  <Button variant="primary" block onClick={() => void openPortal()} loading={opening}>
                    Manage plan and invoices
                  </Button>
                  {portalError ? <p className={s.warn}>{portalError}</p> : null}
                  <p className={s.note}>
                    Invoices, receipts, payment method and plan changes open in Stripe.
                  </p>
                </div>
              </Cell>
            </Bento>
          </div>
        </>
      )}
    </DashboardShell>
  );
}
