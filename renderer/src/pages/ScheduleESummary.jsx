import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const money = (n) =>
  (n ?? 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

const ASSET_KINDS = [
  ['residential_rental', 'U.S. residential rental (27.5 yr)'],
  ['foreign_residential_rental', 'Foreign residential rental (30 yr ADS)'],
  ['improvement', 'Capital improvement (27.5 yr)'],
  ['appliance_5yr', 'Appliance / equipment (5 yr)'],
  ['land_improvement_15yr', 'Land improvement (15 yr)'],
];

const BLANK_ASSET = {
  property_label: '',
  description: '',
  asset_kind: 'residential_rental',
  placed_in_service: '',
  cost_basis: '',
  prior_depreciation: '',
};

export default function ScheduleESummary({ year, onBack }) {
  const [properties, setProperties] = useState([]);
  const [propertyId, setPropertyId] = useState(null);
  const [summary, setSummary] = useState(null);
  const [improvements, setImprovements] = useState([]);
  const [depreciation, setDepreciation] = useState({ assets: [], total_current_year: 0, total_remaining_basis: 0 });
  const [assetForm, setAssetForm] = useState(BLANK_ASSET);
  const [receipts, setReceipts] = useState([]);
  const [rules, setRules] = useState([]);
  const [tab, setTab] = useState('summary');
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);
  const [busy, setBusy] = useState(false);
  const receiptRef = useRef(null);

  const load = useCallback(async () => {
    const [s, ci, dep, r, ru] = await Promise.all([
      api.scheduleE(year, propertyId),
      api.capitalImprovements(year, propertyId),
      api.depreciation(year, propertyId),
      api.receipts(year),
      api.rules(year),
    ]);
    setSummary(s);
    setImprovements(ci.improvements);
    setDepreciation(dep);
    setReceipts(r.receipts);
    setRules(ru.rules);
  }, [year, propertyId]);

  useEffect(() => {
    api.properties(year).then((r) => setProperties(r.properties));
  }, [year]);

  useEffect(() => { load(); }, [load]);

  const uploadReceipt = async (file) => {
    setBusy(true);
    setError(null);
    try {
      await api.uploadReceipt(year, file, propertyId);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const linkReceipt = async (receiptId) => {
    try {
      const { matches } = await api.receiptMatches(receiptId);
      if (!matches.length) {
        setError('No transaction matches this receipt amount within five days.');
        return;
      }
      await api.linkReceipt(receiptId, matches[0].id);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const addAsset = async (e) => {
    e.preventDefault();
    const selectedProp = properties.find((p) => p.id === propertyId);
    const propLabel = assetForm.property_label.trim() || selectedProp?.label || properties[0]?.label || '';
    if (!propLabel || !assetForm.description.trim() || !assetForm.placed_in_service || !assetForm.cost_basis) {
      setError('Property, description, placed-in-service date, and cost basis are required.');
      return;
    }
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await api.addDepreciationAsset(year, {
        property_label: propLabel,
        property_id: propertyId,
        description: assetForm.description.trim(),
        asset_kind: assetForm.asset_kind,
        placed_in_service: assetForm.placed_in_service,
        cost_basis: Number(assetForm.cost_basis),
        prior_depreciation: Number(assetForm.prior_depreciation || 0),
      });
      setAssetForm(BLANK_ASSET);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rolloverAssets = async () => {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await api.rolloverDepreciation(year);
      if (res.created === 0 && res.skipped === 0) {
        setBanner(`No active depreciable assets found in ${year - 1}.`);
      } else {
        setBanner(
          `Rolled over ${res.created} asset${res.created === 1 ? '' : 's'} from ${res.from_year}`
            + (res.skipped ? ` (${res.skipped} already existed).` : '.'),
        );
      }
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const removeAsset = async (id) => {
    setError(null);
    try {
      await api.deleteDepreciationAsset(id);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  if (!summary) return <div className="px-8 py-10 text-[14px] text-ink/55">Loading…</div>;

  const activeLines = summary.lines.filter((l) => l.counts_toward_schedule_e);
  const unlinked = receipts.filter((r) => !r.transaction_id);

  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <header className="mb-6 flex items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">Schedule E</h1>
        </div>
        <div className="flex items-center gap-2">
          {properties.length > 1 && (
            <select
              value={propertyId ?? ''}
              onChange={(e) => setPropertyId(e.target.value ? Number(e.target.value) : null)}
              className="rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            >
              <option value="">All properties</option>
              {properties.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
          )}
          <Button variant="quiet" onClick={onBack}>Back to expenses</Button>
        </div>
      </header>

      {error && (
        <div className="mb-4">
          <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>
        </div>
      )}

      {banner && (
        <div className="mb-4">
          <Notice tone="info" onDismiss={() => setBanner(null)}>{banner}</Notice>
        </div>
      )}

      {!summary.complete && (
        <div className="mb-5">
          <Notice tone="warn" title="These totals are not final">
            {summary.unverified.count} transaction{summary.unverified.count === 1 ? '' : 's'} worth{' '}
            {money(summary.unverified.total)} are still unconfirmed. Only what you confirm counts
            toward these lines.
          </Notice>
        </div>
      )}

      <nav className="mb-4 flex flex-wrap gap-1">
        {[
          ['summary', 'Summary'],
          ['depreciation', `Depreciation (${depreciation.assets.length})`],
          ['improvements', `Capital improvements (${improvements.length})`],
          ['receipts', `Receipts (${unlinked.length} unlinked)`],
          ['rules', `Rules (${rules.length})`],
        ].map(([value, label]) => (
          <button
            key={value}
            onClick={() => setTab(value)}
            className={`rounded-sm px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
              ${tab === value ? 'bg-ink text-paper' : 'border border-rule text-ink/60 hover:text-ink'}`}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'summary' && (
        <div className="overflow-hidden rounded-sm border border-rule bg-paper">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                <th className="w-16 px-4 py-2.5">Line</th>
                <th className="px-2 py-2.5">Category</th>
                <th className="w-20 px-2 py-2.5 text-right">Items</th>
                <th className="w-32 px-4 py-2.5 text-right">Total</th>
              </tr>
            </thead>
            <tbody>
              {activeLines.map((line) => (
                <tr
                  key={line.code}
                  className={`border-b border-rule/60 ${line.count ? '' : 'text-ink/35'}`}
                >
                  <td className="px-4 py-2 font-mono tabular-nums text-ink/60">{line.line ?? '—'}</td>
                  <td className="px-2 py-2">{line.label}</td>
                  <td className="px-2 py-2 text-right font-mono tabular-nums">{line.count || '—'}</td>
                  <td className="px-4 py-2 text-right font-mono tabular-nums">
                    {line.count ? money(line.total) : '—'}
                  </td>
                </tr>
              ))}
              <tr className="bg-ink/[0.04]">
                <td />
                <td className="px-2 py-3 font-medium text-ink">Total deductible expenses</td>
                <td />
                <td className="px-4 py-3 text-right font-mono text-[15px] font-medium tabular-nums text-ink">
                  {money(summary.total_deductible)}
                </td>
              </tr>
            </tbody>
          </table>

          <div className="space-y-1.5 border-t border-rule px-4 py-3">
            <p className="text-[13px] text-ink/70">
              Capital improvements this year:{' '}
              <span className="font-mono tabular-nums text-ink">
                {money(summary.capital_improvements.total)}
              </span>{' '}
              across {summary.capital_improvements.count} item
              {summary.capital_improvements.count === 1 ? '' : 's'}. These are depreciated over time
              rather than deducted here.
            </p>
            {depreciation.total_current_year > 0 && (
              <p className="text-[13px] text-ink/70">
                Line 18 depreciation ({year}):{' '}
                <span className="font-mono tabular-nums text-ink">
                  {money(depreciation.total_current_year)}
                </span>{' '}
                across {depreciation.assets.length} scheduled asset
                {depreciation.assets.length === 1 ? '' : 's'}.
              </p>
            )}
          </div>
        </div>
      )}

      {tab === 'improvements' && (
        improvements.length === 0 ? (
          <Empty title="No capital improvements recorded">
            Anything that betters, restores, or adapts the property lands here instead of Schedule E.
          </Empty>
        ) : (
          <div className="overflow-hidden rounded-sm border border-rule bg-paper">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                  <th className="w-28 px-4 py-2.5">Date</th>
                  <th className="px-2 py-2.5">Vendor</th>
                  <th className="w-32 px-4 py-2.5 text-right">Amount</th>
                  <th className="w-24 px-2 py-2.5">Confirmed</th>
                </tr>
              </thead>
              <tbody>
                {improvements.map((item) => (
                  <tr key={item.id} className="border-b border-rule/60 last:border-0">
                    <td className="px-4 py-2 font-mono tabular-nums text-ink/70">
                      {item.transaction_date}
                    </td>
                    <td className="px-2 py-2 text-ink">{item.vendor || item.description}</td>
                    <td className="px-4 py-2 text-right font-mono tabular-nums">
                      {money(item.amount)}
                    </td>
                    <td className="px-2 py-2 font-mono text-[11px] text-ink/55">
                      {item.user_verified ? 'yes' : 'not yet'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="border-t border-rule px-4 py-3 text-[12px] leading-relaxed text-ink/55">
              Add these assets to the Depreciation tab to compute Schedule E Line 18 straight-line
              MACRS depreciation and carry remaining basis forward.
            </p>
          </div>
        )
      )}

      {tab === 'depreciation' && (
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[13px] text-ink/60">
              Schedule E Line 18 straight-line MACRS depreciation (27.5-yr U.S. residential, 30-yr ADS
              foreign residential, 5-yr / 15-yr personal property).
            </p>
            <Button variant="quiet" onClick={rolloverAssets} disabled={busy}>
              Roll over from {year - 1}
            </Button>
          </div>

          {depreciation.assets.length === 0 ? (
            <Empty title="No depreciable assets recorded">
              Add rental buildings, capital improvements, or appliances below, or roll over active
              schedules from {year - 1}.
            </Empty>
          ) : (
            <div className="overflow-hidden rounded-sm border border-rule bg-paper">
              <table className="w-full text-[13px]">
                <thead>
                  <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                    <th className="px-4 py-2.5">Property &amp; asset</th>
                    <th className="w-28 px-2 py-2.5">In service</th>
                    <th className="w-24 px-2 py-2.5 text-right">Basis</th>
                    <th className="w-24 px-2 py-2.5 text-right">Prior</th>
                    <th className="w-28 px-2 py-2.5 text-right">{year} depr.</th>
                    <th className="w-28 px-2 py-2.5 text-right">Remaining</th>
                    <th className="w-16 px-4 py-2.5" />
                  </tr>
                </thead>
                <tbody>
                  {depreciation.assets.map((asset) => (
                    <tr key={asset.id} className="border-b border-rule/60 last:border-0">
                      <td className="px-4 py-2.5">
                        <p className="font-medium text-ink">{asset.description}</p>
                        <p className="text-[12px] text-ink/55">
                          {asset.property_label} · {asset.recovery_years} yr
                        </p>
                      </td>
                      <td className="px-2 py-2.5 font-mono tabular-nums text-ink/70">
                        {asset.placed_in_service}
                      </td>
                      <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                        {money(asset.cost_basis)}
                      </td>
                      <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                        {money(asset.prior_depreciation)}
                      </td>
                      <td className="px-2 py-2.5 text-right font-mono font-medium tabular-nums text-ink">
                        {money(asset.current_year_depreciation)}
                      </td>
                      <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                        {money(asset.remaining_basis)}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <button
                          onClick={() => removeAsset(asset.id)}
                          className="font-mono text-[11px] uppercase tracking-wider text-danger hover:underline"
                        >
                          Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                  <tr className="bg-ink/[0.04]">
                    <td className="px-4 py-3 font-medium text-ink" colSpan={4}>
                      Total Schedule E Line 18 depreciation ({year})
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-[14px] font-medium tabular-nums text-ink">
                      {money(depreciation.total_current_year)}
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-[13px] tabular-nums text-ink/70">
                      {money(depreciation.total_remaining_basis)}
                    </td>
                    <td />
                  </tr>
                </tbody>
              </table>
            </div>
          )}

          <form onSubmit={addAsset} className="rounded-sm border border-rule bg-paper p-5">
            <h2 className="mb-3 font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
              Add depreciable asset
            </h2>
            <div className="grid grid-cols-2 gap-3">
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Property
                </span>
                <input
                  value={
                    assetForm.property_label
                    || properties.find((p) => p.id === propertyId)?.label
                    || ''
                  }
                  onChange={(e) => setAssetForm((f) => ({ ...f, property_label: e.target.value }))}
                  placeholder={properties[0]?.label || 'Maple St'}
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Asset class
                </span>
                <select
                  value={assetForm.asset_kind}
                  onChange={(e) => setAssetForm((f) => ({ ...f, asset_kind: e.target.value }))}
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                >
                  {ASSET_KINDS.map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
            </div>

            <div className="mt-3 grid grid-cols-4 gap-3">
              <label className="col-span-2 block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Asset description
                </span>
                <input
                  value={assetForm.description}
                  onChange={(e) => setAssetForm((f) => ({ ...f, description: e.target.value }))}
                  placeholder="Building structure (excl. land)"
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Placed in service
                </span>
                <input
                  type="date"
                  value={assetForm.placed_in_service}
                  onChange={(e) => setAssetForm((f) => ({ ...f, placed_in_service: e.target.value }))}
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] text-ink outline-none focus:border-ledger"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Cost basis ($)
                </span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={assetForm.cost_basis}
                  onChange={(e) => setAssetForm((f) => ({ ...f, cost_basis: e.target.value }))}
                  placeholder="275000.00"
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] tabular-nums text-ink outline-none focus:border-ledger"
                />
              </label>
            </div>

            <div className="mt-3 flex items-end justify-between gap-3">
              <label className="block w-56">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Prior depreciation ($)
                </span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={assetForm.prior_depreciation}
                  onChange={(e) => setAssetForm((f) => ({ ...f, prior_depreciation: e.target.value }))}
                  placeholder="0.00"
                  className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] tabular-nums text-ink outline-none focus:border-ledger"
                />
              </label>
              <Button type="submit" disabled={busy}>
                {busy ? 'Saving…' : 'Add asset'}
              </Button>
            </div>
          </form>
        </div>
      )}

      {tab === 'receipts' && (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <input
              ref={receiptRef}
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.webp"
              className="hidden"
              onChange={(e) => e.target.files[0] && uploadReceipt(e.target.files[0])}
            />
            <Button variant="quiet" onClick={() => receiptRef.current?.click()} disabled={busy}>
              {busy ? 'Reading…' : 'Add receipt'}
            </Button>
            <span className="text-[13px] text-ink/55">
              Receipts are matched to transactions by amount and date.
            </span>
          </div>

          {receipts.length === 0 ? (
            <Empty title="No receipts yet">
              Add receipts to back up the expenses you are claiming.
            </Empty>
          ) : (
            <div className="overflow-hidden rounded-sm border border-rule bg-paper">
              <table className="w-full text-[13px]">
                <thead>
                  <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                    <th className="px-4 py-2.5">File</th>
                    <th className="w-40 px-2 py-2.5">Vendor</th>
                    <th className="w-28 px-2 py-2.5">Date</th>
                    <th className="w-28 px-2 py-2.5 text-right">Amount</th>
                    <th className="w-32 px-4 py-2.5">Linked</th>
                  </tr>
                </thead>
                <tbody>
                  {receipts.map((r) => (
                    <tr key={r.id} className="border-b border-rule/60 last:border-0">
                      <td className="px-4 py-2 text-ink">
                        <span className="block truncate">{r.original_filename}</span>
                      </td>
                      <td className="px-2 py-2 text-ink/70">{r.vendor || '—'}</td>
                      <td className="px-2 py-2 font-mono tabular-nums text-ink/70">
                        {r.receipt_date || '—'}
                      </td>
                      <td className="px-2 py-2 text-right font-mono tabular-nums">
                        {r.amount != null ? money(r.amount) : '—'}
                      </td>
                      <td className="px-4 py-2">
                        {r.transaction_id ? (
                          <span className="font-mono text-[11px] text-verified">
                            #{r.transaction_id}
                          </span>
                        ) : (
                          <Button variant="quiet" onClick={() => linkReceipt(r.id)}>
                            Find match
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === 'rules' && (
        rules.length === 0 ? (
          <Empty title="No rules yet">
            When you correct a category, the app offers to remember it. Accepted corrections show up
            here and run before any model does.
          </Empty>
        ) : (
          <div className="overflow-hidden rounded-sm border border-rule bg-paper">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                  <th className="px-4 py-2.5">When the vendor matches</th>
                  <th className="w-56 px-2 py-2.5">Categorize as</th>
                  <th className="w-24 px-2 py-2.5 text-right">Used</th>
                  <th className="w-20 px-4 py-2.5" />
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.id} className="border-b border-rule/60 last:border-0">
                    <td className="px-4 py-2 font-mono text-[12px] text-ink">{rule.match_value}</td>
                    <td className="px-2 py-2 text-ink/80">{rule.category}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums text-ink/60">
                      {rule.times_applied}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <button
                        onClick={async () => { await api.deleteRule(rule.id); load(); }}
                        className="font-mono text-[11px] uppercase tracking-wider text-danger hover:underline"
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}
    </div>
  );
}
