import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const money = (n) =>
  (n ?? 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

export default function ScheduleESummary({ year, onBack }) {
  const [properties, setProperties] = useState([]);
  const [propertyId, setPropertyId] = useState(null);
  const [summary, setSummary] = useState(null);
  const [improvements, setImprovements] = useState([]);
  const [receipts, setReceipts] = useState([]);
  const [rules, setRules] = useState([]);
  const [tab, setTab] = useState('summary');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const receiptRef = useRef(null);

  const load = useCallback(async () => {
    const [s, ci, r, ru] = await Promise.all([
      api.scheduleE(year, propertyId),
      api.capitalImprovements(year, propertyId),
      api.receipts(year),
      api.rules(year),
    ]);
    setSummary(s);
    setImprovements(ci.improvements);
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

      {!summary.complete && (
        <div className="mb-5">
          <Notice tone="warn" title="These totals are not final">
            {summary.unverified.count} transaction{summary.unverified.count === 1 ? '' : 's'} worth{' '}
            {money(summary.unverified.total)} are still unconfirmed. Only what you confirm counts
            toward these lines.
          </Notice>
        </div>
      )}

      <nav className="mb-4 flex gap-1">
        {[
          ['summary', 'Summary'],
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

          <div className="border-t border-rule px-4 py-3">
            <p className="text-[13px] text-ink/70">
              Capital improvements this year:{' '}
              <span className="font-mono tabular-nums text-ink">
                {money(summary.capital_improvements.total)}
              </span>{' '}
              across {summary.capital_improvements.count} item
              {summary.capital_improvements.count === 1 ? '' : 's'}. These are depreciated over time
              rather than deducted here.
            </p>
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
              Carry these into your depreciation schedule. This app records them but does not
              compute depreciation.
            </p>
          </div>
        )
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
