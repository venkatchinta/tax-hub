import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from './Primitives';

const BLANK_CONNECTOR = {
  id: '',
  name: '',
  transport: 'stdio',
  command: '',
  argsText: '',
  cwd: '',
  envKeysText: '',
  url: 'http://127.0.0.1:8765/mcp',
  allow_remote: false,
  remote_consent_accepted: false,
  source_label: '',
  country_code: 'US',
  catalog_id: '',
  notes: '',
  secretValue: '',
};

function parseArgs(raw) {
  const trimmed = (raw || '').trim();
  if (!trimmed) return [];
  if (trimmed.startsWith('[')) {
    try {
      const parsed = JSON.parse(trimmed);
      if (Array.isArray(parsed)) return parsed.map(String);
    } catch (_) {
      // fall through to shell-like splitting
    }
  }
  const tokens = [];
  const regex = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let match;
  while ((match = regex.exec(trimmed)) !== null) {
    tokens.push(match[1] ?? match[2] ?? match[3]);
  }
  return tokens;
}

export default function MCPIntegrationsPanel({ year, compact = false, onImported, onOpenSettings }) {
  const targetYear = year || new Date().getFullYear();
  const [tab, setTab] = useState('connected');
  const [connectors, setConnectors] = useState([]);
  const [catalog, setCatalog] = useState([]);
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [form, setForm] = useState(BLANK_CONNECTOR);
  const [probeResults, setProbeResults] = useState({});
  const [preview, setPreview] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);

  const load = useCallback(async () => {
    try {
      const [cRes, mRes] = await Promise.all([
        api.mcpConnectors(),
        compact ? Promise.resolve({ catalog: [] }) : api.mcpCatalog(),
      ]);
      setConnectors(cRes?.connectors || []);
      if (!compact) setCatalog(mRes?.catalog || []);
    } catch (err) {
      setError(err.message);
    }
  }, [compact]);

  useEffect(() => { load(); }, [load]);

  const useTemplate = (entry) => {
    const cfg = entry.default_config || {};
    setForm({
      id: cfg.id || '',
      name: cfg.name || entry.name,
      transport: cfg.transport || entry.transport || 'stdio',
      command: cfg.command || '',
      argsText: (cfg.args || []).map((a) => (String(a).includes(' ') ? `"${a}"` : String(a))).join(' '),
      cwd: cfg.cwd || '',
      envKeysText: (cfg.env_keys || []).join(', '),
      url: cfg.url || 'http://127.0.0.1:8765/mcp',
      allow_remote: Boolean(cfg.allow_remote),
      remote_consent_accepted: Boolean(cfg.remote_consent_accepted),
      source_label: cfg.source_label || entry.name,
      country_code: cfg.country_code || 'US',
      catalog_id: cfg.catalog_id || entry.id,
      notes: cfg.notes || '',
      secretValue: '',
    });
    setTab('form');
    setError(null);
  };

  const saveConnector = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setBanner(null);
    try {
      const envKeys = form.envKeysText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const secrets = {};
      if (form.secretValue.trim()) {
        const keyName = envKeys[0] || (form.transport === 'http' ? 'AUTH_TOKEN' : '');
        if (keyName) secrets[keyName] = form.secretValue.trim();
      }
      await api.saveMcpConnector({
        id: form.id,
        name: form.name,
        transport: form.transport,
        command: form.command,
        args: parseArgs(form.argsText),
        cwd: form.cwd || null,
        env_keys: envKeys,
        url: form.url,
        allow_remote: form.allow_remote,
        remote_consent_accepted: form.remote_consent_accepted,
        source_label: form.source_label || form.name,
        country_code: form.country_code || 'US',
        catalog_id: form.catalog_id || null,
        notes: form.notes,
        secrets,
      });
      setForm(BLANK_CONNECTOR);
      setBanner(`Saved MCP connector "${form.name}".`);
      setTab('connected');
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const testConnector = async (id) => {
    setBusyId(id);
    setError(null);
    try {
      const res = await api.testMcpConnector(id);
      setProbeResults((prev) => ({ ...prev, [id]: res }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const previewConnectorYtd = async (id) => {
    setBusyId(id);
    setError(null);
    setBanner(null);
    try {
      const res = await api.previewMcpYtd(id, { tax_year: targetYear });
      setPreview(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const confirmImport = async () => {
    if (!preview?.preview_snapshot) return;
    setBusyId(preview.connector_id);
    setError(null);
    setBanner(null);
    try {
      const res = await api.commitMcpYtd(targetYear, preview.preview_snapshot);
      setBanner(
        `Imported MCP YTD snapshot (${res.snapshot?.month}) for "${res.snapshot?.source_label}" into ${targetYear} Forecast.`
      );
      setPreview(null);
      onImported?.(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const removeConnector = async (id) => {
    setBusyId(id);
    setError(null);
    try {
      await api.deleteMcpConnector(id);
      if (preview?.connector_id === id) setPreview(null);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const filteredCatalog = catalog.filter(
    (entry) => categoryFilter === 'all' || entry.category === categoryFilter
  );

  const previewBlock = preview && (
    <div className="mt-4 rounded-sm border border-ledger/40 bg-ledger/5 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ledger">
            Preview Only — Nothing saved to SQLite yet
          </p>
          <p className="mt-0.5 text-[14px] font-medium text-ink">
            {preview.connector_name} · {preview.preview_snapshot?.month} ({preview.preview_snapshot?.country_code})
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="quiet" onClick={() => setPreview(null)}>
            Cancel
          </Button>
          <Button onClick={confirmImport} disabled={busyId === preview.connector_id}>
            Confirm &amp; Import into {targetYear} Forecast
          </Button>
        </div>
      </div>

      <div className="mt-3 grid gap-2 font-mono text-[12px] sm:grid-cols-4">
        <div className="rounded-sm border border-rule bg-paper px-3 py-2">
          <span className="block text-[10px] text-ink/50">ST Realized P&amp;L</span>
          <span className="text-ink">${Number(preview.preview_snapshot?.st_gain_loss_ytd || 0).toFixed(2)}</span>
        </div>
        <div className="rounded-sm border border-rule bg-paper px-3 py-2">
          <span className="block text-[10px] text-ink/50">LT Realized P&amp;L</span>
          <span className="text-ink">${Number(preview.preview_snapshot?.lt_gain_loss_ytd || 0).toFixed(2)}</span>
        </div>
        <div className="rounded-sm border border-rule bg-paper px-3 py-2">
          <span className="block text-[10px] text-ink/50">Dividends YTD</span>
          <span className="text-ink">${Number(preview.preview_snapshot?.ordinary_dividends_ytd || 0).toFixed(2)}</span>
        </div>
        <div className="rounded-sm border border-rule bg-paper px-3 py-2">
          <span className="block text-[10px] text-ink/50">Interest YTD</span>
          <span className="text-ink">${Number(preview.preview_snapshot?.interest_ytd || 0).toFixed(2)}</span>
        </div>
      </div>

      {(preview.warnings || []).length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-[12px] text-amber">
          {preview.warnings.map((w, idx) => (
            <li key={idx}>{w}</li>
          ))}
        </ul>
      )}
    </div>
  );

  if (compact) {
    return (
      <section className="rounded-sm border border-rule bg-paper p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
              MCP Brokerage &amp; Financial Sync (Preview Before Import)
            </h2>
            <p className="mt-0.5 text-[12px] text-ink/60">
              Fetch read-only YTD P&amp;L, dividends, and interest from local MCP connectors before committing.
            </p>
          </div>
          {onOpenSettings && (
            <Button variant="quiet" onClick={onOpenSettings}>
              Manage MCP Connectors
            </Button>
          )}
        </div>

        {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
        {banner && <div className="mt-3"><Notice tone="info" onDismiss={() => setBanner(null)}>{banner}</Notice></div>}

        {connectors.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink/55">
            No MCP connectors configured yet. Open Settings to add the built-in Local Broker YTD
            template or browse the curated MCP Marketplace.
          </p>
        ) : (
          <div className="mt-3 space-y-2">
            {connectors.map((c) => (
              <div
                key={c.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-rule px-3 py-2 text-[12px]"
              >
                <div>
                  <span className="font-medium text-ink">{c.name}</span>
                  <span className="ml-2 font-mono text-[10px] uppercase text-ink/50">
                    {c.transport} · {c.allow_remote ? 'remote' : 'local'}
                  </span>
                </div>
                <div className="flex gap-2">
                  <Button
                    variant="quiet"
                    onClick={() => previewConnectorYtd(c.id)}
                    disabled={busyId === c.id}
                  >
                    {busyId === c.id ? 'Fetching…' : `Preview ${targetYear} YTD`}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
        {previewBlock}
      </section>
    );
  }

  return (
    <section className="mt-8 rounded-sm border border-rule bg-paper p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
            MCP Integrations &amp; Curated Marketplace
          </h2>
          <p className="mt-1 text-[13px] text-ink/60">
            Connect local <code className="font-mono text-[12px]">stdio</code> or loopback HTTP MCP
            servers for read-only brokerage YTD P&amp;L, statement collection, or accounting ledgers.
            Data is always previewed before importing into SQLite.
          </p>
        </div>

        <div className="flex gap-1">
          {[
            ['connected', `Connected (${connectors.length})`],
            ['marketplace', `Curated Marketplace (${catalog.length})`],
            ['form', 'Add Connector'],
          ].map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={`rounded-sm px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.08em] ${
                tab === key ? 'bg-ink text-paper' : 'border border-rule text-ink/65 hover:text-ink'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="mt-4">
          <Notice tone="error" title="MCP integration error">{error}</Notice>
        </div>
      )}
      {banner && (
        <div className="mt-4">
          <Notice tone="info" onDismiss={() => setBanner(null)}>{banner}</Notice>
        </div>
      )}

      {tab === 'connected' && (
        <div className="mt-5 space-y-3">
          {connectors.length === 0 ? (
            <Empty title="No MCP connectors configured yet">
              Browse the Curated Marketplace tab to add the built-in Local Broker YTD starter
              server or explore tax-helpful connectors.
            </Empty>
          ) : (
            connectors.map((c) => {
              const probe = probeResults[c.id];
              return (
                <div key={c.id} className="rounded-sm border border-rule p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[14px] font-medium text-ink">{c.name}</span>
                        <span className="rounded-sm border border-rule px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink/65">
                          {c.transport}
                        </span>
                        <span
                          className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase ${
                            c.allow_remote
                              ? 'border-amber/40 bg-amber/10 text-amber'
                              : 'border-verified/30 bg-verified/10 text-verified'
                          }`}
                        >
                          {c.allow_remote ? 'REMOTE HTTPS OPT-IN' : 'LOCAL ONLY'}
                        </span>
                      </div>
                      <p className="mt-1 font-mono text-[11px] text-ink/60">
                        {c.transport === 'stdio'
                          ? `${c.command} ${(c.args || []).join(' ')}`
                          : c.url}
                      </p>
                      {c.notes && <p className="mt-1 text-[12px] text-ink/55">{c.notes}</p>}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="quiet"
                        onClick={() => testConnector(c.id)}
                        disabled={busyId === c.id}
                      >
                        {busyId === c.id ? 'Testing…' : 'Test & Discover'}
                      </Button>
                      <Button
                        variant="quiet"
                        onClick={() => previewConnectorYtd(c.id)}
                        disabled={busyId === c.id}
                      >
                        Preview YTD ({targetYear})
                      </Button>
                      <Button
                        variant="danger"
                        onClick={() => removeConnector(c.id)}
                        disabled={busyId === c.id}
                      >
                        Delete
                      </Button>
                    </div>
                  </div>

                  {probe && (
                    <div className="mt-3 border-t border-rule pt-2.5 text-[12px]">
                      {probe.reachable ? (
                        <p className="text-verified">
                          Connected ({probe.server_info?.name || 'MCP server'}) · Tools:{' '}
                          <span className="font-mono">
                            {(probe.tools || []).map((t) => t.name).join(', ') || 'none'}
                          </span>
                          {probe.supports_ytd_contract && ' · YTD Contract ✓'}
                        </p>
                      ) : (
                        <p className="text-danger">Offline: {probe.error}</p>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
          {previewBlock}
        </div>
      )}

      {tab === 'marketplace' && (
        <div className="mt-5 space-y-4">
          <div className="flex flex-wrap gap-2">
            {[
              ['all', 'All'],
              ['brokerage_ytd', 'Brokerage & YTD'],
              ['documents_storage', 'Documents & Email'],
              ['accounting_spreadsheets', 'Accounting & Sheets'],
            ].map(([cat, lbl]) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategoryFilter(cat)}
                className={`rounded-sm border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.1em] ${
                  categoryFilter === cat
                    ? 'border-ink bg-ink text-paper'
                    : 'border-rule text-ink/65 hover:text-ink'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {filteredCatalog.map((entry) => (
              <div key={entry.id} className="flex flex-col justify-between rounded-sm border border-rule p-4">
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[14px] font-medium text-ink">{entry.name}</span>
                    <span
                      className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase ${
                        entry.privacy_tier === 'cloud_opt_in'
                          ? 'border-amber/40 bg-amber/10 text-amber'
                          : 'border-verified/30 bg-verified/10 text-verified'
                      }`}
                    >
                      {entry.privacy_tier === 'cloud_opt_in' ? 'CLOUD OPT-IN' : 'LOCAL ONLY'}
                    </span>
                  </div>
                  {entry.marketplace_id && (
                    <p className="mt-1 font-mono text-[10px] text-ink/50">
                      Marketplace ID: {entry.marketplace_id}
                    </p>
                  )}
                  <p className="mt-2 text-[12px] leading-relaxed text-ink/70">{entry.description}</p>
                  <ul className="mt-2 list-disc pl-4 text-[11px] text-ink/55">
                    {(entry.tax_use_cases || []).map((u) => (
                      <li key={u}>{u}</li>
                    ))}
                  </ul>
                </div>

                <div className="mt-3 flex items-center justify-between border-t border-rule/60 pt-3">
                  <span className="font-mono text-[10px] uppercase text-ink/50">
                    {entry.transport}
                    {(entry.standard_tools_supported || []).length > 0 ? ' · YTD P&L contract' : ''}
                  </span>
                  <Button variant="quiet" onClick={() => useTemplate(entry)}>
                    Use template
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'form' && (
        <form onSubmit={saveConnector} className="mt-5 space-y-3 rounded-sm border border-rule p-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">Connector name</span>
              <input
                required
                value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                placeholder="Local Broker YTD"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 text-[13px] text-ink"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">Transport</span>
              <select
                value={form.transport}
                onChange={(e) => setForm((f) => ({ ...f, transport: e.target.value }))}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 text-[13px] text-ink"
              >
                <option value="stdio">Local stdio command</option>
                <option value="http">HTTP / SSE endpoint</option>
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">Snapshot source label</span>
              <input
                value={form.source_label}
                onChange={(e) => setForm((f) => ({ ...f, source_label: e.target.value }))}
                placeholder="Robinhood MCP"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 text-[13px] text-ink"
              />
            </label>
          </div>

          {form.transport === 'stdio' ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">Command</span>
                <input
                  required
                  value={form.command}
                  onChange={(e) => setForm((f) => ({ ...f, command: e.target.value }))}
                  placeholder="python or npx"
                  className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 font-mono text-[12px] text-ink"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">Arguments</span>
                <input
                  value={form.argsText}
                  onChange={(e) => setForm((f) => ({ ...f, argsText: e.target.value }))}
                  placeholder="scripts/mcp_broker_template.py --demo"
                  className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 font-mono text-[12px] text-ink"
                />
              </label>
            </div>
          ) : (
            <div className="space-y-2.5">
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Server URL (loopback required by default)
                </span>
                <input
                  required
                  value={form.url}
                  onChange={(e) => setForm((f) => ({ ...f, url: e.target.value }))}
                  placeholder="http://127.0.0.1:8765/mcp"
                  className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 font-mono text-[12px] text-ink"
                />
              </label>
              <label className="flex cursor-pointer items-center gap-2 text-[12px] text-ink">
                <input
                  type="checkbox"
                  checked={Boolean(form.allow_remote && form.remote_consent_accepted)}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      allow_remote: e.target.checked,
                      remote_consent_accepted: e.target.checked,
                    }))
                  }
                  className="h-3.5 w-3.5 accent-ledger"
                />
                <span>Opt in to remote HTTPS MCP endpoint (non-localhost blocked otherwise)</span>
              </label>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Secret env / token key name (optional)
              </span>
              <input
                value={form.envKeysText}
                onChange={(e) => setForm((f) => ({ ...f, envKeysText: e.target.value }))}
                placeholder={form.transport === 'http' ? 'AUTH_TOKEN' : 'API_TOKEN'}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 font-mono text-[12px] text-ink"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Secret value (saved to OS Keychain only, never app.db)
              </span>
              <input
                type="password"
                value={form.secretValue}
                onChange={(e) => setForm((f) => ({ ...f, secretValue: e.target.value }))}
                placeholder="Optional"
                className="w-full rounded-sm border border-rule bg-paper px-3 py-1.5 font-mono text-[12px] text-ink"
              />
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="quiet" type="button" onClick={() => setTab('connected')}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? 'Saving…' : 'Save MCP connector'}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
