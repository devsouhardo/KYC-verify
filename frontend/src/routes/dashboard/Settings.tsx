import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { Logo } from "../../components/Logo";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, type ThemeSettings } from "../../lib/api";
import s from "./Settings.module.css";

const DEFAULT_PRIMARY = "#9fe870";
const DEFAULT_ACCENT = "#163300";
const MAX_LOGO_BYTES = 8 * 1024 * 1024;

/** Tenant white-label theme (G10.3): logo + brand colors applied to the
    hosted journey and the applicant result email, gated by the white_label
    plan feature. A starter tenant sees the same controls, disabled, with an
    upgrade prompt — the plan check lives on the server; this page just
    reflects it. */
export function Settings() {
  const [settings, setSettings] = useState<ThemeSettings | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [primary, setPrimary] = useState(DEFAULT_PRIMARY);
  const [accent, setAccent] = useState(DEFAULT_ACCENT);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [logoPreview, setLogoPreview] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    setSettings(null);
    try {
      const data = await api.themeSettings();
      setSettings(data);
      setPrimary(data.primary_color ?? DEFAULT_PRIMARY);
      setAccent(data.accent_color ?? DEFAULT_ACCENT);
    } catch (e) {
      setLoadError(isApiError(e) ? e.message : "Couldn't load settings.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    return () => {
      if (logoPreview) URL.revokeObjectURL(logoPreview);
    };
  }, [logoPreview]);

  const whiteLabel = settings?.features.white_label ?? false;

  async function saveColors(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaveError(null);
    try {
      setSettings(await api.patchTheme({ primary_color: primary, accent_color: accent }));
    } catch (err) {
      setSaveError(isApiError(err) ? err.message : "Couldn't save the theme.");
    } finally {
      setSaving(false);
    }
  }

  function pickLogo(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0] ?? null;
    setUploadError(null);
    if (logoPreview) URL.revokeObjectURL(logoPreview);
    if (file && file.size > MAX_LOGO_BYTES) {
      setUploadError("Logo exceeds 8 MB.");
      setLogoFile(null);
      setLogoPreview(null);
      return;
    }
    setLogoFile(file);
    setLogoPreview(file ? URL.createObjectURL(file) : null);
  }

  async function saveLogo() {
    if (!logoFile) return;
    setUploading(true);
    setUploadError(null);
    try {
      const { logo_url } = await api.uploadLogo(logoFile);
      setSettings((prev) => (prev ? { ...prev, logo_url } : prev));
      setLogoFile(null);
      // The saved URL is now the source of truth — drop the local blob
      // preview so a later re-render doesn't keep pointing at a revoked
      // object URL.
      if (logoPreview) URL.revokeObjectURL(logoPreview);
      setLogoPreview(null);
      if (fileInput.current) fileInput.current.value = "";
    } catch (err) {
      setUploadError(isApiError(err) ? err.message : "Couldn't upload the logo.");
    } finally {
      setUploading(false);
    }
  }

  const previewLogo = logoPreview ?? settings?.logo_url ?? null;

  return (
    <DashboardShell title="Settings">
      {loadError ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load settings"
          body={loadError}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : !settings ? (
        <SkeletonTable rows={2} />
      ) : (
        <div className={s.layout}>
          <Card className={s.form}>
            <p className="t-body-strong">White-label theme</p>
            {!whiteLabel ? (
              <p className={`t-caption ${s.upgrade}`}>
                <Icon name="info" size={16} aria-hidden="true" />
                <span>
                  Custom branding is a Growth/Enterprise feature. Upgrade in{" "}
                  <a href="/dashboard/billing">Billing</a> to set a logo and colors.
                </span>
              </p>
            ) : null}

            <form onSubmit={saveColors} className={s.colors}>
              <div className="field">
                <label className="field__label" htmlFor="st-primary">
                  Primary color
                </label>
                <input
                  id="st-primary"
                  type="color"
                  className={s.swatch}
                  value={primary}
                  disabled={!whiteLabel}
                  onChange={(e) => setPrimary(e.target.value)}
                />
              </div>
              <div className="field">
                <label className="field__label" htmlFor="st-accent">
                  Accent color
                </label>
                <input
                  id="st-accent"
                  type="color"
                  className={s.swatch}
                  value={accent}
                  disabled={!whiteLabel}
                  onChange={(e) => setAccent(e.target.value)}
                />
              </div>
              <Button type="submit" loading={saving} disabled={!whiteLabel}>
                Save colors
              </Button>
              {saveError ? <p className={s.warn}>{saveError}</p> : null}
            </form>

            <div className={s.logoRow}>
              <label className="field__label" htmlFor="st-logo">
                Logo
              </label>
              <input
                id="st-logo"
                ref={fileInput}
                type="file"
                accept="image/png,image/svg+xml"
                disabled={!whiteLabel}
                onChange={pickLogo}
              />
              <Button type="button" onClick={() => void saveLogo()} loading={uploading} disabled={!whiteLabel || !logoFile}>
                Upload logo
              </Button>
              {uploadError ? <p className={s.warn}>{uploadError}</p> : null}
              <p className={`t-caption ${s.note}`}>
                PNG or SVG, up to 8 MB. SVGs with a script, event handler, or embedded HTML are rejected.
              </p>
            </div>
          </Card>

          <Card className={s.preview}>
            <p className="t-body-strong">Preview</p>
            <p className={`t-caption ${s.note}`}>How this looks on the hosted journey.</p>
            <div className={s.frame} style={{ "--primary": primary, "--forest": accent } as React.CSSProperties}>
              <div className={s.frameBar}>
                {previewLogo ? (
                  <img className="logo__tenant" src={previewLogo} alt="" />
                ) : (
                  <Logo compact />
                )}
              </div>
              {/* Not a real <button disabled>: .btn--primary:disabled swaps in the
                  fixed --primary-pale token, which would hide the tenant's actual
                  color from this exact preview. A non-interactive div styled the
                  same way stays on the live var(--primary). */}
              <div className={`btn btn--primary ${s.frameCta}`} aria-hidden="true">
                Continue
              </div>
              {!whiteLabel ? (
                <p className={`journey__secured ${s.frameFooter}`}>
                  <Icon name="lock" size={12} />
                  Secured by Veritas
                </p>
              ) : null}
            </div>
          </Card>
        </div>
      )}
    </DashboardShell>
  );
}
