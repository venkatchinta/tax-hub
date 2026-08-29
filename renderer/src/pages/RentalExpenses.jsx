import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice, StatusTag } from '../components/Primitives';

const money = (n) =>
  (n ?? 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

// Number keys 1-9 assign the categories people reach for most while reviewing.
const QUICK_KEYS = [
  'repairs', 'cleaning_maintenance', 'utilities', 'supplies', 'insurance',
  'management_fees', 'taxes', 'capital_improvement', 'personal_not_deductible',
];

export default function RentalExpenses({ year, health, onOpenSummary }) {
  const [categories, setCategories] = useState([]);
  const [properties, setProperties] = useState([]);
  const [propertyId, setPropertyId] = useState(null);
  const [data, setData] = useState({ transactions: [], total: 0 });
  const [filter, setFilter] = useState('review');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(new Set());
  const [cursor, setCursor] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);
  const [preview, setPreview] = useState(null);
  const [pendingFile, setPendingFile] = useState(null);
  const [ruleSuggestion, setRuleSuggestion] = useState(null);
  const [neighbors, setNeighbors] = useState(null);
  const fileRef = useRef(null);

  const byCode = useMemo(
    () => Object.fromEntries(categories.map((c) => [c.code, c])),
    [categories]
  );

  const load = useCallback(async () => {
    const filters = { search: search || undefined };
    if (propertyId != null) filters.property_id = propertyId;
    if (filter === 'review') filters.needs_review = true;
    else if (filter !== 'all') filters.category = filter;
    setData(await api.transactions(year, filters));
  }, [year, propertyId, filter, search]);

  useEffect(() => {
    api.categories().then((r) => setCategories(r.categories));
    api.properties(year).then((r) => {
      setProperties(r.properties);
      if (r.properties.length === 1) setPropertyId(r.properties[0].id);
    });
  }, [year]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { setCursor(0); setSelected(new Set()); }, [filter, search, propertyId]);

  const rows = data.transactions;
  const current = rows[cursor];

  // Load neighbours when the highlighted row came from a similarity match.
  useEffect(() => {
    setNeighbors(null);
    if (current?.suggestion_source === 'similarity') {
      api.similarTransactions(current.id).then((r) => setNeighbors(r.neighbors)).catch(() => {});
    }
  }, [current?.id, current?.suggestion_source]);

  const assign = useCallback(async (txn, code) => {
    if (!txn) return;
    const category = byCode[code];
    let subLabel = null;
    if (code === 'other') {
      subLabel = window.prompt('Describe this expense in a few words:');
      if (!subLabel) return;
    }
    setError(null);
    try {
      const result = await api.verifyTransaction(txn.id, { category: code, sub_label: subLabel });
      setRuleSuggestion(
        result.rule_suggestion ? { ...result.rule_suggestion, txnId: txn.id } : null
      );
      setStatus(`${txn.vendor || txn.description} → ${category?.label || code}`);
      await load();
      setCursor((c) => Math.min(c, Math.max(0, rows.length - 2)));
    } catch (err) {
      setError(err.message);
    }
  }, [byCode, load, rows.length]);

  // Keyboard review: j/k to move, 1-9 to categorize, x to select, Enter for bulk.
  useEffect(() => {
    const onKey = (e) => {
      if (e.target.matches('input, textarea, select')) return;
      if (e.key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        setCursor((c) => Math.min(c + 1, rows.length - 1));
      } else if (e.key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        setCursor((c) => Math.max(c - 1, 0));
      } else if (e.key === 'x' && current) {
        e.preventDefault();
        setSelected((s) => {
          const next = new Set(s);
          next.has(current.id) ? next.delete(current.id) : next.add(current.id);
          return next;
        });
      } else if (/^[1-9]$/.test(e.key) && current) {
        e.preventDefault();
        assign(current, QUICK_KEYS[Number(e.key) - 1]);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rows.length, current, assign]);

  const choosePreview = async (file) => {
    setError(null);
    setPendingFile(file);
    try {
      setPreview(await api.previewExpenseCsv(year, file));
    } catch (err) {
      setError(err.message);
      setPendingFile(null);
    }
  };

  const runImport = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.importExpenseCsv(year, pendingFile, {
        propertyId,
        expensesArePositive: preview.expenses_are_positive,
      });
      setStatus(
        `Imported ${result.imported}. Skipped ${result.skipped} already-seen or income rows.`
      );
      setPreview(null);
      setPendingFile(null);
      await load();
      await runCategorize();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const runCategorize = async () => {
    setBusy(true);
    try {
      const result = await api.categorize(year);
      const { rule = 0, similarity = 0, llm = 0 } = result.by_source || {};
      if (result.processed) {
        setStatus(
          `Categorized ${result.processed}: ${rule} by your rules, ${similarity} by similarity, ${llm} by the model.`
        );
      }
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const bulkAssign = async (code) => {
    if (!selected.size) return;
    let subLabel = null;
    if (code === 'other') {
      subLabel = window.prompt('Describe these expenses in a few words:');
      if (!subLabel) return;
    }
    try {
      const { updated } = await api.verifyBulk([...selected], code, subLabel);
      setStatus(`${updated} transactions set to ${byCode[code]?.label || code}.`);
      setSelected(new Set());
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const acceptRule = async () => {
    try {
      const result = await api.createRule(year, {
        match_value: ruleSuggestion.match_value,
        category: ruleSuggestion.category,
        match_type: ruleSuggestion.match_type,
      });
      setStatus(`Rule saved. Applied to ${result.applied_to} more transactions.`);
      setRuleSuggestion(null);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="px-8 py-6">
      <header className="mb-5 flex items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">
            Rental expenses
          </h1>
        </div>
        <div className="flex items-center gap-2">
          {properties.length > 1 && (
            <select
              value={propertyId ?? ''}
              onChange={(e) => setPropertyId(e.target.value ? Number(e.target.value) : null)}
              className="rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            >
              <option value="">All properties</option>
              {properties.map((p) => (
                <option key={p.id} value={p.id}>{p.label}</option>
              ))}
            </select>
          )}
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.tsv,.txt"
            className="hidden"
            onChange={(e) => e.target.files[0] && choosePreview(e.target.files[0])}
          />
          <Button variant="quiet" onClick={() => fileRef.current?.click()}>Import CSV</Button>
          <Button variant="quiet" onClick={runCategorize} disabled={busy}>
            {busy ? 'Working…' : 'Categorize'}
          </Button>
          <Button onClick={onOpenSummary}>Schedule E summary</Button>
        </div>
      </header>

      {status && (
        <div className="mb-4">
          <Notice tone="info" onDismiss={() => setStatus(null)}>{status}</Notice>
        </div>
      )}
      {error && (
        <div className="mb-4">
          <Notice tone="error" title="Something went wrong" onDismiss={() => setError(null)}>
            {error}
          </Notice>
        </div>
      )}

      {preview && (
        <div className="mb-4 rounded-sm border border-ledger/30 bg-ledger/5 p-4">
          <h2 className="text-[14px] font-medium text-ink">Check this before importing</h2>
          <dl className="mt-2 grid grid-cols-4 gap-3 font-mono text-[12px]">
            <div><dt className="text-ink/50">Date column</dt><dd className="text-ink">{preview.mapping.date}</dd></div>
            <div><dt className="text-ink/50">Description</dt><dd className="text-ink">{preview.mapping.description}</dd></div>
            <div><dt className="text-ink/50">Amount</dt><dd className="text-ink">{preview.mapping.amount || `${preview.mapping.debit} / ${preview.mapping.credit}`}</dd></div>
            <div><dt className="text-ink/50">Rows</dt><dd className="text-ink">{preview.expense_rows} expenses, {preview.income_or_transfer_rows} skipped</dd></div>
          </dl>
          {preview.problems.length > 0 && (
            <ul className="mt-2 list-disc space-y-0.5 pl-5 text-[12px] text-amber">
              {preview.problems.map((p) => <li key={p}>{p}</li>)}
            </ul>
          )}
          <div className="mt-3 flex gap-2">
            <Button onClick={runImport} disabled={busy}>
              Import {preview.expense_rows} transactions
            </Button>
            <Button variant="quiet" onClick={() => { setPreview(null); setPendingFile(null); }}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      {ruleSuggestion && (
        <div className="mb-4">
          <Notice tone="info" title="Make this a rule?" onDismiss={() => setRuleSuggestion(null)}>
            {ruleSuggestion.preview}. This would also apply to {ruleSuggestion.would_affect}{' '}
            existing transaction{ruleSuggestion.would_affect === 1 ? '' : 's'}.
            <div className="mt-2">
              <Button onClick={acceptRule}>Save rule</Button>
            </div>
          </Notice>
        </div>
      )}

      <div className="mb-3 flex items-center gap-2">
        <div className="flex gap-1">
          {[['review', 'Needs review'], ['all', 'All']].map(([value, label]) => (
            <button
              key={value}
              onClick={() => setFilter(value)}
              className={`rounded-sm px-2.5 py-1.5 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
                ${filter === value ? 'bg-ink text-paper' : 'border border-rule text-ink/60 hover:text-ink'}`}
            >
              {label}
            </button>
          ))}
        </div>
        <select
          value={filter !== 'review' && filter !== 'all' ? filter : ''}
          onChange={(e) => setFilter(e.target.value || 'all')}
          className="rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-ledger"
        >
          <option value="">Any category</option>
          {categories.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}
        </select>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search vendor or description"
          className="flex-1 rounded-sm border border-rule bg-paper px-3 py-1.5 text-[13px] text-ink outline-none placeholder:text-ink/35 focus:border-ledger"
        />
        <span className="font-mono text-[11px] tabular-nums text-ink/50">{data.total} rows</span>
      </div>

      {selected.size > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-sm border border-ledger/30 bg-ledger/5 px-3 py-2">
          <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-ink/60">
            {selected.size} selected
          </span>
          <select
            defaultValue=""
            onChange={(e) => { if (e.target.value) { bulkAssign(e.target.value); e.target.value = ''; } }}
            className="rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[13px] text-ink outline-none"
          >
            <option value="">Set all to…</option>
            {categories.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}
          </select>
          <Button variant="quiet" onClick={() => setSelected(new Set())}>Clear</Button>
        </div>
      )}

      {rows.length === 0 ? (
        <Empty title={filter === 'review' ? 'Nothing left to review' : 'No transactions yet'}>
          {filter === 'review'
            ? 'Every transaction has been confirmed.'
            : 'Import a bank or credit card CSV to get started.'}
        </Empty>
      ) : (
        <div className="overflow-hidden rounded-sm border border-rule bg-paper">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                <th className="w-8 px-3 py-2" />
                <th className="w-24 px-2 py-2">Date</th>
                <th className="px-2 py-2">Vendor</th>
                <th className="w-28 px-2 py-2 text-right">Amount</th>
                <th className="w-56 px-2 py-2">Category</th>
                <th className="w-24 px-2 py-2">Source</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((txn, i) => (
                <tr
                  key={txn.id}
                  onClick={() => setCursor(i)}
                  className={`cursor-default border-b border-rule/60 last:border-0
                    ${i === cursor ? 'bg-ledger/[0.07]' : 'hover:bg-ink/[0.02]'}`}
                >
                  <td className="px-3 py-2">
                    <input
                      type="checkbox"
                      checked={selected.has(txn.id)}
                      onChange={(e) => {
                        const next = new Set(selected);
                        e.target.checked ? next.add(txn.id) : next.delete(txn.id);
                        setSelected(next);
                      }}
                      className="h-3.5 w-3.5 accent-ledger"
                    />
                  </td>
                  <td className="px-2 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                    {txn.transaction_date}
                  </td>
                  <td className="px-2 py-2">
                    <span className="block truncate text-ink">{txn.vendor || txn.description}</span>
                    {txn.sub_label && (
                      <span className="block truncate text-[11px] text-ink/50">{txn.sub_label}</span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-mono tabular-nums text-ink">
                    {money(txn.amount)}
                  </td>
                  <td className="px-2 py-2">
                    <select
                      value={txn.category || ''}
                      onChange={(e) => assign(txn, e.target.value)}
                      className={`w-full rounded-sm border bg-paper px-2 py-1 text-[12px] outline-none focus:border-ledger
                        ${txn.needs_review ? 'border-amber/50 text-ink' : 'border-rule text-ink/80'}`}
                    >
                      {categories.map((c) => (
                        <option key={c.code} value={c.code}>{c.label}</option>
                      ))}
                    </select>
                  </td>
                  <td className="px-2 py-2">
                    {txn.user_verified ? (
                      <StatusTag status="verified" />
                    ) : (
                      <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-ink/45">
                        {txn.suggestion_source || 'none'}
                        {txn.category_confidence != null &&
                          ` ${Math.round(txn.category_confidence * 100)}%`}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {neighbors?.length > 0 && (
        <div className="mt-3 rounded-sm border border-rule bg-paper px-4 py-3">
          <p className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink/55">
            Suggested because it resembles {neighbors.length} transaction
            {neighbors.length === 1 ? '' : 's'} you already confirmed
          </p>
          <ul className="mt-2 space-y-1">
            {neighbors.map((n) => (
              <li key={n.id} className="flex justify-between gap-3 text-[12px] text-ink/70">
                <span className="truncate">{n.description}</span>
                <span className="shrink-0 font-mono tabular-nums">
                  {money(n.amount)} · {byCode[n.category]?.label || n.category}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <p className="mt-4 font-mono text-[11px] leading-relaxed text-ink/45">
        j / k move · x select · 1-9 assign{' '}
        {QUICK_KEYS.slice(0, 4).map((c, i) => `${i + 1} ${byCode[c]?.label ?? c}`).join(' · ')} …
        {!health?.embeddings?.enabled &&
          ' · pull nomic-embed-text to get suggestions from transactions you have already confirmed'}
      </p>
    </div>
  );
}
