import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { Modal } from "../../components/Modal";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, TEAM_ROLES, type TeamMember, type TeamRole } from "../../lib/api";
import s from "./Team.module.css";

const ROLE_COPY: Record<TeamRole, string> = {
  admin: "Full access, including team management and billing.",
  reviewer: "Can resolve the review queue and create verification links.",
  viewer: "Read-only: sessions, analytics, and settings.",
};

/** Team management — self-serve replacement for the manual
    scripts/set-dashboard-claims.py flow. Invite by email, change a role,
    remove access; every change sets the customerId/role Identity Platform
    claims that dashboard auth reads (admin only, one of exactly three roles). */
export function Team() {
  const [rows, setRows] = useState<TeamMember[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [inviteOpen, setInviteOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<TeamRole>("viewer");
  const [inviteError, setInviteError] = useState<string | null>(null);

  const [confirmRemove, setConfirmRemove] = useState<TeamMember | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setRows(null);
    try {
      setRows(await api.team());
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load the team.");
      setRows([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function invite() {
    setBusy(true);
    setInviteError(null);
    try {
      await api.inviteTeamMember(email.trim(), role);
      setInviteOpen(false);
      setEmail("");
      setRole("viewer");
      await load();
    } catch (e) {
      setInviteError(isApiError(e) ? e.message : "Couldn't send that invite.");
    } finally {
      setBusy(false);
    }
  }

  async function changeRole(member: TeamMember, next: TeamRole) {
    setError(null);
    try {
      await api.setTeamRole(member.uid, next);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't change that role.");
    }
  }

  async function remove(member: TeamMember) {
    setBusy(true);
    setError(null);
    try {
      await api.removeTeamMember(member.uid);
      setConfirmRemove(null);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't remove that member.");
    } finally {
      setBusy(false);
    }
  }

  const columns: Column<TeamMember>[] = [
    {
      key: "email",
      header: "Email",
      render: (r) => (
        <span className={s.email}>
          {r.email}
          {r.status === "invited" ? <span className={s.pending}>Invite pending</span> : null}
        </span>
      ),
    },
    {
      key: "role",
      header: "Role",
      render: (r) => (
        <select
          className={`field__input ${s.roleSelect}`}
          value={r.role}
          aria-label={`Role for ${r.email}`}
          onChange={(e) => void changeRole(r, e.target.value as TeamRole)}
        >
          {TEAM_ROLES.map((opt) => (
            <option key={opt} value={opt}>
              {opt[0].toUpperCase() + opt.slice(1)}
            </option>
          ))}
        </select>
      ),
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (r) => (
        <Button variant="tertiary" onClick={() => setConfirmRemove(r)}>
          Remove
        </Button>
      ),
    },
  ];

  return (
    <DashboardShell
      title="Team"
      actions={
        <Button disabled={busy} onClick={() => setInviteOpen(true)}>
          + Invite
        </Button>
      }
    >
      <p className={`t-body ${s.lede}`}>
        Everyone with access to this dashboard, and the role that shapes what they can do.
        Replaces the old <code className="t-mono">set-dashboard-claims.py</code> script — changes
        here take effect the same way, on the person&apos;s next sign-in.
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
          rowKey={(r) => r.uid}
          empty={
            <EmptyState
              icon="id"
              title="No team members yet"
              body="Invite a teammate by email to give them dashboard access."
              action={<Button onClick={() => setInviteOpen(true)}>+ Invite</Button>}
            />
          }
        />
      )}

      <Modal
        open={inviteOpen}
        onClose={() => setInviteOpen(false)}
        title="Invite a teammate"
        footer={
          <div className={s.confirmActions}>
            <Button variant="tertiary" onClick={() => setInviteOpen(false)}>
              Cancel
            </Button>
            <Button loading={busy} disabled={!email.trim()} onClick={() => void invite()}>
              Send invite
            </Button>
          </div>
        }
      >
        <form
          className={s.inviteForm}
          onSubmit={(e) => {
            e.preventDefault();
            if (email.trim()) void invite();
          }}
        >
          <div className="field">
            <label className="field__label" htmlFor="team-email">
              Email
            </label>
            <input
              id="team-email"
              type="email"
              required
              className="field__input"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="teammate@company.com"
            />
          </div>
          <div className="field">
            <label className="field__label" htmlFor="team-role">
              Role
            </label>
            <select
              id="team-role"
              className="field__input"
              value={role}
              onChange={(e) => setRole(e.target.value as TeamRole)}
            >
              {TEAM_ROLES.map((opt) => (
                <option key={opt} value={opt}>
                  {opt[0].toUpperCase() + opt.slice(1)}
                </option>
              ))}
            </select>
            <p className="field__hint">{ROLE_COPY[role]}</p>
          </div>
          {inviteError ? (
            <p className={`t-small ${s.error}`} role="alert">
              <Icon name="alert" size={16} aria-hidden="true" /> <span>{inviteError}</span>
            </p>
          ) : null}
        </form>
      </Modal>

      <Modal
        open={!!confirmRemove}
        onClose={() => setConfirmRemove(null)}
        title="Remove this teammate?"
        footer={
          <div className={s.confirmActions}>
            <Button variant="tertiary" onClick={() => setConfirmRemove(null)}>
              Cancel
            </Button>
            <Button loading={busy} onClick={() => confirmRemove && void remove(confirmRemove)}>
              Remove
            </Button>
          </div>
        }
      >
        <p className="t-body">
          <code className="t-mono">{confirmRemove?.email}</code> immediately loses dashboard
          access. This can&apos;t be undone from here — invite them again to restore it.
        </p>
      </Modal>
    </DashboardShell>
  );
}
