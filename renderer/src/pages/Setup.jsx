import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Notice } from '../components/Primitives';

const BLANK = {
  filing_status: 'married_filing_jointly',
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

export default function Setup({ year, health, onSaved, onOpenModelSettings }) {
  const [profile, setProfile] = useState(BLANK);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    api.getProfile(year).then(setProfile).catch(() => setProfile(BLANK));
  }, [year]);

  const set = (patch) => setProfile((p) => ({ ...p, ...patch }));

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const clean = {
        ...profile,
        employers: profile.employers.filter((e) => e.name.trim()),
        brokerages: profile.brokerages.filter((b) => b.institution.trim()),
        rentals: profile.rentals.filter((r) => r.label.trim()),
        crypto_exchanges: (profile.crypto_exchanges || []).filter(Boolean),
        foreign_account_countries: (profile.foreign_account_countries || []).filter(Boolean),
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

  return (
    <div className="mx-auto max-w-3xl px-8 py-10">
      <header className="mb-8 flex items-start justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-1 text-[28px] font-medium tracking-tight text-ink">
            What should we expect this year?
          </h1>
          <p className="mt-2 max-w-xl text-[14px] leading-relaxed text-ink/60">
            This builds your checklist. Everything you enter stays on this machine — the app has no
            network access beyond your local models.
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
        <Section n={1} title="Filing status">
          <select
            value={profile.filing_status}
            onChange={(e) => set({ filing_status: e.target.value })}
            className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
              outline-none focus:border-ledger"
          >
            {FILING_STATUSES.map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </Section>

        <Section n={2} title="Employers" description="One W-2 expected per employer.">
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

        <Section n={3} title="Brokerage accounts" description="Robinhood, Fidelity, and anywhere else you hold securities.">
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
        </Section>
      </div>

      {error && (
        <div className="mt-4">
          <Notice tone="error" title="Could not save">{error}</Notice>
        </div>
      )}

      <div className="mt-6 flex justify-end">
        <Button onClick={save} disabled={saving}>
          {saving ? 'Saving…' : 'Build my checklist'}
        </Button>
      </div>
    </div>
  );
}
