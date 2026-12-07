import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import MCPIntegrationsPanel from '../components/MCPIntegrationsPanel';
import { Button, Notice } from '../components/Primitives';

const LOCAL_FALLBACK_PRESETS = [
  ['lmstudio', 'LM Studio (:1234/v1)', 'openai_compatible', 'http://127.0.0.1:1234/v1'],
  ['ollama', 'Ollama (:11434)', 'ollama', 'http://127.0.0.1:11434'],
  ['llamacpp', 'llama.cpp (:8080/v1)', 'openai_compatible', 'http://127.0.0.1:8080/v1'],
];

function Section({ n, title, description, children }) {
  return (
    <section className="border-t border-rule pt-6 first:border-0 first:pt-0">
      <div className="mb-4 flex items-baseline gap-3">
        <span className="font-mono text-[11px] tabular-nums text-ink/40">
          {String(n).padStart(2, '0')}
        </span>
        <div>
          <h2 className="text-[15px] font-medium text-ink">{title}</h2>
          {description && <p className="mt-0.5 text-[13px] text-ink/55">{description}</p>}
        </div>
      </div>
      <div className="space-y-4 pl-8">{children}</div>
    </section>
  );
}

export default function Settings({ year, onSaved }) {
  const [presets, setPresets] = useState([]);
  const [form, setForm] = useState(null);
  const [status, setStatus] = useState(null);
  const [keyStatuses, setKeyStatuses] = useState({});
  const [keyringAvailable, setKeyringAvailable] = useState(true);
  const [usageSteps, setUsageSteps] = useState([]);
  const [countries, setCountries] = useState([]);
  const [customTermsText, setCustomTermsText] = useState('');
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [savedBanner, setSavedBanner] = useState(null);

  // Security & Encrypted Vault state
  const [authStatus, setAuthStatus] = useState(null);
  const [secBusy, setSecBusy] = useState(false);
  const [secError, setSecError] = useState(null);
  const [secBanner, setSecBanner] = useState(null);
  const [secForm, setSecForm] = useState({
    passphrase: '',
    confirm: '',
    current_passphrase: '',
    new_passphrase: '',
    idle_timeout_minutes: 15,
    encrypt_vault: true,
    keychain_unlock: false,
  });

  const load = async () => {
    try {
      const [res, sec, ctry] = await Promise.all([
        api.llmSettings(),
        api.authStatus(),
        api.taxCountries().catch(() => ({ countries: [] })),
      ]);
      setPresets(res.presets || []);
      setForm({ ...res.config, api_key: res.config?.is_cloud ? '' : (res.config?.api_key || '') });
      setCustomTermsText((res.config?.custom_redaction_terms || []).join(', '));
      setStatus(res.status);
      setKeyStatuses(res.key_statuses || {});
      setKeyringAvailable(Boolean(res.keyring_available));
      setUsageSteps(res.model_usage || []);
      setCountries(ctry?.countries || []);
      setAuthStatus(sec);
      setSecForm((f) => ({
        ...f,
        idle_timeout_minutes: sec.idle_timeout_minutes ?? 15,
        encrypt_vault: sec.auth_enabled ? Boolean(sec.vault_encryption_enabled) : true,
        keychain_unlock: Boolean(sec.keychain_unlock_enabled),
      }));
    } catch (err) {
      setError(err.message);
    }
  };

  useEffect(() => { load(); }, []);

  const enableLock = async (e) => {
    e.preventDefault();
    setSecError(null);
    setSecBanner(null);
    if (secForm.passphrase.length < 6) {
      setSecError('Passphrase must be at least 6 characters.');
      return;
    }
    if (secForm.passphrase !== secForm.confirm) {
      setSecError('Passphrases do not match.');
      return;
    }
    setSecBusy(true);
    try {
      const res = await api.authSetup({
        passphrase: secForm.passphrase,
        idle_timeout_minutes: Number(secForm.idle_timeout_minutes),
        encrypt_vault: Boolean(secForm.encrypt_vault),
        keychain_unlock: Boolean(secForm.keychain_unlock),
      });
      setAuthStatus(res.status);
      setSecForm((f) => ({ ...f, passphrase: '', confirm: '', current_passphrase: '', new_passphrase: '' }));
      const mig = res.migration?.processed
        ? ` Encrypted ${res.migration.processed} existing file(s) with AES-256-GCM.`
        : '';
      setSecBanner(`App lock enabled.${mig}`);
      onSaved?.();
    } catch (err) {
      setSecError(err.message);
    } finally {
      setSecBusy(false);
    }
  };

  const updateLock = async (e, disableAuth = false) => {
    e.preventDefault();
    setSecError(null);
    setSecBanner(null);
    if (!secForm.current_passphrase) {
      setSecError('Enter your current passphrase to change security settings.');
      return;
    }
    setSecBusy(true);
    try {
      const res = await api.authUpdateSettings({
        current_passphrase: secForm.current_passphrase,
        new_passphrase: !disableAuth && secForm.new_passphrase ? secForm.new_passphrase : null,
        idle_timeout_minutes: Number(secForm.idle_timeout_minutes),
        encrypt_vault: Boolean(secForm.encrypt_vault),
        keychain_unlock: Boolean(secForm.keychain_unlock),
        disable_auth: disableAuth,
      });
      setAuthStatus(res.status);
      setSecForm((f) => ({ ...f, current_passphrase: '', new_passphrase: '' }));
      const mig = res.migration?.processed
        ? ` (${res.migration.action}: ${res.migration.processed} file(s))`
        : '';
      setSecBanner(
        disableAuth
          ? `App lock disabled${mig}.`
          : `Security settings updated${mig}.`,
      );
      onSaved?.();
    } catch (err) {
      setSecError(err.message);
    } finally {
      setSecBusy(false);
    }
  };

  const applyPreset = (preset) => {
    setError(null);
    setSavedBanner(null);
    setStatus(null);
    setForm((prev) => ({
      ...(prev || {}),
      preset: preset.preset,
      provider: preset.provider,
      is_cloud: Boolean(preset.is_cloud),
      base_url: preset.base_url,
      extract_model: preset.extract_model || '',
      classify_model: preset.classify_model || '',
      vision_model: preset.vision_model || '',
      embed_model: preset.embed_model || '',
      api_key: '',
      // Default to hybrid local OCR/embed when picking Anthropic (no native embeddings)
      hybrid_local_enabled: preset.provider === 'anthropic' ? true : Boolean(prev?.hybrid_local_enabled),
    }));
  };

  const payload = () => ({
    ...form,
    custom_redaction_terms: customTermsText
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean),
  });

  const runTest = async () => {
    if (!form) return;
    setTesting(true);
    setError(null);
    setSavedBanner(null);
    try {
      const res = await api.testLlmSettings(payload());
      setStatus(res);
    } catch (err) {
      setStatus(null);
      setError(err.message);
    } finally {
      setTesting(false);
    }
  };

  const save = async (e) => {
    e.preventDefault();
    if (!form) return;
    setSaving(true);
    setError(null);
    setSavedBanner(null);
    try {
      const res = await api.saveLlmSettings(payload());
      setForm({ ...res.config, api_key: res.config?.is_cloud ? '' : (res.config?.api_key || '') });
      setStatus(res.status);
      setKeyStatuses(res.key_statuses || {});
      setKeyringAvailable(Boolean(res.keyring_available));
      setSavedBanner('Model connector settings saved.');
      onSaved?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const clearKey = async (provider) => {
    setError(null);
    setSavedBanner(null);
    try {
      const res = await api.clearLlmApiKey(provider);
      setKeyStatuses(res.key_statuses || {});
      setForm((f) => ({ ...f, api_key: '' }));
      setSavedBanner(`Removed saved ${provider} key from OS Keychain.`);
      onSaved?.();
    } catch (err) {
      setError(err.message);
    }
  };

  if (!form) {
    return (
      <div className="mx-auto max-w-4xl px-8 py-10 text-[14px] text-ink/55">
        {error ? <Notice tone="error">{error}</Notice> : 'Loading model settings…'}
      </div>
    );
  }

  const localPresets = presets.filter((p) => !p.is_cloud);
  const cloudPresets = presets.filter((p) => p.is_cloud);
  const isCloud = form.provider === 'google_gemini' || form.provider === 'anthropic';
  const activePresetMeta = presets.find((p) => p.preset === form.preset);
  const discovered = status?.models_available || [];
  const localDiscovered = status?.local_status?.models_available || [];
  const keyInfo = keyStatuses[form.provider] || { configured: false, source: 'none' };
  const routing = status?.roles_routing || {};

  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <header className="mb-6">
        <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
          Settings · Model connector
        </p>
        <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">
          AI Provider &amp; Privacy Settings
        </h1>
        <p className="mt-1 text-[13px] text-ink/60">
          Run 100% locally with LM Studio or Ollama, or opt in to Google Gemini / Anthropic Claude
          with OS Keychain storage, PII redaction, and hybrid local OCR/embeddings.
        </p>
      </header>

      {error && (
        <div className="mb-4">
          <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>
        </div>
      )}

      {savedBanner && (
        <div className="mb-4">
          <Notice tone="info" onDismiss={() => setSavedBanner(null)}>{savedBanner}</Notice>
        </div>
      )}

      {authStatus && (
        <section className="mb-6 rounded-sm border border-rule bg-paper p-7">
          <div className="mb-4 flex items-start justify-between gap-4">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/45">
                Security &amp; encrypted vault
              </p>
              <h2 className="mt-0.5 text-[16px] font-medium text-ink">
                App Lock &amp; AES-256-GCM File Encryption
              </h2>
              <p className="mt-1 text-[13px] text-ink/60">
                Protect local access with a passphrase lock screen, idle auto-lock, and optional
                AES-256-GCM encryption at rest for all stored tax PDFs and receipts.
              </p>
            </div>
            <div className="flex shrink-0 gap-1.5 font-mono text-[10px] uppercase tracking-[0.1em]">
              <span
                className={`rounded-sm px-2 py-1 ${
                  authStatus.auth_enabled
                    ? 'bg-verified/15 text-verified'
                    : 'border border-rule text-ink/50'
                }`}
              >
                {authStatus.auth_enabled ? 'Lock Active' : 'Lock Off'}
              </span>
              {authStatus.vault_encryption_enabled && (
                <span className="rounded-sm bg-ink px-2 py-1 text-paper">
                  AES-256-GCM Vault
                </span>
              )}
            </div>
          </div>

          {secError && (
            <div className="mb-4">
              <Notice tone="error" onDismiss={() => setSecError(null)}>{secError}</Notice>
            </div>
          )}
          {secBanner && (
            <div className="mb-4">
              <Notice tone="info" onDismiss={() => setSecBanner(null)}>{secBanner}</Notice>
            </div>
          )}

          {!authStatus.auth_enabled ? (
            <form onSubmit={enableLock} className="space-y-3">
              <div className="grid grid-cols-3 gap-3">
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Passphrase (min 6 chars)
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={secForm.passphrase}
                    onChange={(e) => setSecForm((f) => ({ ...f, passphrase: e.target.value }))}
                    placeholder="Choose passphrase"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Confirm passphrase
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={secForm.confirm}
                    onChange={(e) => setSecForm((f) => ({ ...f, confirm: e.target.value }))}
                    placeholder="Repeat passphrase"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Idle auto-lock
                  </span>
                  <select
                    value={secForm.idle_timeout_minutes}
                    onChange={(e) => setSecForm((f) => ({ ...f, idle_timeout_minutes: Number(e.target.value) }))}
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  >
                    <option value={5}>5 minutes</option>
                    <option value={15}>15 minutes</option>
                    <option value={30}>30 minutes</option>
                    <option value={60}>60 minutes</option>
                    <option value={0}>Never</option>
                  </select>
                </label>
              </div>

              <div className="flex flex-wrap gap-6 pt-1">
                <label className="flex cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    checked={Boolean(secForm.encrypt_vault)}
                    onChange={(e) => setSecForm((f) => ({ ...f, encrypt_vault: e.target.checked }))}
                    className="h-4 w-4 accent-ledger"
                  />
                  <span className="text-[13px] text-ink">
                    Encrypt stored PDFs &amp; receipts at rest (AES-256-GCM)
                  </span>
                </label>
                {authStatus.keyring_available && (
                  <label className="flex cursor-pointer items-center gap-2">
                    <input
                      type="checkbox"
                      checked={Boolean(secForm.keychain_unlock)}
                      onChange={(e) => setSecForm((f) => ({ ...f, keychain_unlock: e.target.checked }))}
                      className="h-4 w-4 accent-ledger"
                    />
                    <span className="text-[13px] text-ink">Allow OS Keychain quick-unlock</span>
                  </label>
                )}
              </div>

              <div className="flex justify-end pt-2">
                <Button type="submit" disabled={secBusy}>
                  {secBusy ? 'Enabling…' : 'Enable app lock'}
                </Button>
              </div>
            </form>
          ) : (
            <form onSubmit={(e) => updateLock(e, false)} className="space-y-3">
              <div className="grid grid-cols-3 gap-3">
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Current passphrase (required)
                  </span>
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={secForm.current_passphrase}
                    onChange={(e) => setSecForm((f) => ({ ...f, current_passphrase: e.target.value }))}
                    placeholder="Current passphrase"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    New passphrase (optional)
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={secForm.new_passphrase}
                    onChange={(e) => setSecForm((f) => ({ ...f, new_passphrase: e.target.value }))}
                    placeholder="Leave blank to keep current"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Idle auto-lock
                  </span>
                  <select
                    value={secForm.idle_timeout_minutes}
                    onChange={(e) => setSecForm((f) => ({ ...f, idle_timeout_minutes: Number(e.target.value) }))}
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  >
                    <option value={5}>5 minutes</option>
                    <option value={15}>15 minutes</option>
                    <option value={30}>30 minutes</option>
                    <option value={60}>60 minutes</option>
                    <option value={0}>Never</option>
                  </select>
                </label>
              </div>

              <div className="flex flex-wrap gap-6 pt-1">
                <label className="flex cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    checked={Boolean(secForm.encrypt_vault)}
                    onChange={(e) => setSecForm((f) => ({ ...f, encrypt_vault: e.target.checked }))}
                    className="h-4 w-4 accent-ledger"
                  />
                  <span className="text-[13px] text-ink">
                    Encrypt stored PDFs &amp; receipts at rest (AES-256-GCM)
                  </span>
                </label>
                {authStatus.keyring_available && (
                  <label className="flex cursor-pointer items-center gap-2">
                    <input
                      type="checkbox"
                      checked={Boolean(secForm.keychain_unlock)}
                      onChange={(e) => setSecForm((f) => ({ ...f, keychain_unlock: e.target.checked }))}
                      className="h-4 w-4 accent-ledger"
                    />
                    <span className="text-[13px] text-ink">Allow OS Keychain quick-unlock</span>
                  </label>
                )}
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <Button
                  type="button"
                  variant="danger"
                  disabled={secBusy}
                  onClick={(e) => updateLock(e, true)}
                >
                  Disable lock &amp; decrypt vault
                </Button>
                <Button type="submit" disabled={secBusy}>
                  {secBusy ? 'Updating…' : 'Update security'}
                </Button>
              </div>
            </form>
          )}
        </section>
      )}

      <form onSubmit={save} className="space-y-6 rounded-sm border border-rule bg-paper p-7">
        <Section
          n={1}
          title="Model provider"
          description="Local servers never leave your computer. Cloud providers are opt-in and pinned to official HTTPS endpoints."
        >
          <div>
            <p className="mb-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
              Local open-model servers (on-device only)
            </p>
            <div className="flex flex-wrap gap-1.5">
              {localPresets.map((p) => (
                <button
                  type="button"
                  key={p.preset}
                  onClick={() => applyPreset(p)}
                  className={`rounded-sm px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] transition-colors ${
                    form.preset === p.preset
                      ? 'bg-ink text-paper'
                      : 'border border-rule text-ink/70 hover:text-ink'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <p className="mb-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-amber">
              Cloud API providers (opt-in · sends text over HTTPS)
            </p>
            <div className="flex flex-wrap gap-1.5">
              {cloudPresets.map((p) => (
                <button
                  type="button"
                  key={p.preset}
                  onClick={() => applyPreset(p)}
                  className={`rounded-sm px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] transition-colors ${
                    form.preset === p.preset
                      ? 'bg-amber text-ink font-medium'
                      : 'border border-amber/40 text-ink/75 hover:border-amber'
                  }`}
                >
                  {p.label} · Cloud
                </button>
              ))}
            </div>
          </div>

          {activePresetMeta?.notes && (
            <p className="text-[12px] text-ink/60">{activePresetMeta.notes}</p>
          )}
        </Section>

        <Section
          n={2}
          title={isCloud ? 'Cloud credentials & opt-in consent' : 'Local server connection'}
          description={
            isCloud
              ? 'API keys are stored in your OS credential store (Windows Credential Manager / macOS Keychain) or read from environment variables — never stored in app.db.'
              : 'Local endpoints are strictly restricted to 127.0.0.1, localhost, or [::1].'
          }
        >
          {isCloud ? (
            <>
              <div className="rounded-sm border border-rule bg-canvas/60 px-3.5 py-2.5 text-[12px]">
                <span className="font-mono uppercase tracking-[0.08em] text-ink/50">Endpoint: </span>
                <span className="font-mono text-ink">{form.base_url}</span>
                <span className="ml-3 font-mono text-ink/55">
                  {keyInfo.configured
                    ? `Key active (${keyInfo.source === 'keyring' ? 'OS Keychain' : `env ${keyInfo.env_var}`})`
                    : `No key set (enter below or set ${keyInfo.env_var})`}
                </span>
              </div>

              <div className="flex items-end gap-2">
                <label className="block flex-1">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    {form.provider === 'google_gemini' ? 'Google Gemini API key' : 'Anthropic API key'}{' '}
                    (saved to OS Keychain)
                  </span>
                  <input
                    type="password"
                    autoComplete="off"
                    value={form.api_key}
                    onChange={(e) => setForm((f) => ({ ...f, api_key: e.target.value }))}
                    placeholder={
                      keyInfo.configured
                        ? 'Leave blank to keep existing key, or paste a new key to replace'
                        : `Paste API key (or set ${keyInfo.env_var})`
                    }
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                {keyInfo.source === 'keyring' && (
                  <Button type="button" variant="danger" onClick={() => clearKey(form.provider)}>
                    Remove key
                  </Button>
                )}
              </div>

              {!keyringAvailable && (
                <Notice tone="warn" title="OS Keychain unavailable">
                  Install <code className="font-mono text-[12px]">keyring</code> or set{' '}
                  <code className="font-mono text-[12px]">{keyInfo.env_var}</code> in your
                  environment. Tax Document Hub will not save cloud API keys in plain text inside SQLite.
                </Notice>
              )}

              <label className="flex cursor-pointer items-start gap-2.5 rounded-sm border border-amber/40 bg-amber/[0.06] p-3">
                <input
                  type="checkbox"
                  checked={Boolean(form.cloud_consent_accepted)}
                  onChange={(e) => setForm((f) => ({ ...f, cloud_consent_accepted: e.target.checked }))}
                  className="mt-0.5 h-4 w-4 accent-ledger"
                />
                <span className="text-[13px] leading-snug text-ink">
                  I understand that enabling <strong>{activePresetMeta?.label || form.provider}</strong>{' '}
                  sends document text to an external API over HTTPS (Google Gemini uses{' '}
                  <code className="font-mono text-[11px]">store=False</code>). Pre-send PII redaction
                  and hybrid local OCR/embeddings can be configured below.
                </span>
              </label>
            </>
          ) : (
            <div className="grid grid-cols-3 gap-3">
              <label className="col-span-2 block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Server URL (localhost / 127.0.0.1 / [::1] only)
                </span>
                <input
                  value={form.base_url}
                  onChange={(e) => setForm((f) => ({ ...f, base_url: e.target.value }))}
                  placeholder="http://127.0.0.1:1234/v1"
                  className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[13px] text-ink outline-none focus:border-ledger"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  API protocol
                </span>
                <select
                  value={form.provider}
                  onChange={(e) => setForm((f) => ({ ...f, provider: e.target.value }))}
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                >
                  <option value="openai_compatible">OpenAI-compatible (/v1)</option>
                  <option value="ollama">Ollama native (/api)</option>
                </select>
              </label>
            </div>
          )}

          <div className="flex items-center justify-between gap-3 rounded-sm border border-rule bg-canvas/60 px-3.5 py-2.5">
            <div className="min-w-0 text-[12px]">
              {status ? (
                status.reachable ? (
                  <p className="text-verified">
                    Connected to <span className="font-mono">{status.base_url}</span> ·{' '}
                    {discovered.length} model{discovered.length === 1 ? '' : 's'} available
                  </p>
                ) : (
                  <p className="text-amber">
                    Not reachable at <span className="font-mono">{status.base_url}</span>
                    {status.error ? ` (${status.error})` : ''}
                  </p>
                )
              ) : (
                <p className="text-ink/55">Test connection to verify credentials and discover models.</p>
              )}
            </div>
            <Button type="button" variant="quiet" onClick={runTest} disabled={testing}>
              {testing ? 'Testing…' : 'Test & fetch models'}
            </Button>
          </div>
        </Section>

        <Section
          n={3}
          title="Models & hybrid routing"
          description="Assign models per role, or keep scanned images (OCR) and semantic search embeddings on your local machine."
        >
          <datalist id="taxhub-settings-models">
            {discovered.map((m) => <option key={m} value={m} />)}
          </datalist>
          <datalist id="taxhub-local-fallback-models">
            {localDiscovered.map((m) => <option key={m} value={m} />)}
          </datalist>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Extraction model
              </span>
              <input
                list="taxhub-settings-models"
                value={form.extract_model || ''}
                onChange={(e) => setForm((f) => ({ ...f, extract_model: e.target.value }))}
                placeholder={form.provider === 'openai_compatible' ? 'Auto (active loaded model)' : 'Model ID'}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Classification model (optional)
              </span>
              <input
                list="taxhub-settings-models"
                value={form.classify_model || ''}
                onChange={(e) => setForm((f) => ({ ...f, classify_model: e.target.value }))}
                placeholder="Same as extraction model"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Vision / OCR model {isCloud && form.hybrid_local_enabled && form.hybrid_local_vision ? '(overridden by local hybrid)' : '(optional)'}
              </span>
              <input
                list="taxhub-settings-models"
                value={form.vision_model || ''}
                disabled={isCloud && form.hybrid_local_enabled && form.hybrid_local_vision}
                onChange={(e) => setForm((f) => ({ ...f, vision_model: e.target.value }))}
                placeholder="Same as extraction model"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger disabled:opacity-50"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Embedding model {isCloud && form.hybrid_local_enabled && form.hybrid_local_embed ? '(overridden by local hybrid)' : '(optional)'}
              </span>
              <input
                list="taxhub-settings-models"
                value={form.embed_model || ''}
                disabled={
                  form.provider === 'anthropic'
                  || (isCloud && form.hybrid_local_enabled && form.hybrid_local_embed)
                }
                onChange={(e) => setForm((f) => ({ ...f, embed_model: e.target.value }))}
                placeholder={form.provider === 'anthropic' ? 'Use hybrid local embeddings below' : 'Leave blank to disable search'}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger disabled:opacity-50"
              />
            </label>
          </div>

          {isCloud && (
            <div className="rounded-sm border border-rule bg-canvas/50 p-4 space-y-3">
              <label className="flex cursor-pointer items-center gap-2.5">
                <input
                  type="checkbox"
                  checked={Boolean(form.hybrid_local_enabled)}
                  onChange={(e) => setForm((f) => ({ ...f, hybrid_local_enabled: e.target.checked }))}
                  className="h-4 w-4 accent-ledger"
                />
                <span className="text-[14px] font-medium text-ink">
                  Hybrid mode: keep Vision OCR and/or Embeddings on my local machine
                </span>
              </label>
              <p className="text-[12px] text-ink/60">
                Recommended for privacy: scanned images cannot be text-redacted, so keeping OCR local
                ensures raw page scans never leave your computer while cloud models only receive
                redacted text.
              </p>

              {form.hybrid_local_enabled && (
                <div className="space-y-3 border-t border-rule pt-3">
                  <div className="flex flex-wrap gap-6">
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={Boolean(form.hybrid_local_vision)}
                        onChange={(e) => setForm((f) => ({ ...f, hybrid_local_vision: e.target.checked }))}
                        className="h-4 w-4 accent-ledger"
                      />
                      <span className="text-[13px] text-ink">Keep Vision / OCR local</span>
                    </label>
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={Boolean(form.hybrid_local_embed)}
                        onChange={(e) => setForm((f) => ({ ...f, hybrid_local_embed: e.target.checked }))}
                        className="h-4 w-4 accent-ledger"
                      />
                      <span className="text-[13px] text-ink">Keep Embeddings local</span>
                    </label>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {LOCAL_FALLBACK_PRESETS.map(([presetId, label, prov, url]) => (
                      <button
                        type="button"
                        key={presetId}
                        onClick={() => setForm((f) => ({
                          ...f,
                          local_fallback_preset: presetId,
                          local_fallback_provider: prov,
                          local_fallback_base_url: url,
                        }))}
                        className={`rounded-sm px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] ${
                          form.local_fallback_preset === presetId
                            ? 'bg-ink text-paper'
                            : 'border border-rule text-ink/65 hover:text-ink'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  <div className="grid grid-cols-3 gap-3">
                    <label className="block">
                      <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                        Local fallback URL
                      </span>
                      <input
                        value={form.local_fallback_base_url || ''}
                        onChange={(e) => setForm((f) => ({ ...f, local_fallback_base_url: e.target.value }))}
                        className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                      />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                        Local Vision model
                      </span>
                      <input
                        list="taxhub-local-fallback-models"
                        value={form.local_fallback_vision_model || ''}
                        onChange={(e) => setForm((f) => ({ ...f, local_fallback_vision_model: e.target.value }))}
                        placeholder="Auto (loaded model)"
                        className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                      />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                        Local Embed model
                      </span>
                      <input
                        list="taxhub-local-fallback-models"
                        value={form.local_fallback_embed_model || ''}
                        onChange={(e) => setForm((f) => ({ ...f, local_fallback_embed_model: e.target.value }))}
                        placeholder="e.g. nomic-embed-text"
                        className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                      />
                    </label>
                  </div>

                  {status?.local_status && (
                    <p className={`text-[12px] ${status.local_status.reachable ? 'text-verified' : 'text-amber'}`}>
                      Local hybrid server ({status.local_status.base_url}):{' '}
                      {status.local_status.reachable
                        ? `Connected (${localDiscovered.length} model(s))`
                        : `Offline${status.local_status.error ? ` — ${status.local_status.error}` : ''}`}
                    </p>
                  )}
                </div>
              )}
            </div>
          )}
        </Section>

        {isCloud && (
          <Section
            n={4}
            title="Cloud PII redaction shield"
            description="Scrubs sensitive identifiers in memory before sending document text to a cloud API."
          >
            <label className="flex cursor-pointer items-center gap-2.5">
              <input
                type="checkbox"
                checked={Boolean(form.redact_pii_for_cloud)}
                onChange={(e) => setForm((f) => ({ ...f, redact_pii_for_cloud: e.target.checked }))}
                className="h-4 w-4 accent-ledger"
              />
              <span className="text-[14px] text-ink">
                Redact SSNs, IRS IP PINs, and bank routing/account numbers before cloud calls (recommended)
              </span>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Additional terms to redact (comma separated, stored locally only)
              </span>
              <input
                value={customTermsText}
                onChange={(e) => setCustomTermsText(e.target.value)}
                placeholder="e.g. taxpayer name, street address"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[13px] text-ink outline-none focus:border-ledger"
              />
            </label>
          </Section>
        )}

        <div className="flex justify-end border-t border-rule pt-4">
          <Button type="submit" disabled={saving}>
            {saving ? 'Saving…' : 'Save model settings'}
          </Button>
        </div>
      </form>

      <section className="mt-8 rounded-sm border border-rule bg-paper p-6">
        <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
          Where models help in Tax Document Hub
        </h2>
        <p className="mt-1 text-[13px] text-ink/60">
          Models only assist with reading, classifying, and suggesting. Tax validation, crypto cost
          basis, carryforwards, MACRS depreciation, IRS cross-checks, and PDF export run 100% on
          deterministic local code.
        </p>

        <div className="mt-4 overflow-hidden rounded-sm border border-rule">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                <th className="px-4 py-2.5">Step</th>
                <th className="w-44 px-3 py-2.5">Active route</th>
                <th className="px-3 py-2.5">What it does</th>
              </tr>
            </thead>
            <tbody>
              {usageSteps.map((s) => {
                const route = routing[s.role];
                return (
                  <tr key={s.step} className="border-b border-rule/60 last:border-0">
                    <td className="px-4 py-2.5 font-medium text-ink">{s.step}</td>
                    <td className="px-3 py-2.5 font-mono text-[11px]">
                      {route ? (
                        <span className={route.is_cloud ? 'text-amber' : 'text-verified'}>
                          {route.is_cloud ? 'CLOUD' : 'LOCAL'} · {route.label}
                          {route.model ? ` (${route.model})` : ''}
                        </span>
                      ) : (
                        <span className="text-ink/45">{s.role}</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-ink/70">{s.description}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-8 rounded-sm border border-rule bg-paper p-6">
        <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
          Country Tax Rules Registry (Phase 1: USA &amp; India)
        </h2>
        <p className="mt-1 text-[13px] text-ink/60">
          Deterministic tax rule modules installed locally under{' '}
          <code className="font-mono text-[12px]">python/tax_rules/</code>. Select your active
          jurisdiction per tax year in Profile Setup.
        </p>

        <div className="mt-4 overflow-hidden rounded-sm border border-rule">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                <th className="px-4 py-2.5">Country</th>
                <th className="px-3 py-2.5">Fiscal Year</th>
                <th className="px-3 py-2.5">Currency</th>
                <th className="px-3 py-2.5">Supported Regimes</th>
              </tr>
            </thead>
            <tbody>
              {countries.map((c) => (
                <tr key={c.code} className="border-b border-rule/60 last:border-0">
                  <td className="px-4 py-2.5 font-medium text-ink">
                    {c.name} ({c.code})
                  </td>
                  <td className="px-3 py-2.5 font-mono text-[12px] text-ink/70">
                    {c.fiscal_year_start_month === 4 ? 'Apr 1 – Mar 31' : 'Jan 1 – Dec 31'}
                  </td>
                  <td className="px-3 py-2.5 font-mono text-[12px] text-ink/70">
                    {c.currency_symbol} {c.currency_code}
                  </td>
                  <td className="px-3 py-2.5 text-ink/70">
                    {(c.tax_regimes || []).map((r) => r.label).join('; ')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <MCPIntegrationsPanel year={year} onImported={() => onSaved?.()} />
    </div>
  );
}
