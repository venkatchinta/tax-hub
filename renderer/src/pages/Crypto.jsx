import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const money = (n) =>
  (n ?? 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

const qty = (n) => {
  const text = Number(n ?? 0).toFixed(8).replace(/0+$/, '').replace(/\.$/, '');
  return text || '0';
};

const KINDS = [
  'buy', 'sell', 'trade', 'transfer_in', 'transfer_out',
  'income', 'spend', 'fiat_deposit', 'fiat_withdrawal', 'unknown',
];

const KIND_LABELS = {
  buy: 'Buy', sell: 'Sell', trade: 'Trade', transfer_in: 'Transfer in',
  transfer_out: 'Transfer out', income: 'Income', spend: 'Spend',
  fiat_deposit: 'Cash in', fiat_withdrawal: 'Cash out', unknown: 'Unclassified',
};

export default function Crypto({ year }) {
  const [accounts, setAccounts] = useState([]);
  const [accountId, setAccountId] = useState(null);
  const [tab, setTab] = useState('transactions');
  const [summary, setSummary] = useState(null);
  const [data, setData] = useState({ transactions: [], total: 0 });
  const [disposals, setDisposals] = useState([]);
  const [unmatched, setUnmatched] = useState([]);
  const [exportPreview, setExportPreview] = useState(null);
  const [method, setMethod] = useState('fifo');
  const [filter, setFilter] = useState('all');
  const [warnings, setWarnings] = useState([]);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(null);
  const [pendingFile, setPendingFile] = useState(null);
  const fileRef = useRef(null);

  const load = useCallback(async () => {
    const filters = {};
    if (filter === 'review') filters.needs_review = true;
    else if (filter === 'price') filters.needs_price = true;
    else if (filter !== 'all') filters.kind = filter;

    const [s, t, d, u] = await Promise.all([
      api.cryptoSummary(year),
      api.cryptoTransactions(year, filters),
      api.cryptoDisposals(year),
      api.unmatchedTransfers(year),
    ]);
    setSummary(s);
    setData(t);
    setDisposals(d.disposals);
    setUnmatched(u.transfers);
  }, [year, filter]);

  useEffect(() => {
    api.cryptoAccounts(year).then((r) => {
      setAccounts(r.accounts);
      if (r.accounts.length === 1) setAccountId(r.accounts[0].id);
    });
  }, [year]);

  useEffect(() => { load(); }, [load]);

  const choosePreview = async (file) => {
    setError(null);
    setPendingFile(file);
    try {
      setPreview(await api.cryptoPreview(year, file));
    } catch (err) {
      setError(err.message);
      setPendingFile(null);
    }
  };

  const runImport = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.cryptoImport(year, pendingFile, accountId, preview.format);
      setStatus(
        `Imported ${result.imported} events from a ${result.format} export. ` +
        `Skipped ${result.skipped} already seen. Matched ${result.transfers_matched} transfer pair(s).`
      );
      setPreview(null);
      setPendingFile(null);
      await recompute();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const recompute = async (nextMethod = method) => {
    setBusy(true);
    try {
      const result = await api.cryptoRecompute(year, nextMethod);
      setWarnings(result.warnings || []);
      setStatus(
        `Rebuilt ${result.lots_created} lot(s) and ${result.disposals_created} disposal(s) using ${
          nextMethod === 'fifo' ? 'FIFO' : 'specific identification'
        }.`
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const setPrice = async (txn) => {
    const raw = window.prompt(
      `USD value of ${qty(txn.quantity)} ${txn.asset} on ${txn.occurred_at.slice(0, 10)}:`,
      txn.usd_value ?? ''
    );
    if (raw === null) return;
    const value = Number(raw.replace(/[$,\s]/g, ''));
    if (Number.isNaN(value)) return setError('That is not a number.');
    try {
      await api.updateCryptoTransaction(txn.id, { usd_value: value });
      await recompute();
    } catch (err) {
      setError(err.message);
    }
  };

  const reclassify = async (txn, kind) => {
    try {
      await api.updateCryptoTransaction(txn.id, { kind });
      await recompute();
    } catch (err) {
      setError(err.message);
    }
  };

  const generate = async () => {
    setBusy(true);
    try {
      const result = await api.generateForm8949(year);
      setWarnings(result.warnings || []);
      setStatus(
        `Wrote ${result.files.map((f) => `${f.rows} ${f.term}`).join(', ')} rows to ${result.output_dir}.`
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const openExportPreview = async () => {
    setTab('export');
    setExportPreview(await api.previewForm8949(year));
  };

  if (!summary) return <div className="px-8 py-10 text-[14px] text-ink/55">Loading…</div>;

  return (
    <div className="px-8 py-6">
      <header className="mb-5 flex items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">Crypto</h1>
        </div>
        <div className="flex items-center gap-2">
          {accounts.length > 1 && (
            <select
              value={accountId ?? ''}
              onChange={(e) => setAccountId(e.target.value ? Number(e.target.value) : null)}
              className="rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
            >
              <option value="">Choose an account</option>
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
            </select>
          )}
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.tsv,.txt"
            className="hidden"
            onChange={(e) => e.target.files[0] && choosePreview(e.target.files[0])}
          />
          <Button variant="quiet" onClick={() => fileRef.current?.click()}>Import export</Button>
          <select
            value={method}
            onChange={(e) => { setMethod(e.target.value); recompute(e.target.value); }}
            className="rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
          >
            <option value="fifo">FIFO</option>
            <option value="specid">Specific ID</option>
          </select>
          <Button onClick={generate} disabled={busy}>Generate Form 8949</Button>
        </div>
      </header>

      <div className="mb-5 grid grid-cols-4 gap-3">
        {[
          ['Short-term gain', summary.short_term.gain_loss, `${summary.short_term.count} disposals`],
          ['Long-term gain', summary.long_term.gain_loss, `${summary.long_term.count} disposals`],
          ['Total gain / loss', summary.total_gain_loss, 'Schedule D'],
          ['Ordinary income', summary.income_total, 'Schedule 1'],
        ].map(([label, value, sub]) => (
          <div key={label} className="rounded-sm border border-rule bg-paper px-4 py-3">
            <p className="font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">{label}</p>
            <p
              className={`mt-1 font-mono text-[19px] tabular-nums ${
                value < 0 ? 'text-danger' : 'text-ink'
              }`}
            >
              {money(value)}
            </p>
            <p className="font-mono text-[11px] text-ink/45">{sub}</p>
          </div>
        ))}
      </div>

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
      {warnings.length > 0 && (
        <div className="mb-4">
          <Notice tone="warn" title="Check these before filing" onDismiss={() => setWarnings([])}>
            <ul className="mt-1 list-disc space-y-1 pl-4">
              {warnings.map((w) => <li key={w}>{w}</li>)}
            </ul>
          </Notice>
        </div>
      )}

      {preview && (
        <div className="mb-4 rounded-sm border border-ledger/30 bg-ledger/5 p-4">
          <h2 className="text-[14px] font-medium text-ink">
            Detected a {preview.format} export
          </h2>
          <p className="mt-1 text-[13px] text-ink/70">
            {preview.total_rows} events:{' '}
            {Object.entries(preview.by_kind)
              .map(([k, n]) => `${n} ${KIND_LABELS[k]?.toLowerCase() || k}`)
              .join(', ')}
            .
            {preview.missing_usd_value > 0 &&
              ` ${preview.missing_usd_value} have no USD value and will need one from you.`}
          </p>
          <div className="mt-3 flex gap-2">
            <Button onClick={runImport} disabled={busy}>Import {preview.total_rows} events</Button>
            <Button variant="quiet" onClick={() => { setPreview(null); setPendingFile(null); }}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      <nav className="mb-4 flex gap-1">
        {[
          ['transactions', `Transactions (${data.total})`],
          ['transfers', `Unmatched transfers (${unmatched.length})`],
          ['disposals', `Disposals (${disposals.length})`],
          ['holdings', `Holdings (${summary.holdings?.length ?? 0})`],
          ['export', 'Form 8949'],
        ].map(([value, label]) => (
          <button
            key={value}
            onClick={() => (value === 'export' ? openExportPreview() : setTab(value))}
            className={`rounded-sm px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
              ${tab === value ? 'bg-ink text-paper' : 'border border-rule text-ink/60 hover:text-ink'}`}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'transactions' && (
        <>
          <div className="mb-3 flex gap-1">
            {[
              ['all', 'All'],
              ['review', 'Unreviewed'],
              ['price', `Needs price (${summary.needs_price})`],
              ['income', 'Income'],
              ['sell', 'Sales'],
              ['trade', 'Trades'],
            ].map(([value, label]) => (
              <button
                key={value}
                onClick={() => setFilter(value)}
                className={`rounded-sm px-2.5 py-1.5 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
                  ${filter === value ? 'bg-ledger/15 text-ink' : 'border border-rule text-ink/55 hover:text-ink'}`}
              >
                {label}
              </button>
            ))}
          </div>

          {data.transactions.length === 0 ? (
            <Empty title="No transactions">
              Import an export from Coinbase, Kraken, Gemini, or a wallet to get started.
            </Empty>
          ) : (
            <div className="overflow-hidden rounded-sm border border-rule bg-paper">
              <table className="w-full text-[13px]">
                <thead>
                  <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                    <th className="w-28 px-4 py-2.5">Date</th>
                    <th className="w-40 px-2 py-2.5">Type</th>
                    <th className="px-2 py-2.5">Asset</th>
                    <th className="w-32 px-2 py-2.5 text-right">Quantity</th>
                    <th className="w-32 px-2 py-2.5 text-right">USD</th>
                    <th className="w-32 px-4 py-2.5">Account</th>
                  </tr>
                </thead>
                <tbody>
                  {data.transactions.map((txn) => (
                    <tr key={txn.id} className="border-b border-rule/60 last:border-0">
                      <td className="px-4 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                        {txn.occurred_at.slice(0, 10)}
                      </td>
                      <td className="px-2 py-2">
                        <select
                          value={txn.kind}
                          onChange={(e) => reclassify(txn, e.target.value)}
                          className="w-full rounded-sm border border-rule bg-paper px-1.5 py-1 text-[12px] text-ink outline-none focus:border-ledger"
                        >
                          {KINDS.map((k) => (
                            <option key={k} value={k}>{KIND_LABELS[k]}</option>
                          ))}
                        </select>
                        {txn.transfer_match_id && (
                          <span className="mt-0.5 block font-mono text-[10px] text-verified">
                            paired with #{txn.transfer_match_id}
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-2 font-mono text-ink">
                        {txn.asset}
                        {txn.counter_asset && (
                          <span className="text-ink/50"> → {txn.counter_asset}</span>
                        )}
                        {txn.income_kind && (
                          <span className="ml-1.5 font-mono text-[10px] uppercase tracking-wider text-ink/45">
                            {txn.income_kind}
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-2 text-right font-mono tabular-nums text-ink/80">
                        {qty(txn.quantity)}
                      </td>
                      <td className="px-2 py-2 text-right font-mono tabular-nums">
                        {txn.needs_price ? (
                          <button
                            onClick={() => setPrice(txn)}
                            className="text-[12px] text-amber underline underline-offset-2"
                          >
                            Add value
                          </button>
                        ) : (
                          money(txn.usd_value)
                        )}
                      </td>
                      <td className="px-4 py-2 text-[12px] text-ink/60">
                        {txn.account_label || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {tab === 'transfers' && (
        unmatched.length === 0 ? (
          <Empty title="Every transfer is paired">
            Transfers between your own accounts carry basis forward instead of creating a gain.
          </Empty>
        ) : (
          <>
            <div className="mb-3">
              <Notice tone="warn" title="These will be treated as taxable">
                An unpaired transfer out looks like a disposal, and an unpaired transfer in has no
                basis behind it. Pair the two sides, or reclassify one as a real sale.
              </Notice>
            </div>
            <div className="overflow-hidden rounded-sm border border-rule bg-paper">
              <table className="w-full text-[13px]">
                <thead>
                  <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                    <th className="w-28 px-4 py-2.5">Date</th>
                    <th className="w-32 px-2 py-2.5">Direction</th>
                    <th className="px-2 py-2.5">Asset</th>
                    <th className="w-32 px-2 py-2.5 text-right">Quantity</th>
                    <th className="w-40 px-4 py-2.5">Account</th>
                  </tr>
                </thead>
                <tbody>
                  {unmatched.map((txn) => (
                    <tr key={txn.id} className="border-b border-rule/60 last:border-0">
                      <td className="px-4 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                        {txn.occurred_at.slice(0, 10)}
                      </td>
                      <td className="px-2 py-2 text-ink">{KIND_LABELS[txn.kind]}</td>
                      <td className="px-2 py-2 font-mono text-ink">{txn.asset}</td>
                      <td className="px-2 py-2 text-right font-mono tabular-nums">
                        {qty(txn.quantity)}
                      </td>
                      <td className="px-4 py-2 text-[12px] text-ink/60">
                        {txn.account_label || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )
      )}

      {tab === 'disposals' && (
        disposals.length === 0 ? (
          <Empty title="No taxable dispositions yet">
            Sales, trades, and spending crypto all create one. Buying and transferring do not.
          </Empty>
        ) : (
          <div className="overflow-hidden rounded-sm border border-rule bg-paper">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                  <th className="w-28 px-4 py-2.5">Sold</th>
                  <th className="px-2 py-2.5">Asset</th>
                  <th className="w-28 px-2 py-2.5 text-right">Quantity</th>
                  <th className="w-28 px-2 py-2.5 text-right">Proceeds</th>
                  <th className="w-28 px-2 py-2.5 text-right">Basis</th>
                  <th className="w-28 px-2 py-2.5 text-right">Gain</th>
                  <th className="w-20 px-4 py-2.5">Term</th>
                </tr>
              </thead>
              <tbody>
                {disposals.map((d) => (
                  <tr key={d.id} className="border-b border-rule/60 last:border-0">
                    <td className="px-4 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                      {d.disposed_at.slice(0, 10)}
                    </td>
                    <td className="px-2 py-2 font-mono text-ink">{d.asset}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums text-ink/80">
                      {qty(d.quantity)}
                    </td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums">
                      {money(d.proceeds_usd)}
                    </td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums">
                      {money(d.cost_basis_usd)}
                    </td>
                    <td
                      className={`px-2 py-2 text-right font-mono tabular-nums ${
                        d.gain_loss_usd < 0 ? 'text-danger' : 'text-verified'
                      }`}
                    >
                      {money(d.gain_loss_usd)}
                    </td>
                    <td className="px-4 py-2 font-mono text-[11px] uppercase tracking-wider text-ink/55">
                      {d.term}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {tab === 'holdings' && (
        (summary.holdings?.length ?? 0) === 0 ? (
          <Empty title="Nothing held at year end" />
        ) : (
          <div className="overflow-hidden rounded-sm border border-rule bg-paper">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                  <th className="px-4 py-2.5">Asset</th>
                  <th className="w-40 px-2 py-2.5 text-right">Quantity</th>
                  <th className="w-40 px-4 py-2.5 text-right">Remaining basis</th>
                </tr>
              </thead>
              <tbody>
                {summary.holdings.map((h) => (
                  <tr key={h.asset} className="border-b border-rule/60 last:border-0">
                    <td className="px-4 py-2 font-mono text-ink">{h.asset}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums text-ink/80">
                      {qty(h.quantity)}
                    </td>
                    <td className="px-4 py-2 text-right font-mono tabular-nums">
                      {money(h.cost_basis)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="border-t border-rule px-4 py-3 text-[12px] text-ink/55">
              These carry into next year. Their basis is what next year's sales will draw on.
            </p>
          </div>
        )
      )}

      {tab === 'export' && exportPreview && (
        <div className="space-y-4">
          {!summary.ready && (
            <Notice tone="warn" title="Not ready to file">
              {summary.needs_price > 0 &&
                `${summary.needs_price} transaction(s) still need a USD value. `}
              {summary.unreviewed > 0 && `${summary.unreviewed} transaction(s) are unreviewed.`}
            </Notice>
          )}

          {[
            ['Short-term (Form 8949, Part I)', exportPreview.short_term],
            ['Long-term (Form 8949, Part II)', exportPreview.long_term],
          ].map(([title, rows]) => (
            <section key={title} className="overflow-hidden rounded-sm border border-rule bg-paper">
              <header className="border-b border-rule px-4 py-2.5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  {title} — {rows.length} line{rows.length === 1 ? '' : 's'}
                </h2>
              </header>
              {rows.length === 0 ? (
                <p className="px-4 py-5 text-center text-[13px] text-ink/55">Nothing here.</p>
              ) : (
                <table className="w-full text-[13px]">
                  <thead>
                    <tr className="border-b border-rule text-left font-mono text-[10px] uppercase tracking-[0.12em] text-ink/50">
                      <th className="px-4 py-2">Description</th>
                      <th className="w-28 px-2 py-2">Acquired</th>
                      <th className="w-28 px-2 py-2">Sold</th>
                      <th className="w-28 px-2 py-2 text-right">Proceeds</th>
                      <th className="w-28 px-2 py-2 text-right">Basis</th>
                      <th className="w-28 px-4 py-2 text-right">Gain</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr key={i} className="border-b border-rule/60 last:border-0">
                        <td className="px-4 py-2 font-mono text-ink">{r.Description}</td>
                        <td className="px-2 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                          {r['Date Acquired']}
                        </td>
                        <td className="px-2 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                          {r['Date Sold']}
                        </td>
                        <td className="px-2 py-2 text-right font-mono tabular-nums">
                          {money(Number(r.Proceeds))}
                        </td>
                        <td className="px-2 py-2 text-right font-mono tabular-nums">
                          {money(Number(r['Cost Basis']))}
                        </td>
                        <td
                          className={`px-4 py-2 text-right font-mono tabular-nums ${
                            Number(r['Gain/Loss']) < 0 ? 'text-danger' : 'text-verified'
                          }`}
                        >
                          {money(Number(r['Gain/Loss']))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          ))}

          <section className="overflow-hidden rounded-sm border border-rule bg-paper">
            <header className="border-b border-rule px-4 py-2.5">
              <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                Ordinary income (Schedule 1) — {exportPreview.income.length} line
                {exportPreview.income.length === 1 ? '' : 's'}
              </h2>
            </header>
            {exportPreview.income.length === 0 ? (
              <p className="px-4 py-5 text-center text-[13px] text-ink/55">
                No staking, mining, or airdrop income this year.
              </p>
            ) : (
              <table className="w-full text-[13px]">
                <tbody>
                  {exportPreview.income.map((r, i) => (
                    <tr key={i} className="border-b border-rule/60 last:border-0">
                      <td className="px-4 py-2 font-mono text-[12px] tabular-nums text-ink/70">
                        {r.Date}
                      </td>
                      <td className="px-2 py-2 text-ink">{r.Type}</td>
                      <td className="px-2 py-2 font-mono text-ink">
                        {r.Quantity} {r.Asset}
                      </td>
                      <td className="px-4 py-2 text-right font-mono tabular-nums">
                        {money(Number(r['USD Value']))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <p className="text-[12px] leading-relaxed text-ink/55">
            Generating writes three CSVs into this year's generated folder, using TurboTax's crypto
            import column names. Staking and airdrops are ordinary income at receipt, not capital
            gains — they go on Schedule 1.
          </p>
        </div>
      )}
    </div>
  );
}
