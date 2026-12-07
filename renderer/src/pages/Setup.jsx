import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Notice } from '../components/Primitives';

const BLANK = {
  country_code: 'US',
  filing_status: 'married_filing_jointly',
  tax_regime: null,
  state_tax_rate_pct: 0,
  expected_annual_bonus: 0,
  india_deductions_80c: 0,
  india_deductions_80d: 0,
  india_hra_exemption: 0,
  employers: [{ name: '', expects_w2: true }],
  brokerages: [{ institution: '', expects_1099_b: true, expects_1099_da: false, expects_1099_div: true, expects_1099_int: false }],
  primary_home: { address: '', has_mortgage: true, mortgage_servicer: '' },
  rentals: [],
  has_hsa: false,
  hsa_custodian: '',
  has_crypto: false,
  crypto_exchanges: [],
  has_student_loans: false,
  has_marketplace_insurance: false,
  has_k1: false,
  has_retirement_distributions: false,
  has_charitable_donations: false,
  purchased_vehicle: false,
  has_foreign_accounts: false,
  foreign_account_countries: [],
  is_prior_year_archive: false,
  expect_federal_return: false,
  expect_state_return: false,
  state_code: '',
  expect_irs_transcript: false,
};

const FALLBACK_COUNTRIES = [
  {
    code: 'US',
    name: 'United States',
    currency_code: 'USD',
    currency_symbol: '$',
    filing_statuses: [
      { code: 'married_filing_jointly', label: 'Married filing jointly' },
      { code: 'single', label: 'Single' },
      { code: 'married_filing_separately', label: 'Married filing separately' },
      { code: 'head_of_household', label: 'Head of household' },
      { code: 'qualifying_surviving_spouse', label: 'Qualifying surviving spouse' },
    ],
    tax_regimes: [{ code: 'standard', label: 'Standard Deduction (Federal + optional State %)' }],
  },
  {
    code: 'IN',
    name: 'India',
    currency_code: 'INR',
    currency_symbol: '₹',
    filing_statuses: [
      { code: 'individual_below_60', label: 'Individual (below 60 yrs)' },
      { code: 'senior_citizen_60_80', label: 'Senior citizen (60 – 80 yrs)' },
      { code: 'super_senior_80_plus', label: 'Super senior (80+ yrs)' },
      { code: 'huf', label: 'Hindu Undivided Family (HUF)' },
    ],
    tax_regimes: [
      { code: 'new', label: 'New Tax Regime (Sec. 115BAC)' },
      { code: 'old', label: 'Old Tax Regime (80C / 80D / HRA)' },
    ],
  },
];

const BLANK_ARCHIVE = {
  ...BLANK,
  employers: [],
  brokerages: [],
  primary_home: null,
  is_prior_year_archive: true,
  expect_federal_return: true,
  expect_state_return: true,
  expect_irs_transcript: false,
};

const FILING_STATUSES = [
  ['married_filing_jointly', 'Married filing jointly'],
  ['single', 'Single'],
  ['married_filing_separately', 'Married filing separately'],
  ['head_of_household', 'Head of household'],
  ['qualifying_surviving_spouse', 'Qualifying surviving spouse'],
];

function Field({ label, ...props }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">{label}</span>
      <input
        className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
          outline-none focus:border-ledger focus:ring-1 focus:ring-ledger/30"
        {...props}
      />
    </label>
  );
}

function Check({ label, checked, onChange }) {
  return (
    <label className="flex cursor-pointer items-center gap-2.5 py-1">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="h-4 w-4 accent-ledger"
      />
      <span className="text-[14px] text-ink">{label}</span>
    </label>
  );
}

function Section({ n, title, description, children }) {
  return (
    <section className="border-t border-rule pt-6">
      <div className="mb-4 flex items-baseline gap-3">
        <span className="font-mono text-[11px] tabular-nums text-ink/40">{String(n).padStart(2, '0')}</span>
        <div>
          <h2 className="text-[15px] font-medium text-ink">{title}</h2>
          {description && <p className="mt-0.5 text-[13px] text-ink/55">{description}</p>}
        </div>
      </div>
      <div className="space-y-3 pl-8">{children}</div>
    </section>
  );
}

export default function Setup({ year, defaultYear, currentCalendarYear, health, onSaved, onOpenModelSettings }) {
  const isPastYear = defaultYear != null && year < defaultYear;
  const [profile, setProfile] = useState(isPastYear ? BLANK_ARCHIVE : BLANK);
  const [countries, setCountries] = useState(FALLBACK_COUNTRIES);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    api.taxCountries(year)
      .then((res) => { if (res?.countries?.length) setCountries(res.countries); })
      .catch(() => {});
    api.getProfile(year)
      .then((p) => setProfile({ ...BLANK, ...p }))
      .catch(() => setProfile(isPastYear ? BLANK_ARCHIVE : BLANK));
  }, [year, isPastYear]);

  const set = (patch) => setProfile((p) => ({ ...p, ...patch }));

  const activeCountryCode = (profile.country_code || 'US').toUpperCase();
  const activeCountry = countries.find((c) => c.code === activeCountryCode) || countries[0];
  const isIndia = activeCountryCode === 'IN';

  const changeCountry = (code) => {
    const nextCountry = countries.find((c) => c.code === code) || countries[0];
    const validStatuses = (nextCountry?.filing_statuses || []).map((s) => s.code);
    const defaultStatus = code === 'IN' ? 'individual_below_60' : 'married_filing_jointly';
    const nextStatus = validStatuses.includes(profile.filing_status) ? profile.filing_status : defaultStatus;
    const defaultRegime = nextCountry?.tax_regimes?.[0]?.code || null;
    set({
      country_code: code,
      filing_status: nextStatus,
      tax_regime: defaultRegime,
    });
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const archiveOnly = Boolean(profile.is_prior_year_archive);
      const clean = {
        ...profile,
        employers: archiveOnly ? [] : (profile.employers || []).filter((e) => e.name.trim()),
        brokerages: archiveOnly ? [] : (profile.brokerages || []).filter((b) => b.institution.trim()),
        primary_home: archiveOnly ? null : profile.primary_home,
        rentals: archiveOnly ? [] : (profile.rentals || []).filter((r) => r.label.trim()),
        crypto_exchanges: archiveOnly ? [] : (profile.crypto_exchanges || []).filter(Boolean),
        foreign_account_countries: archiveOnly ? [] : (profile.foreign_account_countries || []).filter(Boolean),
        state_code: (profile.state_code || '').trim().toUpperCase() || null,
        country_code: activeCountryCode,
        state_tax_rate_pct: Number(profile.state_tax_rate_pct) || 0,
        expected_annual_bonus: Number(profile.expected_annual_bonus) || 0,
        india_deductions_80c: Number(profile.india_deductions_80c) || 0,
        india_deductions_80d: Number(profile.india_deductions_80d) || 0,
        india_hra_exemption: Number(profile.india_hra_exemption) || 0,
      };
      await api.saveProfile(year, clean);
      onSaved();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const llmStatus = health?.llm || health?.ollama;
  const missing = llmStatus?.models_missing || [];
  const isOllama = (health?.llm?.provider || 'ollama') === 'ollama';
  const archiveOnly = Boolean(profile.is_prior_year_archive);

  return (
    <div className="mx-auto max-w-3xl px-8 py-10">
      <header className="mb-8 flex items-start justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
            {isPastYear
              ? ' · 7-year return archive'
              : currentCalendarYear != null && year >= currentCalendarYear
                ? ' · current year'
                : ''}
          </p>
          <h1 className="mt-1 text-[28px] font-medium tracking-tight text-ink">
            {archiveOnly ? `Archive your ${year} tax returns` : 'What should we expect this year?'}
          </h1>
          <p className="mt-2 max-w-xl text-[14px] leading-relaxed text-ink/60">
            {archiveOnly
              ? 'Keep your filed Federal & State returns and IRS transcripts organized locally for the 7-year IRS retention window. You can still drop any supporting W-2s, 1099s, or K-1s into this year.'
              : 'This builds your checklist. Everything you enter stays on this machine — the app has no network access beyond your local models.'}
          </p>
        </div>
        {onOpenModelSettings && (
          <Button variant="quiet" onClick={onOpenModelSettings} className="mt-1 shrink-0">
            Model server
          </Button>
        )}
      </header>

      {(!llmStatus?.reachable || missing.length > 0) && (
        <div className="mb-6">
          <Notice
            tone="warn"
            title={
              !llmStatus?.reachable
                ? `${health?.llm?.label || 'Local model server'} is not running`
                : 'Models not ready'
            }
          >
            {isOllama && missing.length > 0 ? (
              <>
                Pull these in Ollama before adding documents, or switch to LM Studio / another
                local server in Model Settings:
                <pre className="mt-2 rounded-sm bg-ink/5 p-2.5 font-mono text-[12px] text-ink">
                  {missing.map((m) => `ollama pull ${m}`).join('\n')}
                </pre>
              </>
            ) : (
              <p>
                Start your local model server ({health?.llm?.base_url || 'http://127.0.0.1:1234/v1'})
                and load a model before adding documents.
              </p>
            )}
            <div className="mt-2.5 flex items-center gap-3">
              {onOpenModelSettings && (
                <Button variant="quiet" onClick={onOpenModelSettings}>
                  Configure LM Studio / local server
                </Button>
              )}
              <span className="text-[12px] text-ink/55">You can still set up your profile now.</span>
            </div>
          </Notice>
        </div>
      )}

      {!health?.embeddings?.enabled && (
        <div className="mb-6">
          <Notice tone="info" title="Semantic search is off">
            {isOllama ? (
              <>
                Run <code className="font-mono text-[12px]">ollama pull nomic-embed-text</code> or
                configure a local embedding model to enable search by meaning and duplicate
                detection. Everything else works without it.
              </>
            ) : (
              <>
                Optional: load a local embedding model and set it in Model Settings to enable
                search by meaning and duplicate detection. Everything else works without it.
              </>
            )}
          </Notice>
        </div>
      )}

      <div className="space-y-6 rounded-sm border border-rule bg-paper p-7">
        {isPastYear && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-rule bg-canvas/60 px-4 py-3">
            <div>
              <p className="text-[13px] font-medium text-ink">Prior-year tracking mode</p>
              <p className="text-[12px] text-ink/55">
                Track filed returns only, or expand to build a full W-2/1099/rental checklist.
              </p>
            </div>
            <div className="flex gap-1">
              <button
                type="button"
                onClick={() => set({
                  is_prior_year_archive: true,
                  expect_federal_return: true,
                })}
                className={`rounded-sm px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.08em] ${
                  archiveOnly ? 'bg-ink text-paper' : 'border border-rule text-ink/65 hover:text-ink'
                }`}
              >
                Filed returns archive
              </button>
              <button
                type="button"
                onClick={() => set({ is_prior_year_archive: false })}
                className={`rounded-sm px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.08em] ${
                  !archiveOnly ? 'bg-ink text-paper' : 'border border-rule text-ink/65 hover:text-ink'
                }`}
              >
                Full year checklist
              </button>
            </div>
          </div>
        )}

        <Section
          n={1}
          title="Jurisdiction & filing status"
          description="Select country tax rules used for checklists and monthly tax forecasting."
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Country / Jurisdiction
              </span>
              <select
                value={activeCountryCode}
                onChange={(e) => changeCountry(e.target.value)}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
                  outline-none focus:border-ledger"
              >
                {countries.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.name} ({c.code} · {c.currency_symbol} {c.currency_code})
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Filing status
              </span>
              <select
                value={profile.filing_status}
                onChange={(e) => set({ filing_status: e.target.value })}
                className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
                  outline-none focus:border-ledger"
              >
                {(activeCountry?.filing_statuses || []).map((s) => (
                  <option key={s.code} value={s.code}>{s.label}</option>
                ))}
              </select>
            </label>
          </div>

          {!isIndia ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <Field
                label="Estimated state tax rate (% on AGI)"
                type="number"
                step="0.1"
                min="0"
                max="20"
                value={profile.state_tax_rate_pct ?? 0}
                onChange={(e) => set({ state_tax_rate_pct: e.target.value })}
              />
              <Field
                label="Expected annual bonus ($ — unscaled in forecast)"
                type="number"
                min="0"
                step="100"
                value={profile.expected_annual_bonus ?? 0}
                onChange={(e) => set({ expected_annual_bonus: e.target.value })}
              />
            </div>
          ) : (
            <div className="space-y-3 rounded-sm border border-rule bg-canvas/50 p-3.5">
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  India Income Tax Regime
                </span>
                <select
                  value={profile.tax_regime || 'new'}
                  onChange={(e) => set({ tax_regime: e.target.value })}
                  className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
                    outline-none focus:border-ledger"
                >
                  {(activeCountry?.tax_regimes || []).map((r) => (
                    <option key={r.code} value={r.code}>{r.label}</option>
                  ))}
                </select>
              </label>
              <div className="grid gap-3 sm:grid-cols-3">
                <Field
                  label="Sec. 80C deductions (₹)"
                  type="number"
                  min="0"
                  step="1000"
                  value={profile.india_deductions_80c ?? 0}
                  onChange={(e) => set({ india_deductions_80c: e.target.value })}
                />
                <Field
                  label="Sec. 80D health ins. (₹)"
                  type="number"
                  min="0"
                  step="1000"
                  value={profile.india_deductions_80d ?? 0}
                  onChange={(e) => set({ india_deductions_80d: e.target.value })}
                />
                <Field
                  label="HRA exemption (₹)"
                  type="number"
                  min="0"
                  step="1000"
                  value={profile.india_hra_exemption ?? 0}
                  onChange={(e) => set({ india_hra_exemption: e.target.value })}
                />
              </div>
              <p className="text-[11px] text-ink/55">
                Forecast compares New vs. Old regime side-by-side automatically using your 80C / 80D / HRA inputs.
              </p>
            </div>
          )}
        </Section>

        {archiveOnly ? (
          <Section
            n={2}
            title="Filed tax return documents"
            description="Select the filed returns and IRS transcripts you want tracked for this year."
          >
            <Check
              label="Filed Federal Tax Return (Form 1040)"
              checked={Boolean(profile.expect_federal_return)}
              onChange={(v) => set({ expect_federal_return: v })}
            />
            <Check
              label="Filed State Tax Return"
              checked={Boolean(profile.expect_state_return)}
              onChange={(v) => set({ expect_state_return: v })}
            />
            {profile.expect_state_return && (
              <Field
                label="State code (optional)"
                value={profile.state_code || ''}
                placeholder="e.g. CA, NY, TX"
                maxLength={2}
                onChange={(e) => set({ state_code: e.target.value.toUpperCase() })}
              />
            )}
            <Check
              label="IRS Tax Return / Account Transcript"
              checked={Boolean(profile.expect_irs_transcript)}
              onChange={(v) => set({ expect_irs_transcript: v })}
            />
          </Section>
        ) : (
          <>
        <Section
          n={2}
          title="Employers"
          description={isIndia ? 'One Form 16 expected per employer.' : 'One W-2 expected per employer.'}
        >
          {profile.employers.map((employer, i) => (
            <div key={i} className="flex gap-2">
              <div className="flex-1">
                <Field
                  label={`Employer ${i + 1}`}
                  value={employer.name}
                  placeholder="Company name"
                  onChange={(e) => {
                    const next = [...profile.employers];
                    next[i] = { ...next[i], name: e.target.value };
                    set({ employers: next });
                  }}
                />
              </div>
              <Button
                variant="quiet"
                className="mt-6 shrink-0"
                onClick={() => set({ employers: profile.employers.filter((_, j) => j !== i) })}
              >
                Remove
              </Button>
            </div>
          ))}
          <Button
            variant="quiet"
            onClick={() => set({ employers: [...profile.employers, { name: '', expects_w2: true }] })}
          >
            Add employer
          </Button>
        </Section>

        <Section
          n={3}
          title="Brokerage accounts"
          description={
            isIndia
              ? 'Zerodha, Groww, Robinhood, or any demat/brokerage account.'
              : 'Robinhood, Fidelity, and anywhere else you hold securities.'
          }
        >
          {profile.brokerages.map((account, i) => (
            <div key={i} className="rounded-sm border border-rule p-3">
              <div className="flex gap-2">
                <div className="flex-1">
                  <Field
                    label={`Institution ${i + 1}`}
                    value={account.institution}
                    placeholder="Robinhood"
                    onChange={(e) => {
                      const next = [...profile.brokerages];
                      next[i] = { ...next[i], institution: e.target.value };
                      set({ brokerages: next });
                    }}
                  />
                </div>
                <Button
                  variant="quiet"
                  className="mt-6 shrink-0"
                  onClick={() => set({ brokerages: profile.brokerages.filter((_, j) => j !== i) })}
                >
                  Remove
                </Button>
              </div>
              <div className="mt-2 flex flex-wrap gap-x-5">
                {[
                  ['expects_1099_b', '1099-B'],
                  ['expects_1099_da', '1099-DA'],
                  ['expects_1099_div', '1099-DIV'],
                  ['expects_1099_int', '1099-INT'],
                ].map(([key, label]) => (
                  <Check
                    key={key}
                    label={label}
                    checked={Boolean(account[key])}
                    onChange={(v) => {
                      const next = [...profile.brokerages];
                      next[i] = { ...next[i], [key]: v };
                      set({ brokerages: next });
                    }}
                  />
                ))}
              </div>
            </div>
          ))}
          <Button
            variant="quiet"
            onClick={() =>
              set({
                brokerages: [
                  ...profile.brokerages,
                  { institution: '', expects_1099_b: true, expects_1099_da: false, expects_1099_div: true, expects_1099_int: false },
                ],
              })
            }
          >
            Add account
          </Button>
        </Section>

        <Section n={4} title="Primary home">
          <Field
            label="Address"
            value={profile.primary_home?.address || ''}
            placeholder="Optional"
            onChange={(e) => set({ primary_home: { ...profile.primary_home, address: e.target.value } })}
          />
          <Check
            label="I have a mortgage on this home"
            checked={profile.primary_home?.has_mortgage ?? false}
            onChange={(v) => set({ primary_home: { ...profile.primary_home, has_mortgage: v } })}
          />
          {profile.primary_home?.has_mortgage && (
            <Field
              label="Mortgage servicer"
              value={profile.primary_home?.mortgage_servicer || ''}
              placeholder="Chase"
              onChange={(e) =>
                set({ primary_home: { ...profile.primary_home, mortgage_servicer: e.target.value } })
              }
            />
          )}
        </Section>

        <Section n={5} title="Rental properties" description="Each one gets its own Schedule E folder.">
          {profile.rentals.map((rental, i) => (
            <div key={i} className="rounded-sm border border-rule p-3">
              <div className="flex gap-2">
                <div className="flex-1">
                  <Field
                    label={`Property ${i + 1} — short name`}
                    value={rental.label}
                    placeholder="Maple St"
                    onChange={(e) => {
                      const next = [...profile.rentals];
                      next[i] = { ...next[i], label: e.target.value };
                      set({ rentals: next });
                    }}
                  />
                </div>
                <Button
                  variant="quiet"
                  className="mt-6 shrink-0"
                  onClick={() => set({ rentals: profile.rentals.filter((_, j) => j !== i) })}
                >
                  Remove
                </Button>
              </div>
              <div className="mt-2 space-y-2">
                <Field
                  label="Mortgage servicer"
                  value={rental.mortgage_servicer || ''}
                  placeholder="Wells Fargo"
                  onChange={(e) => {
                    const next = [...profile.rentals];
                    next[i] = { ...next[i], mortgage_servicer: e.target.value };
                    set({ rentals: next });
                  }}
                />
                <div className="flex flex-wrap gap-x-6">
                  <Check
                    label="Has a mortgage (1098)"
                    checked={rental.has_mortgage ?? true}
                    onChange={(v) => {
                      const next = [...profile.rentals];
                      next[i] = { ...next[i], has_mortgage: v };
                      set({ rentals: next });
                    }}
                  />
                  <Check
                    label="Has an HOA"
                    checked={Boolean(rental.has_hoa)}
                    onChange={(v) => {
                      const next = [...profile.rentals];
                      next[i] = { ...next[i], has_hoa: v };
                      set({ rentals: next });
                    }}
                  />
                  <Check
                    label="Foreign property (30-yr ADS depreciation)"
                    checked={Boolean(rental.is_foreign)}
                    onChange={(v) => {
                      const next = [...profile.rentals];
                      next[i] = { ...next[i], is_foreign: v };
                      set({ rentals: next });
                    }}
                  />
                </div>
                {rental.is_foreign && (
                  <Field
                    label="Country"
                    value={rental.country || ''}
                    placeholder="e.g. Canada, United Kingdom"
                    onChange={(e) => {
                      const next = [...profile.rentals];
                      next[i] = { ...next[i], country: e.target.value };
                      set({ rentals: next });
                    }}
                  />
                )}
              </div>
            </div>
          ))}
          <Button
            variant="quiet"
            onClick={() =>
              set({
                rentals: [
                  ...profile.rentals,
                  { label: '', has_mortgage: true, mortgage_servicer: '', has_hoa: false, is_foreign: false, country: '' },
                ],
              })
            }
          >
            Add property
          </Button>
        </Section>

        <Section n={6} title="Everything else">
          <Check label="I have an HSA" checked={profile.has_hsa} onChange={(v) => set({ has_hsa: v })} />
          {profile.has_hsa && (
            <Field
              label="HSA custodian"
              value={profile.hsa_custodian || ''}
              placeholder="HealthEquity"
              onChange={(e) => set({ hsa_custodian: e.target.value })}
            />
          )}
          <Check label="I traded crypto" checked={profile.has_crypto} onChange={(v) => set({ has_crypto: v })} />
          {profile.has_crypto && (
            <Field
              label="Exchanges (comma separated)"
              value={profile.crypto_exchanges.join(', ')}
              placeholder="Coinbase, Kraken"
              onChange={(e) =>
                set({ crypto_exchanges: e.target.value.split(',').map((s) => s.trim()) })
              }
            />
          )}
          <Check
            label="I paid student loan interest"
            checked={profile.has_student_loans}
            onChange={(v) => set({ has_student_loans: v })}
          />
          <Check
            label="I had marketplace health insurance"
            checked={profile.has_marketplace_insurance}
            onChange={(v) => set({ has_marketplace_insurance: v })}
          />
          <Check label="I expect a Schedule K-1" checked={Boolean(profile.has_k1)} onChange={(v) => set({ has_k1: v })} />
          <Check
            label="I had retirement / IRA distributions (1099-R)"
            checked={Boolean(profile.has_retirement_distributions)}
            onChange={(v) => set({ has_retirement_distributions: v })}
          />
          <Check
            label="I have charitable donation receipts"
            checked={Boolean(profile.has_charitable_donations)}
            onChange={(v) => set({ has_charitable_donations: v })}
          />
          <Check
            label="I purchased a vehicle this year (sales tax)"
            checked={Boolean(profile.purchased_vehicle)}
            onChange={(v) => set({ purchased_vehicle: v })}
          />
          <Check
            label="I had foreign financial accounts (Schedule B Part III / FBAR)"
            checked={Boolean(profile.has_foreign_accounts)}
            onChange={(v) => set({ has_foreign_accounts: v })}
          />
          {profile.has_foreign_accounts && (
            <Field
              label="Countries (comma separated)"
              value={(profile.foreign_account_countries || []).join(', ')}
              placeholder="e.g. Canada, United Kingdom"
              onChange={(e) =>
                set({ foreign_account_countries: e.target.value.split(',').map((s) => s.trim()) })
              }
            />
          )}
          <Check
            label="Track filed Federal Tax Return (Form 1040)"
            checked={Boolean(profile.expect_federal_return)}
            onChange={(v) => set({ expect_federal_return: v })}
          />
          <Check
            label="Track filed State Tax Return"
            checked={Boolean(profile.expect_state_return)}
            onChange={(v) => set({ expect_state_return: v })}
          />
          {profile.expect_state_return && (
            <Field
              label="State code (optional)"
              value={profile.state_code || ''}
              placeholder="e.g. CA, NY, TX"
              maxLength={2}
              onChange={(e) => set({ state_code: e.target.value.toUpperCase() })}
            />
          )}
          <Check
            label="Track IRS Account / Return Transcript"
            checked={Boolean(profile.expect_irs_transcript)}
            onChange={(v) => set({ expect_irs_transcript: v })}
          />
        </Section>
          </>
        )}
      </div>

      {error && (
        <div className="mt-4">
          <Notice tone="error" title="Could not save">{error}</Notice>
        </div>
      )}

      <div className="mt-6 flex justify-end">
        <Button onClick={save} disabled={saving}>
          {saving ? 'Saving…' : (archiveOnly ? `Create ${year} return archive` : 'Build my checklist')}
        </Button>
      </div>
    </div>
  );
}
