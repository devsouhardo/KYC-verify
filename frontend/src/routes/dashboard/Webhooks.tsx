import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, type WebhookConfig } from "../../lib/api";
import s from "./Webhooks.module.css";

/** Every event Veritas emits, so the page is useful even before one is subscribed. */
const KNOWN_EVENTS = [
  { name: "verification.started", when: "The applicant accepted consent." },
  { name: "verification.completed", when: "A decision was reached — approved or declined." },
  { name: "verification.review.opened", when: "A human needs to look at it." },
  { name: "verification.review.resolved", when: "A reviewer approved or declined it." },
  { name: "verification.abandoned", when: "The applicant declined consent or dropped out." },
  { name: "verification.expired", when: "The link ran out before they finished." },
];

/** Webhook config, read-only. Changing the endpoint is a signed API operation
    (PATCH /v1/webhook with a key) — a delivery target is exactly the kind of
    thing that should not be changeable from a browser session alone. */
export function Webhooks() {
  const [config, setConfig] = useState<WebhookConfig | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setConfig(null);
    try {
      setConfig(await api.webhook());
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load the webhook config.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const subscribed = config?.events ?? [];

  return (
    <DashboardShell
      title="Webhooks"
      actions={
        <Button variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      {error ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load webhooks"
          body={error}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : !config ? (
        <SkeletonTable rows={2} />
      ) : (
        <div className={s.stack}>
          <Card className={s.endpoint}>
            <p className="t-caption u-caps">Delivery endpoint</p>
            {config.url ? (
              <code className={`t-mono ${s.url}`}>{config.url}</code>
            ) : (
              <p className="t-body">
                No endpoint set — results are available through the API and this dashboard only.
              </p>
            )}
          </Card>

          <Card className={s.events}>
            <p className="t-body-strong">Events</p>
            <ul className={s.eventList}>
              {KNOWN_EVENTS.map((e) => {
                // An empty subscription list means the API sends everything.
                const on = subscribed.length === 0 || subscribed.includes(e.name);
                return (
                  <li key={e.name} className={s.event}>
                    <span className={`${s.dot} ${on ? s.dotOn : s.dotOff}`} aria-hidden="true" />
                    <span className={s.eventText}>
                      <code className={`t-mono ${s.eventName}`}>{e.name}</code>
                      <span className={`t-small ${s.eventWhen}`}>{e.when}</span>
                    </span>
                    <span className="t-caption">{on ? "Subscribed" : "Not subscribed"}</span>
                  </li>
                );
              })}
            </ul>
            {subscribed.length === 0 ? (
              <p className={`t-caption ${s.note}`}>
                No explicit subscription list, so every event is delivered.
              </p>
            ) : null}
          </Card>

          <p className={`t-small ${s.help}`}>
            <Icon name="info" size={16} aria-hidden="true" />
            <span>
              To change the endpoint or the event list, call{" "}
              <code className="t-mono">PATCH /v1/webhook</code> with an API key. Deliveries are
              signed, so verify the signature before trusting a payload.
            </span>
          </p>
        </div>
      )}
    </DashboardShell>
  );
}
