import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import MCPIntegrationsPanel from '../components/MCPIntegrationsPanel';
import { Button, Empty, Notice } from '../components/Primitives';

function money(value, symbol = '$', code = 'USD') {
  const n = Number(value || 0);
  const abs = Math.abs(n);
  const locale = code === 'INR' ? 'en-IN' : 'en-US';
  const formatted = abs.toLocaleString(locale, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return n < 0 ? `-${symbol}${formatted}` : `${symbol}${formatted}`;
}

export default function Forecast({ year, onOpenSetup, onOpenSettings }) {
  const [annualize, setAnnualize] = useState(true);
  const [countryOverride, setCountryOverride] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);
  const [busy, setBusy] = useState(false);

  const defaultMonth = `${year}-${String(new Date().getMonth() + 1).padStart(2, '0')}`;
  const [snapForm, setSnapForm] = useState({
    month: defaultMonth,
    source_type: 'paystub',
    source_label: 'Primary Employer',
    wages_ytd: '',
    federal_withheld_ytd: '',
    state_withheld_ytd: '',
    pre_tax_retirement_ytd: '',
    hsa_ytd: '',
    st_gain_loss_ytd: '',
    lt_gain_loss_ytd: '',
    ordinary_dividends_ytd: '',
    qualified_dividends_ytd: '',
    interest_ytd: '',
    unrealized_gain_loss: '',
    notes: '',
  });

  const [csvLabel, setCsvLabel] = useState('Robinhood');
  const [csvMonth, setCsvMonth] = useState('');
  const [csvFile, setCsvFile] = useState(null);
  const [csvResult, setCsvResult] = useState(null);

  const [payForm, setPayForm] = useState({
    quarter: 'Q1',
    jurisdiction: 'federal',
    payment_date: `${year}-04-15`,
    amount: '',
    notes: '',
  });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.forecast(year, {
        country: countryOverride || undefined,
        annualize,
      });
      setData(res);
      setPayForm((p) => ({
        ...p,
        jurisdiction: res.country_code === 'IN' ? 'advance_tax' : p.jurisdiction,
      }));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [year, countryOverride, annualize]);

  useEffect(() => {
    setSnapForm((s) => ({ ...s, month: `${year}-${String(new Date().getMonth() + 1).padStart(2, '0')}` }));
    load();
  }, [load, year]);

  const sym = data?.currency_symbol || '$';
  const cur = data?.currency_code || 'USD';
  const isIndia = data?.country_code === 'IN';
  const fmt = (v) => money(v, sym, cur);

  const saveSnapshot = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await api.saveYtdSnapshot(year, {
        ...snapForm,
        country_code: data?.country_code || 'US',
        wages_ytd: Number(snapForm.wages_ytd) || 0,
        federal_withheld_ytd: Number(snapForm.federal_withheld_ytd) || 0,
        state_withheld_ytd: Number(snapForm.state_withheld_ytd) || 0,
        pre_tax_retirement_ytd: Number(snapForm.pre_tax_retirement_ytd) || 0,
        hsa_ytd: Number(snapForm.hsa_ytd) || 0,
        st_gain_loss_ytd: Number(snapForm.st_gain_loss_ytd) || 0,
        lt_gain_loss_ytd: Number(snapForm.lt_gain_loss_ytd) || 0,
        ordinary_dividends_ytd: Number(snapForm.ordinary_dividends_ytd) || 0,
        qualified_dividends_ytd: Number(snapForm.qualified_dividends_ytd) || 0,
        interest_ytd: Number(snapForm.interest_ytd) || 0,
        unrealized_gain_loss:
          snapForm.unrealized_gain_loss === '' ? null : Number(snapForm.unrealized_gain_loss),
      });
      setBanner(`Saved YTD snapshot for ${snapForm.month}.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const removeSnapshot = async (id) => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteYtdSnapshot(id);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const uploadCsv = async (e) => {
    e.preventDefault();
    if (!csvFile) {
      setError('Select a broker CSV file first.');
      return;
    }
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await api.importYtdCsv(year, csvFile, {
        sourceLabel: csvLabel || 'Robinhood',
        month: csvMonth || undefined,
        countryCode: data?.country_code,
      });
      setCsvResult(res);
      setBanner(`Imported ${res.import_summary?.format} CSV for ${res.import_summary?.month}.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const syncDocs = async () => {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await api.syncYtdDocs(year);
      setBanner(`Synced ${res.synced} verified paystub / brokerage statement document(s) into monthly YTD snapshots.`);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const savePayment = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await api.addEstimatedPayment(year, {
        ...payForm,
        country_code: data?.country_code || 'US',
        amount: Number(payForm.amount) || 0,
      });
      setPayForm((p) => ({ ...p, amount: '', notes: '' }));
      setBanner('Recorded estimated tax payment.');
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const removePayment = async (id) => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteEstimatedPayment(id);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const timeline = data?.monthly_timeline || [];
  const maxBarTax = Math.max(1, ...timeline.map((t) => Number(t.projected_total_tax || 0)));

  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
              Monthly tax estimate &amp; next-year forecast
            </p>
            {data && (
              <span className="rounded-sm border border-rule bg-paper px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.12em] text-ink/75">
                {data.country_name} ({data.country_code}) · {data.fiscal_year_label}
              </span>
            )}
          </div>
          <h1 className="mt-1 text-[24px] font-medium tracking-tight text-ink">
            YTD Progress &amp; Tax Projection
          </h1>
          <p className="mt-1 text-[13px] text-ink/60">
            Track monthly paystubs, Robinhood/broker YTD profit &amp; loss, quarterly estimated payments,
            and projected next-year filing liability — computed 100% locally.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <label className="flex cursor-pointer items-center gap-2 rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[12px] text-ink">
            <input
              type="checkbox"
              checked={annualize}
              onChange={(e) => setAnnualize(e.target.checked)}
              className="h-3.5 w-3.5 accent-ledger"
            />
            <span>Annualize YTD ({data?.months_elapsed || 12}/12 mo)</span>
          </label>
          <select
            value={countryOverride || (data?.country_code ?? '')}
            onChange={(e) => setCountryOverride(e.target.value)}
            aria-label="Preview country rules"
            className="rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[11px] uppercase text-ink outline-none"
          >
            <option value="US">USA (USD $)</option>
            <option value="IN">India (INR ₹)</option>
          </select>
          <Button variant="quiet" onClick={syncDocs} disabled={busy}>
            Sync verified docs
          </Button>
          {onOpenSetup && (
            <Button variant="quiet" onClick={onOpenSetup}>
              Edit profile rules
            </Button>
          )}
        </div>
      </header>

      {error && (
        <div className="mb-5">
          <Notice tone="error" title="Forecast error">{error}</Notice>
        </div>
      )}
      {banner && (
        <div className="mb-5">
          <Notice tone="info" onDismiss={() => setBanner(null)}>{banner}</Notice>
        </div>
      )}

      {loading && !data ? (
        <p className="py-10 text-[13px] text-ink/50">Computing deterministic forecast…</p>
      ) : data && (
        <div className="space-y-6">
          {/* Top KPI Strip */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-sm border border-rule bg-paper p-4">
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
                Projected total tax
              </p>
              <p className="mt-1 font-mono text-[24px] tabular-nums text-ink">
                {fmt(data.projected_total_tax)}
              </p>
              <p className="mt-1 font-mono text-[11px] text-ink/55">
                Eff {data.effective_tax_rate_pct}% · Marginal {data.marginal_tax_rate_pct}%
              </p>
            </div>

            <div className="rounded-sm border border-rule bg-paper p-4">
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
                Withheld + Estimated (Proj.)
              </p>
              <p className="mt-1 font-mono text-[24px] tabular-nums text-ink">
                {fmt(data.projected_total_payments)}
              </p>
              <p className="mt-1 font-mono text-[11px] text-ink/55">
                Actual YTD paid: {fmt(data.payments_summary?.ytd_payments_actual)}
              </p>
            </div>

            <div className="rounded-sm border border-rule bg-paper p-4">
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
                {data.projected_balance_due > 0 ? 'Projected balance due' : 'Projected refund'}
              </p>
              <p
                className={`mt-1 font-mono text-[24px] tabular-nums ${
                  data.projected_balance_due > 0 ? 'text-amber' : 'text-verified'
                }`}
              >
                {fmt(
                  data.projected_balance_due > 0
                    ? data.projected_balance_due
                    : data.projected_refund
                )}
              </p>
              <p className="mt-1 font-mono text-[11px] text-ink/55">
                {isIndia
                  ? `Regime: ${data.tax_regime === 'old' ? 'Old' : 'New'}`
                  : `Fed ${fmt(data.tax_breakdown?.federal_balance_due)} · State ${fmt(data.tax_breakdown?.state_balance_due)}`}
              </p>
            </div>

            <div className="rounded-sm border border-rule bg-paper p-4">
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink/50">
                {isIndia ? 'Advance Tax (Sec. 234B/C)' : 'IRS Safe Harbor Target'}
              </p>
              <p className="mt-1 font-mono text-[24px] tabular-nums text-ink">
                {fmt(data.safe_harbor?.target)}
              </p>
              <p
                className={`mt-1 font-mono text-[11px] ${
                  data.safe_harbor?.met ? 'text-verified' : 'text-amber'
                }`}
              >
                {data.safe_harbor?.met
                  ? 'Covered ✓'
                  : `Remaining: ${fmt(data.safe_harbor?.remaining)}`}
              </p>
            </div>
          </div>

          {/* Country-specific breakdown */}
          {!isIndia ? (
            <div className="grid gap-4 lg:grid-cols-2">
              <section className="rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  US Federal &amp; State Breakdown
                </h2>
                <dl className="mt-3 space-y-1.5 text-[13px]">
                  {[
                    ['Projected AGI', fmt(data.income_summary?.agi)],
                    ['Standard Deduction', fmt(data.income_summary?.standard_deduction)],
                    ['Ordinary + Preferential Federal Tax', fmt((data.tax_breakdown?.ordinary_income_tax || 0) + (data.tax_breakdown?.preferential_cg_div_tax || 0))],
                    ['Additional Medicare (Form 8959) + NIIT (Form 8960)', fmt((data.tax_breakdown?.additional_medicare_tax || 0) + (data.tax_breakdown?.niit || 0))],
                    ['Projected Federal Tax', fmt(data.tax_breakdown?.projected_federal_tax)],
                    [`Projected State Tax (${data.tax_breakdown?.state_tax_rate_pct || 0}% eff.)`, fmt(data.tax_breakdown?.projected_state_tax)],
                  ].map(([k, v]) => (
                    <div key={k} className="flex justify-between border-b border-rule/50 py-1 last:border-0">
                      <dt className="text-ink/70">{k}</dt>
                      <dd className="font-mono tabular-nums text-ink">{v}</dd>
                    </div>
                  ))}
                </dl>

                {data.headroom?.limit_401k != null && (
                  <div className="mt-4 rounded-sm border border-rule bg-canvas/50 p-3 text-[12px]">
                    <p className="font-medium text-ink">Pre-tax contribution headroom</p>
                    <p className="mt-1 font-mono text-ink/70">
                      401(k): {fmt(data.headroom.projected_401k)} / {fmt(data.headroom.limit_401k)} ({fmt(data.headroom.remaining_401k)} left)
                    </p>
                    <p className="font-mono text-ink/70">
                      HSA: {fmt(data.headroom.projected_hsa)} / {fmt(data.headroom.limit_hsa)} ({fmt(data.headroom.remaining_hsa)} left)
                    </p>
                  </div>
                )}
              </section>

              <section className="rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  Quarterly 1040-ES &amp; Next-Year ({data.next_year_forecast?.tax_year}) Outlook
                </h2>
                <div className="mt-3 overflow-hidden rounded-sm border border-rule">
                  <table className="w-full text-[12px]">
                    <thead>
                      <tr className="border-b border-rule text-left font-mono text-[10px] uppercase text-ink/50">
                        <th className="px-3 py-2">Installment</th>
                        <th className="px-3 py-2">Due</th>
                        <th className="px-3 py-2 text-right">Cum. Target</th>
                        <th className="px-3 py-2 text-right">Remaining</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.quarterly_schedule || []).map((q) => (
                        <tr key={q.quarter} className="border-b border-rule/50 last:border-0">
                          <td className="px-3 py-1.5 font-mono text-ink">{q.quarter}</td>
                          <td className="px-3 py-1.5 font-mono text-ink/65">{q.due_date}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(q.cumulative_target)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums text-amber">{fmt(q.remaining_to_target)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {data.next_year_forecast && (
                  <div className="mt-4 rounded-sm border border-rule bg-canvas/50 p-3 text-[12px]">
                    <p className="font-medium text-ink">
                      Next-Year Run-Rate Forecast ({data.next_year_forecast.fiscal_year_label})
                    </p>
                    <p className="mt-1 font-mono text-ink/75">
                      Projected Total Tax: {fmt(data.next_year_forecast.projected_total_tax)} · Safe Harbor Target:{' '}
                      {fmt(data.next_year_forecast.safe_harbor_target)} ({fmt(data.next_year_forecast.suggested_quarterly_estimated)} / qtr)
                    </p>
                  </div>
                )}
              </section>
            </div>
          ) : (
            <div className="grid gap-4 lg:grid-cols-2">
              <section className="rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  India New vs. Old Tax Regime Comparison
                </h2>
                {data.regime_comparison && (
                  <>
                    <div className="mt-3 overflow-hidden rounded-sm border border-rule">
                      <table className="w-full text-[12px]">
                        <thead>
                          <tr className="border-b border-rule text-left font-mono text-[10px] uppercase text-ink/50">
                            <th className="px-3 py-2">Component</th>
                            <th className="px-3 py-2 text-right">New Regime</th>
                            <th className="px-3 py-2 text-right">Old Regime</th>
                          </tr>
                        </thead>
                        <tbody>
                          {[
                            ['Normal Taxable Income', data.regime_comparison.new?.normal_taxable_income, data.regime_comparison.old?.normal_taxable_income],
                            ['Slab Tax (after 87A)', data.regime_comparison.new?.slab_tax, data.regime_comparison.old?.slab_tax],
                            ['STCG (111A 20%) + LTCG (112A 12.5%)', data.regime_comparison.new?.capital_gains_tax, data.regime_comparison.old?.capital_gains_tax],
                            ['4% Health & Education Cess', data.regime_comparison.new?.health_education_cess, data.regime_comparison.old?.health_education_cess],
                            ['Total Tax Liability', data.regime_comparison.new?.total_tax, data.regime_comparison.old?.total_tax],
                          ].map(([lbl, nVal, oVal]) => (
                            <tr key={lbl} className="border-b border-rule/50 last:border-0">
                              <td className="px-3 py-1.5 text-ink/75">{lbl}</td>
                              <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(nVal)}</td>
                              <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(oVal)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <p className="mt-2.5 text-[12px] text-verified">
                      Recommended: <strong>{data.regime_comparison.recommended === 'new' ? 'New Tax Regime' : 'Old Tax Regime'}</strong>{' '}
                      (saves {fmt(data.regime_comparison.savings)}).
                    </p>
                  </>
                )}
              </section>

              <section className="rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  Advance Tax Schedule &amp; Next-Year ({data.next_year_forecast?.fiscal_year_label})
                </h2>
                <div className="mt-3 overflow-hidden rounded-sm border border-rule">
                  <table className="w-full text-[12px]">
                    <thead>
                      <tr className="border-b border-rule text-left font-mono text-[10px] uppercase text-ink/50">
                        <th className="px-3 py-2">Installment</th>
                        <th className="px-3 py-2">Due</th>
                        <th className="px-3 py-2 text-right">Cum. %</th>
                        <th className="px-3 py-2 text-right">Cum. Target</th>
                        <th className="px-3 py-2 text-right">Remaining</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.quarterly_schedule || []).map((q) => (
                        <tr key={q.quarter} className="border-b border-rule/50 last:border-0">
                          <td className="px-3 py-1.5 font-mono text-ink">{q.quarter}</td>
                          <td className="px-3 py-1.5 font-mono text-ink/65">{q.due_date}</td>
                          <td className="px-3 py-1.5 text-right font-mono">{q.cumulative_pct}%</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(q.cumulative_target)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums text-amber">{fmt(q.remaining_to_target)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {data.next_year_forecast && (
                  <div className="mt-4 rounded-sm border border-rule bg-canvas/50 p-3 text-[12px]">
                    <p className="font-medium text-ink">
                      Next-Year Run-Rate ({data.next_year_forecast.fiscal_year_label})
                    </p>
                    <p className="mt-1 font-mono text-ink/75">
                      Projected Tax: {fmt(data.next_year_forecast.projected_total_tax)} · Advance Tax Target:{' '}
                      {fmt(data.next_year_forecast.advance_tax_target)}
                    </p>
                  </div>
                )}
              </section>
            </div>
          )}

          {/* Monthly YTD Progression */}
          <section className="rounded-sm border border-rule bg-paper p-5">
            <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
              Month-by-Month YTD Progression
            </h2>
            {timeline.length === 0 ? (
              <div className="mt-3">
                <Empty title="No monthly YTD snapshots yet">
                  Add a monthly paystub / brokerage snapshot or upload a Robinhood / broker CSV below
                  to track how your projected tax evolves month over month.
                </Empty>
              </div>
            ) : (
              <>
                <div className="mt-4 space-y-2">
                  {timeline.map((t) => {
                    const widthPct = Math.min(100, Math.round((Number(t.projected_total_tax || 0) / maxBarTax) * 100));
                    return (
                      <div key={t.month} className="grid grid-cols-12 items-center gap-3 text-[12px]">
                        <span className="col-span-2 font-mono text-ink/75">{t.month}</span>
                        <div className="col-span-6 h-2.5 overflow-hidden rounded-sm bg-canvas">
                          <div className="h-full bg-ledger" style={{ width: `${widthPct}%` }} />
                        </div>
                        <span className="col-span-2 text-right font-mono tabular-nums text-ink">
                          {fmt(t.projected_total_tax)}
                        </span>
                        <span
                          className={`col-span-2 text-right font-mono tabular-nums ${
                            t.projected_balance_due > 0 ? 'text-amber' : 'text-verified'
                          }`}
                        >
                          {t.projected_balance_due > 0 ? `Due ${fmt(t.projected_balance_due)}` : `Ref ${fmt(-t.projected_balance_due)}`}
                        </span>
                      </div>
                    );
                  })}
                </div>

                <div className="mt-4 overflow-x-auto rounded-sm border border-rule">
                  <table className="w-full text-[12px]">
                    <thead>
                      <tr className="border-b border-rule text-left font-mono text-[10px] uppercase text-ink/50">
                        <th className="px-3 py-2">Month</th>
                        <th className="px-3 py-2 text-right">Wages YTD</th>
                        <th className="px-3 py-2 text-right">Inv. P&amp;L YTD</th>
                        <th className="px-3 py-2 text-right">Withheld YTD</th>
                        <th className="px-3 py-2 text-right">Proj. Tax</th>
                        <th className="px-3 py-2 text-right">Proj. Due / (Refund)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {timeline.map((t) => (
                        <tr key={t.month} className="border-b border-rule/50 last:border-0">
                          <td className="px-3 py-1.5 font-mono">{t.month}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(t.wages_ytd)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(t.investment_pnl_ytd)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(t.withheld_ytd)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(t.projected_total_tax)}</td>
                          <td className="px-3 py-1.5 text-right font-mono tabular-nums">{fmt(t.projected_balance_due)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>

          {/* Inputs Workspace: Snapshot Form + CSV Upload + Estimated Payments */}
          <div className="grid gap-6 lg:grid-cols-2">
            <form onSubmit={saveSnapshot} className="space-y-3 rounded-sm border border-rule bg-paper p-5">
              <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                Add / Update Monthly YTD Snapshot
              </h2>
              <div className="grid gap-2.5 sm:grid-cols-3">
                <label className="block">
                  <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Month (YYYY-MM)</span>
                  <input
                    value={snapForm.month}
                    onChange={(e) => setSnapForm((s) => ({ ...s, month: e.target.value }))}
                    placeholder="2026-06"
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Source type</span>
                  <select
                    value={snapForm.source_type}
                    onChange={(e) => setSnapForm((s) => ({ ...s, source_type: e.target.value }))}
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[12px] text-ink"
                  >
                    <option value="paystub">Paystub</option>
                    <option value="brokerage_statement">Monthly brokerage stmt</option>
                    <option value="manual">Manual adjustment</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Source label</span>
                  <input
                    value={snapForm.source_label}
                    onChange={(e) => setSnapForm((s) => ({ ...s, source_label: e.target.value }))}
                    placeholder="Employer / Broker"
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[12px] text-ink"
                  />
                </label>
              </div>

              <div className="grid gap-2.5 sm:grid-cols-3">
                {[
                  ['wages_ytd', `Wages / Salary YTD (${sym})`],
                  ['federal_withheld_ytd', isIndia ? `TDS YTD (${sym})` : `Federal Withheld (${sym})`],
                  ['state_withheld_ytd', `State Withheld (${sym})`],
                  ['pre_tax_retirement_ytd', `Pre-tax 401k (${sym})`],
                  ['hsa_ytd', `HSA YTD (${sym})`],
                  ['st_gain_loss_ytd', `ST Realized P&L (${sym})`],
                  ['lt_gain_loss_ytd', `LT Realized P&L (${sym})`],
                  ['ordinary_dividends_ytd', `Dividends YTD (${sym})`],
                  ['interest_ytd', `Interest YTD (${sym})`],
                ].map(([key, label]) => (
                  <label key={key} className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">{label}</span>
                    <input
                      type="number"
                      step="0.01"
                      value={snapForm[key]}
                      onChange={(e) => setSnapForm((s) => ({ ...s, [key]: e.target.value }))}
                      placeholder="0.00"
                      className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink"
                    />
                  </label>
                ))}
              </div>

              <div className="flex justify-end pt-1">
                <Button type="submit" disabled={busy}>Save monthly snapshot</Button>
              </div>
            </form>

            <div className="space-y-6">
              <MCPIntegrationsPanel
                year={year}
                compact
                onImported={load}
                onOpenSettings={onOpenSettings}
              />

              <form onSubmit={uploadCsv} className="space-y-3 rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  Upload Robinhood / Broker YTD Activity CSV
                </h2>
                <p className="text-[12px] text-ink/60">
                  Computes FIFO short-term &amp; long-term realized P&amp;L, dividends, and interest
                  into a monthly YTD snapshot.
                </p>
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Account label</span>
                    <input
                      value={csvLabel}
                      onChange={(e) => setCsvLabel(e.target.value)}
                      placeholder="Robinhood"
                      className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[12px] text-ink"
                    />
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Target month (optional)</span>
                    <input
                      value={csvMonth}
                      onChange={(e) => setCsvMonth(e.target.value)}
                      placeholder="Auto from latest CSV row"
                      className="w-full rounded-sm border border-rule bg-paper px-2.5 py-1.5 font-mono text-[12px] text-ink"
                    />
                  </label>
                </div>
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
                  className="block w-full text-[12px] text-ink/70"
                />
                {csvResult?.import_summary?.warnings?.length > 0 && (
                  <Notice tone="warn" title="CSV cost-basis warnings">
                    <ul className="list-disc pl-4 text-[12px]">
                      {csvResult.import_summary.warnings.map((w, idx) => (
                        <li key={idx}>{w}</li>
                      ))}
                    </ul>
                  </Notice>
                )}
                <div className="flex justify-end">
                  <Button type="submit" variant="quiet" disabled={busy || !csvFile}>
                    Compute YTD P&amp;L from CSV
                  </Button>
                </div>
              </form>

              <form onSubmit={savePayment} className="space-y-3 rounded-sm border border-rule bg-paper p-5">
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                  Record {isIndia ? 'Advance Tax / Self-Assessment' : 'Quarterly Estimated'} Payment
                </h2>
                <div className="grid gap-2.5 sm:grid-cols-4">
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Quarter</span>
                    <select
                      value={payForm.quarter}
                      onChange={(e) => setPayForm((p) => ({ ...p, quarter: e.target.value }))}
                      className="w-full rounded-sm border border-rule bg-paper px-2 py-1.5 text-[12px] text-ink"
                    >
                      {['Q1', 'Q2', 'Q3', 'Q4', 'OTHER'].map((q) => (
                        <option key={q} value={q}>{q}</option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Type</span>
                    <select
                      value={payForm.jurisdiction}
                      onChange={(e) => setPayForm((p) => ({ ...p, jurisdiction: e.target.value }))}
                      className="w-full rounded-sm border border-rule bg-paper px-2 py-1.5 text-[12px] text-ink"
                    >
                      {isIndia ? (
                        <>
                          <option value="advance_tax">Advance Tax</option>
                          <option value="self_assessment">Self Assessment</option>
                        </>
                      ) : (
                        <>
                          <option value="federal">Federal 1040-ES</option>
                          <option value="state">State Estimated</option>
                        </>
                      )}
                    </select>
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Date</span>
                    <input
                      type="date"
                      value={payForm.payment_date}
                      onChange={(e) => setPayForm((p) => ({ ...p, payment_date: e.target.value }))}
                      className="w-full rounded-sm border border-rule bg-paper px-2 py-1.5 font-mono text-[12px] text-ink"
                    />
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-[0.09em] text-ink/60">Amount ({sym})</span>
                    <input
                      type="number"
                      step="0.01"
                      value={payForm.amount}
                      onChange={(e) => setPayForm((p) => ({ ...p, amount: e.target.value }))}
                      placeholder="0.00"
                      className="w-full rounded-sm border border-rule bg-paper px-2 py-1.5 font-mono text-[12px] text-ink"
                    />
                  </label>
                </div>
                <div className="flex justify-end">
                  <Button type="submit" variant="quiet" disabled={busy}>Record payment</Button>
                </div>

                {(data.estimated_payments || []).length > 0 && (
                  <div className="border-t border-rule pt-2.5 text-[12px]">
                    {data.estimated_payments.map((p) => (
                      <div key={p.id} className="flex items-center justify-between py-1">
                        <span className="font-mono text-ink/75">
                          {p.quarter} · {p.jurisdiction} · {p.payment_date} · {fmt(p.amount)}
                        </span>
                        <button
                          type="button"
                          onClick={() => removePayment(p.id)}
                          className="font-mono text-[10px] uppercase text-danger hover:underline"
                        >
                          Delete
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </form>
            </div>
          </div>

          {/* Saved YTD Snapshots Table */}
          {(data.snapshots || []).length > 0 && (
            <section className="rounded-sm border border-rule bg-paper p-5">
              <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                Saved YTD Snapshots
              </h2>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-[12px]">
                  <thead>
                    <tr className="border-b border-rule text-left font-mono text-[10px] uppercase text-ink/50">
                      <th className="py-2 pr-3">Month</th>
                      <th className="py-2 pr-3">Source</th>
                      <th className="py-2 pr-3 text-right">Wages YTD</th>
                      <th className="py-2 pr-3 text-right">Withheld YTD</th>
                      <th className="py-2 pr-3 text-right">ST Gain/Loss</th>
                      <th className="py-2 pr-3 text-right">LT Gain/Loss</th>
                      <th className="py-2 pr-3 text-right">Div / Int</th>
                      <th className="py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.snapshots.map((s) => (
                      <tr key={s.id} className="border-b border-rule/50 last:border-0">
                        <td className="py-1.5 pr-3 font-mono">{s.month}</td>
                        <td className="py-1.5 pr-3">
                          {s.source_label} <span className="text-ink/45">({s.source_type})</span>
                        </td>
                        <td className="py-1.5 pr-3 text-right font-mono tabular-nums">{fmt(s.wages_ytd)}</td>
                        <td className="py-1.5 pr-3 text-right font-mono tabular-nums">
                          {fmt((s.federal_withheld_ytd || 0) + (s.state_withheld_ytd || 0))}
                        </td>
                        <td className="py-1.5 pr-3 text-right font-mono tabular-nums">{fmt(s.st_gain_loss_ytd)}</td>
                        <td className="py-1.5 pr-3 text-right font-mono tabular-nums">{fmt(s.lt_gain_loss_ytd)}</td>
                        <td className="py-1.5 pr-3 text-right font-mono tabular-nums">
                          {fmt((s.ordinary_dividends_ytd || 0) + (s.interest_ytd || 0))}
                        </td>
                        <td className="py-1.5 text-right">
                          <button
                            type="button"
                            onClick={() => removeSnapshot(s.id)}
                            className="font-mono text-[10px] uppercase text-danger hover:underline"
                          >
                            Delete
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {(data.assumptions || []).length > 0 && (
            <Notice tone="info" title="Calculation assumptions">
              <ul className="list-disc pl-4 text-[12px]">
                {data.assumptions.map((a, idx) => (
                  <li key={idx}>{a}</li>
                ))}
              </ul>
            </Notice>
          )}
        </div>
      )}
    </div>
  );
}
