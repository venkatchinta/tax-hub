import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const SECTION_TITLES = {
  personal: 'Personal information',
  wages: 'Wages',
  interest_dividends: 'Interest and dividends',
  capital_gains: 'Investment sales',
  other_income: 'Other income',
  rental: 'Rental property',
  home: 'Homeownership',
  hsa: 'Health savings account',
  health_coverage: 'Health coverage',
  estimated_payments: 'Estimated payments',
};

const KIND_LABEL = { pdf: 'PDF', csv: 'CSV', zip: 'Archive' };

function bytes(n) {
  if (!n) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export default function Package({ year, onOpenIssues }) {
  const [preview, setPreview] = useState(null);
  const [packages, setPackages] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [confirmOverride, setConfirmOverride] = useState(false);

  const load = useCallback(async () => {
    const [p, history] = await Promise.all([
      api.packagePreview(year),
      api.packages(year),
    ]);
    setPreview(p);
    setPackages(history.packages);
  }, [year]);

  useEffect(() => { load(); }, [load]);

  const build = async (exportAnyway = false) => {
    setBusy(true);
    setError(null);
    try {
      const built = await api.buildPackage(year, exportAnyway);
      setResult(built);
      setConfirmOverride(false);
      await load();
    } catch (err) {
      if (err.message.includes('blocker')) setConfirmOverride(true);
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!preview) return <div className="px-8 py-10 text-[14px] text-ink/55">Loading…</div>;

  const gate = preview.readiness;
  const latest = packages[0];

  return (
    <div className="mx-auto max-w-3xl px-8 py-8">
      <header className="mb-6">
        <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
          Tax year {year}
        </p>
        <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">
          Your return package
        </h1>
        <p className="mt-2 max-w-xl text-[14px] leading-relaxed text-ink/60">
          Everything you need to enter this return in TurboTax or hand to a preparer. Nothing here
          is estimated — every figure is one you confirmed against its source.
        </p>
      </header>

      <div
        className={`mb-5 rounded-sm border px-5 py-4 ${
          gate.ready ? 'border-verified/40 bg-verified/[0.05]' : 'border-rule bg-paper'
        }`}
      >
        <div className="flex items-baseline justify-between gap-4">
          <div>
            <p className="text-[15px] font-medium text-ink">
              {gate.ready
                ? 'Ready to generate'
                : `${gate.blockers} thing${gate.blockers === 1 ? '' : 's'} to resolve first`}
            </p>
            <p className="mt-1 text-[13px] text-ink/60">
              {gate.documents.verified} of {gate.documents.expected} documents confirmed ·{' '}
              {preview.transcription_lines} figure
              {preview.transcription_lines === 1 ? '' : 's'} to transcribe
            </p>
          </div>
          {!gate.ready && gate.blockers > 0 && (
            <Button variant="quiet" onClick={onOpenIssues}>See what they are</Button>
          )}
        </div>
      </div>

      {error && (
        <div className="mb-4">
          <Notice
            tone={confirmOverride ? 'warn' : 'error'}
            title={confirmOverride ? 'Generate anyway?' : 'Something went wrong'}
            onDismiss={() => { setError(null); setConfirmOverride(false); }}
          >
            {error}
            {confirmOverride && (
              <div className="mt-2.5">
                <p className="mb-2 text-[13px] text-ink/70">
                  The packet will say on its first page that it was generated before every check
                  cleared, and the outstanding items will be listed at the end. Nothing
                  unconfirmed gets estimated — it is simply left out.
                </p>
                <Button onClick={() => build(true)} disabled={busy}>
                  Generate with {gate.blockers} open
                </Button>
              </div>
            )}
          </Notice>
        </div>
      )}

      {result && (
        <div className="mb-5 rounded-sm border border-verified/40 bg-verified/[0.05] px-5 py-4">
          <p className="text-[15px] font-medium text-ink">
            {result.files.length} files written
          </p>
          <p className="mt-1 font-mono text-[12px] text-ink/60">{result.directory}</p>
          <p className="mt-2 text-[13px] leading-relaxed text-ink/70">
            Start with the transcription checklist. Import the Form 8949 CSVs rather than typing
            crypto trades by hand.
          </p>
        </div>
      )}

      <section className="mb-5 rounded-sm border border-rule bg-paper">
        <header className="border-b border-rule px-4 py-2.5">
          <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
            What this will contain
          </h2>
        </header>
        <div className="px-4 py-3">
          <div className="mb-3 flex flex-wrap gap-x-5 gap-y-1">
            {Object.entries(preview.sections).map(([key, count]) => (
              <span key={key} className="text-[13px] text-ink/70">
                {SECTION_TITLES[key] || key}
                <span className="ml-1.5 font-mono text-[11px] text-ink/45">{count}</span>
              </span>
            ))}
          </div>
          <ul className="space-y-0.5">
            {preview.would_write.map((name) => (
              <li key={name} className="font-mono text-[12px] text-ink/60">{name}</li>
            ))}
          </ul>
        </div>
      </section>

      <div className="mb-8 flex items-center gap-3">
        <Button onClick={() => build(false)} disabled={busy}>
          {busy ? 'Generating…' : 'Generate package'}
        </Button>
        <span className="text-[13px] text-ink/55">
          Each run writes its own folder. Earlier packages are never overwritten.
        </span>
      </div>

      <section>
        <h2 className="mb-2 font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
          Generated packages
        </h2>
        {packages.length === 0 ? (
          <Empty title="Nothing generated yet">
            Generate a package once the year is confirmed, or sooner if you want a draft.
          </Empty>
        ) : (
          <div className="space-y-3">
            {packages.map((pkg) => (
              <article key={pkg.id} className="rounded-sm border border-rule bg-paper">
                <header className="flex items-center justify-between gap-3 border-b border-rule px-4 py-2.5">
                  <div>
                    <p className="font-mono text-[12px] tabular-nums text-ink">
                      {pkg.generated_at}
                    </p>
                    <p className="text-[12px] text-ink/55">
                      {pkg.readiness_pct}% confirmed
                      {pkg.open_blockers > 0 &&
                        ` · generated with ${pkg.open_blockers} open`}
                      {!pkg.exists && ' · folder no longer on disk'}
                    </p>
                  </div>
                  {pkg.exported_anyway === 1 && (
                    <span className="rounded-sm border border-amber/30 bg-amber/10 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.1em] text-amber">
                      draft
                    </span>
                  )}
                </header>
                <ul className="divide-y divide-rule/60">
                  {pkg.file_manifest.map((file) => (
                    <li
                      key={file.name}
                      className="flex items-center justify-between gap-3 px-4 py-2"
                    >
                      <div className="min-w-0">
                        <a
                          href={`#${file.name}`}
                          onClick={async (e) => {
                            e.preventDefault();
                            const url = await api.packageFileUrl(pkg.id, file.name);
                            window.open(url, '_blank');
                          }}
                          className="block truncate font-mono text-[12px] text-ledger hover:underline"
                        >
                          {file.name}
                        </a>
                        <span className="block truncate text-[12px] text-ink/55">
                          {file.description}
                        </span>
                      </div>
                      <span className="shrink-0 font-mono text-[11px] tabular-nums text-ink/45">
                        {KIND_LABEL[file.kind]}
                        {file.count != null && ` · ${file.count} rows`} · {bytes(file.bytes)}
                      </span>
                    </li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        )}
      </section>

      <p className="mt-6 text-[12px] leading-relaxed text-ink/50">
        This is preparation material, not a filed return. The app does not transmit anything to the
        IRS, and it does not compute depreciation — capital improvements are listed for you to carry
        into your own schedule.
      </p>
    </div>
  );
}
