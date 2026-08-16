import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { Modal } from "../../components/Modal";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, type ApiKeyRow, type MintedKey } from "../../lib/api";
import s from "./ApiKeys.module.css";

/** API keys. The secret exists in exactly one response and is never stored, so
    the reveal modal is the only chance to copy it — the copy says as much. */
export function ApiKeys() {
  const [rows, setRows] = useState<ApiKeyRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [minted, setMinted] = useState<MintedKey | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState<ApiKeyRow | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setRows(null);
    try {
      setRows(await api.keys());
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load keys.");
      setRows([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function mint(live: boolean) {
    setBusy(true);
    setError(null);
    try {
      setMinted(await api.createKey(live));
      setCopied(false);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't create a key.");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(row: ApiKeyRow) {
    setBusy(true);
    setError(null);
    try {
      await api.revokeKey(row.prefix);
      setConfirmRevoke(null);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't revoke that key.");
    } finally {
      setBusy(false);
    }
  }

  const columns: Column<ApiKeyRow>[] = [
    {
      key: "prefix",
      header: "Key",
      // A record seeded outside the mint path has no prefix; show that plainly
      // rather than rendering a blank cell that looks like a loading bug.
      render: (r) => <span className="t-mono">{r.prefix || "— (seeded, no prefix)"}…</span>,
    },
    {
      key: "env",
      header: "Environment",
      render: (r) => (
        <span className={`${s.env} ${r.live ? s.envLive : s.envTest}`}>{r.live ? "Live" : "Test"}</span>
      ),
    },
    {
      key: "state",
      header: "State",
      render: (r) => (
        <span className={r.revoked ? s.revoked : s.active}>{r.revoked ? "Revoked" : "Active"}</span>
      ),
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (r) =>
        r.revoked || !r.prefix ? null : (
          <Button variant="tertiary" onClick={() => setConfirmRevoke(r)}>
            Revoke
          </Button>
        ),
    },
  ];

  return (
    <DashboardShell
      title="API keys"
      actions={
        <div className={s.actions}>
          <Button variant="secondary" disabled={busy} onClick={() => void mint(false)}>
            New test key
          </Button>
          <Button disabled={busy} onClick={() => void mint(true)}>
            New live key
          </Button>
        </div>
      }
    >
      <p className={`t-body ${s.lede}`}>
        Keys authenticate your server against the Veritas API. Test keys run the sandbox fixtures;
        live keys run real verifications and bill.
      </p>

      {error ? (
        <p className={`t-small ${s.error}`} role="alert">
          <Icon name="alert" size={16} aria-hidden="true" /> <span>{error}</span>
        </p>
      ) : null}

      {rows === null ? (
        <SkeletonTable rows={3} />
      ) : (
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(r) => r.prefix || `seeded-${r.live}`}
          empty={
            <EmptyState
              icon="key"
              title="No keys yet"
              body="Create a test key to start integrating, and a live key when you're ready to verify real people."
            />
          }
        />
      )}

      <Modal
        open={!!minted}
        onClose={() => setMinted(null)}
        title="Copy your new key"
        footer={
          <Button onClick={() => setMinted(null)}>I&apos;ve saved it</Button>
        }
      >
        <p className="t-body">
          This is the only time this key is shown. We store a hash, not the key — if you lose it,
          revoke it and create another.
        </p>
        <code className={`t-mono ${s.secret}`}>{minted?.key}</code>
        <Button
          block
          variant="secondary"
          onClick={() => {
            if (!minted) return;
            navigator.clipboard
              .writeText(minted.key)
              .then(() => setCopied(true))
              .catch(() => setError("Couldn't copy — select the key and copy it manually."));
          }}
        >
          <span className={s.copyInner}>
            <Icon name={copied ? "check" : "copy"} size={16} />
            {copied ? "Copied" : "Copy key"}
          </span>
        </Button>
      </Modal>

      <Modal
        open={!!confirmRevoke}
        onClose={() => setConfirmRevoke(null)}
        title="Revoke this key?"
        footer={
          <div className={s.confirmActions}>
            <Button variant="tertiary" onClick={() => setConfirmRevoke(null)}>
              Cancel
            </Button>
            <Button loading={busy} onClick={() => confirmRevoke && void revoke(confirmRevoke)}>
              Revoke key
            </Button>
          </div>
        }
      >
        <p className="t-body">
          Any server still using <code className="t-mono">{confirmRevoke?.prefix}…</code> stops
          working immediately. This can&apos;t be undone.
        </p>
      </Modal>
    </DashboardShell>
  );
}
