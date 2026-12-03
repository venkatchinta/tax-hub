import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const money = (n) =>
  (n ?? 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

const KINDS = [
  ['passive_loss', 'Passive activity loss (Form 8582)'],
  ['qbi_loss', 'Qualified business loss (Form 8995)'],
  ['capital_loss_short', 'Short-term capital loss (Schedule D)'],
  ['capital_loss_long', 'Long-term capital loss (Schedule D)'],
  ['charitable', 'Charitable contribution carryover (Schedule A)'],
];

const KIND_LABELS = Object.fromEntries(KINDS);

const BLANK_FORM = {
  kind: 'passive_loss',
  activity_name: '',
  prior_unallowed: '',
  current_year_change: '',
  allowed_this_year: '',
  notes: '',
};

export default function Carryforwards({ year }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(BLANK_FORM);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);

  const load = useCallback(async () => {
    try {
      const res = await api.carryforwards(year);
      setData(res);
    } catch (err) {
      setError(err.message);
    }
  }, [year]);

  useEffect(() => {
    setBanner(null);
    load();
  }, [load]);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await api.saveCarryforward(year, {
        kind: form.kind,
        activity_name: form.activity_name.trim(),
        prior_unallowed: Number(form.prior_unallowed || 0),
        current_year_change: Number(form.current_year_change || 0),
        allowed_this_year: Number(form.allowed_this_year || 0),
        notes: form.notes.trim() || null,
      });
      setForm(BLANK_FORM);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rollover = async () => {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await api.rolloverCarryforwards(year);
      if (res.created === 0 && res.skipped === 0) {
        setBanner(`No positive carryforward balances found in ${year - 1}.`);
      } else {
        setBanner(
          `Rolled over ${res.created} item${res.created === 1 ? '' : 's'} from ${res.from_year}`
            + (res.skipped ? ` (${res.skipped} already existed and were kept as-is).` : '.'),
        );
      }
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id) => {
    setError(null);
    try {
      await api.deleteCarryforward(id);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  if (!data) {
    return <div className="px-8 py-10 text-[14px] text-ink/55">Loading…</div>;
  }

  const totals = data.totals_by_kind || {};
  const capitalTotal = (totals.capital_loss_short || 0) + (totals.capital_loss_long || 0);

  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <header className="mb-6 flex items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">
            Carryforwards
          </h1>
          <p className="mt-1 text-[13px] text-ink/60">
            Track prior-year suspended losses and carryovers so they roll cleanly into next year’s return.
          </p>
        </div>
        <Button variant="quiet" onClick={rollover} disabled={busy}>
          Roll over from {year - 1}
        </Button>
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

      <div className="mb-6 grid grid-cols-3 gap-3">
        <div className="rounded-sm border border-rule bg-paper p-4">
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
            Form 8582 · Passive losses
          </p>
          <p className="mt-1 font-mono text-[20px] font-medium tabular-nums text-ink">
            {money(totals.passive_loss)}
          </p>
        </div>
        <div className="rounded-sm border border-rule bg-paper p-4">
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
            Form 8995 · QBI loss
          </p>
          <p className="mt-1 font-mono text-[20px] font-medium tabular-nums text-ink">
            {money(totals.qbi_loss)}
          </p>
        </div>
        <div className="rounded-sm border border-rule bg-paper p-4">
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
            Schedule D · Capital loss
          </p>
          <p className="mt-1 font-mono text-[20px] font-medium tabular-nums text-ink">
            {money(capitalTotal)}
          </p>
        </div>
      </div>

      {data.items.length === 0 ? (
        <Empty title="No carryforwards recorded for this year">
          Enter prior-year unallowed passive, QBI, capital, or charitable carryovers below, or roll
          over ending balances from {year - 1}.
        </Empty>
      ) : (
        <div className="mb-6 overflow-hidden rounded-sm border border-rule bg-paper">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                <th className="px-4 py-2.5">Type &amp; activity</th>
                <th className="w-28 px-2 py-2.5 text-right">Prior</th>
                <th className="w-28 px-2 py-2.5 text-right">Change</th>
                <th className="w-28 px-2 py-2.5 text-right">Allowed</th>
                <th className="w-32 px-2 py-2.5 text-right">Ending</th>
                <th className="w-20 px-4 py-2.5" />
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.id} className="border-b border-rule/60 last:border-0">
                  <td className="px-4 py-2.5">
                    <p className="font-medium text-ink">
                      {KIND_LABELS[item.kind] || item.kind}
                    </p>
                    {(item.activity_name || item.notes) && (
                      <p className="text-[12px] text-ink/55">
                        {[item.activity_name, item.notes].filter(Boolean).join(' · ')}
                      </p>
                    )}
                  </td>
                  <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                    {money(item.prior_unallowed)}
                  </td>
                  <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                    {money(item.current_year_change)}
                  </td>
                  <td className="px-2 py-2.5 text-right font-mono tabular-nums text-ink/75">
                    {money(item.allowed_this_year)}
                  </td>
                  <td className="px-2 py-2.5 text-right font-mono font-medium tabular-nums text-ink">
                    {money(item.ending_balance)}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <button
                      onClick={() => remove(item.id)}
                      className="font-mono text-[11px] uppercase tracking-wider text-danger hover:underline"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
              <tr className="bg-ink/[0.04]">
                <td className="px-4 py-3 font-medium text-ink" colSpan={4}>
                  Total ending carryforward balance
                </td>
                <td className="px-2 py-3 text-right font-mono text-[14px] font-medium tabular-nums text-ink">
                  {money(data.total_ending_balance)}
                </td>
                <td />
              </tr>
            </tbody>
          </table>
        </div>
      )}

      <form onSubmit={submit} className="mt-6 rounded-sm border border-rule bg-paper p-5">
        <h2 className="mb-3 font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
          Add or update carryforward
        </h2>
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Carryforward type
            </span>
            <select
              value={form.kind}
              onChange={(e) => setForm((f) => ({ ...f, kind: e.target.value }))}
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            >
              {KINDS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Property or activity (optional)
            </span>
            <input
              value={form.activity_name}
              onChange={(e) => setForm((f) => ({ ...f, activity_name: e.target.value }))}
              placeholder="e.g. Maple St Rental"
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            />
          </label>
        </div>

        <div className="mt-3 grid grid-cols-3 gap-3">
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Prior unallowed ($)
            </span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.prior_unallowed}
              onChange={(e) => setForm((f) => ({ ...f, prior_unallowed: e.target.value }))}
              placeholder="0.00"
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] tabular-nums text-ink outline-none focus:border-ledger"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Current-year addition ($)
            </span>
            <input
              type="number"
              step="0.01"
              value={form.current_year_change}
              onChange={(e) => setForm((f) => ({ ...f, current_year_change: e.target.value }))}
              placeholder="0.00"
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] tabular-nums text-ink outline-none focus:border-ledger"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Allowed this year ($)
            </span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.allowed_this_year}
              onChange={(e) => setForm((f) => ({ ...f, allowed_this_year: e.target.value }))}
              placeholder="0.00"
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 font-mono text-[13px] tabular-nums text-ink outline-none focus:border-ledger"
            />
          </label>
        </div>

        <div className="mt-3 flex items-end gap-3">
          <label className="block flex-1">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Notes (optional)
            </span>
            <input
              value={form.notes}
              onChange={(e) => setForm((f) => ({ ...f, notes: e.target.value }))}
              placeholder="e.g. From prior year Form 8582 worksheet"
              className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            />
          </label>
          <Button type="submit" disabled={busy}>
            {busy ? 'Saving…' : 'Save entry'}
          </Button>
        </div>
      </form>
    </div>
  );
}
