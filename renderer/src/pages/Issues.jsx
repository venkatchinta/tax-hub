import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice } from '../components/Primitives';

const SEVERITY = {
  blocker: {
    label: 'Blocker',
    classes: 'border-danger/40 bg-danger/[0.04]',
    tag: 'bg-danger/10 text-danger border-danger/30',
  },
  warning: {
    label: 'Worth a look',
    classes: 'border-amber/40 bg-amber/[0.04]',
    tag: 'bg-amber/10 text-amber border-amber/30',
  },
  info: {
    label: 'Note',
    classes: 'border-rule bg-paper',
    tag: 'bg-ink/5 text-ink/55 border-rule',
  },
};

const CATEGORIES = {
  documents: 'Documents',
  consistency: 'Consistency',
  rental: 'Rental',
  crypto: 'Crypto',
  system: 'System',
};

export default function Issues({ year, onNavigate }) {
  const [issues, setIssues] = useState([]);
  const [gate, setGate] = useState(null);
  const [status, setStatus] = useState('open');
  const [category, setCategory] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    const [list, readiness] = await Promise.all([
      api.issues(year, { status, category: category || undefined }),
      api.readiness(year),
    ]);
    setIssues(list.issues);
    setGate(readiness);
  }, [year, status, category]);

  useEffect(() => { load(); }, [load]);

  const runChecks = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.evaluateIssues(year);
      const parts = [];
      if (result.created) parts.push(`${result.created} new`);
      if (result.auto_resolved) parts.push(`${result.auto_resolved} resolved`);
      setMessage(
        parts.length
          ? `Ran ${result.evaluated} checks — ${parts.join(', ')}.`
          : `Ran ${result.evaluated} checks. Nothing changed.`
      );
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const dismiss = async (issue) => {
    const reason = window.prompt(
      `Why are you setting this aside?\n\n${issue.title}`,
      ''
    );
    if (reason === null) return;
    try {
      await api.dismissIssue(issue.id, reason || null);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const reopen = async (issue) => {
    await api.reopenIssue(issue.id);
    await load();
  };

  const jump = (issue) => {
    if (issue.entity_type === 'document') onNavigate?.('review', issue.entity_id);
    else if (issue.entity_type === 'transaction') onNavigate?.('expenses');
    else if (issue.entity_type === 'crypto_transaction' || issue.entity_type === 'crypto_disposal')
      onNavigate?.('crypto');
    else if (issue.entity_type === 'checklist_item') onNavigate?.('dashboard');
    else if (issue.category === 'rental') onNavigate?.('expenses');
    else if (issue.category === 'crypto') onNavigate?.('crypto');
    else onNavigate?.('dashboard');
  };

  const grouped = ['blocker', 'warning', 'info']
    .map((severity) => [severity, issues.filter((i) => i.severity === severity)])
    .filter(([, list]) => list.length > 0);

  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <header className="mb-5 flex items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-ink/45">
            Tax year {year}
          </p>
          <h1 className="mt-0.5 text-[24px] font-medium tracking-tight text-ink">
            Before you file
          </h1>
        </div>
        <Button onClick={runChecks} disabled={busy}>
          {busy ? 'Checking…' : 'Run checks'}
        </Button>
      </header>

      {gate && (
        <div
          className={`mb-5 rounded-sm border px-5 py-4 ${
            gate.ready ? 'border-verified/40 bg-verified/[0.05]' : 'border-rule bg-paper'
          }`}
        >
          <div className="flex items-baseline justify-between gap-4">
            <div>
              <p className="text-[15px] font-medium text-ink">
                {gate.ready
                  ? 'This year looks ready'
                  : gate.blockers > 0
                    ? `${gate.blockers} thing${gate.blockers === 1 ? '' : 's'} to resolve first`
                    : 'Documents still outstanding'}
              </p>
              <p className="mt-1 text-[13px] text-ink/60">
                {gate.documents.verified} of {gate.documents.expected} expected documents
                confirmed
                {gate.warnings > 0 &&
                  `, ${gate.warnings} thing${gate.warnings === 1 ? '' : 's'} worth a look`}
                {gate.dismissed > 0 && `, ${gate.dismissed} set aside`}.
              </p>
            </div>
            <span className="font-mono text-[30px] tabular-nums leading-none text-ink">
              {gate.documents.pct}%
            </span>
          </div>
          <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-ink/10">
            <div
              className={`h-full transition-[width] duration-500 motion-reduce:transition-none ${
                gate.ready ? 'bg-verified' : 'bg-ledger'
              }`}
              style={{ width: `${gate.documents.pct}%` }}
            />
          </div>
          {!gate.ready && gate.blockers === 0 && gate.documents.pct < 100 && (
            <p className="mt-2.5 text-[12px] text-ink/55">
              No blockers remain. Confirm the outstanding documents and this opens.
            </p>
          )}
        </div>
      )}

      {message && (
        <div className="mb-4">
          <Notice tone="info" onDismiss={() => setMessage(null)}>{message}</Notice>
        </div>
      )}
      {error && (
        <div className="mb-4">
          <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>
        </div>
      )}

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="flex gap-1">
          {[
            ['open', 'Open'],
            ['dismissed', 'Set aside'],
            ['resolved', 'Resolved'],
            ['all', 'Everything'],
          ].map(([value, label]) => (
            <button
              key={value}
              onClick={() => setStatus(value)}
              className={`rounded-sm px-2.5 py-1.5 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
                ${status === value ? 'bg-ink text-paper' : 'border border-rule text-ink/60 hover:text-ink'}`}
            >
              {label}
            </button>
          ))}
        </div>
        <select
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className="rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-ledger"
        >
          <option value="">Every area</option>
          {Object.entries(CATEGORIES).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </div>

      {issues.length === 0 ? (
        <Empty
          title={
            status === 'open'
              ? 'Nothing outstanding'
              : status === 'dismissed'
                ? 'Nothing set aside'
                : 'Nothing here'
          }
        >
          {status === 'open' &&
            'Run the checks after adding documents or importing transactions.'}
        </Empty>
      ) : (
        <div className="space-y-6">
          {grouped.map(([severity, list]) => (
            <section key={severity}>
              <h2 className="mb-2 font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                {SEVERITY[severity].label} · {list.length}
              </h2>
              <div className="space-y-2">
                {list.map((issue) => (
                  <article
                    key={issue.id}
                    className={`rounded-sm border px-4 py-3 ${SEVERITY[issue.severity].classes}`}
                  >
                    <div className="flex items-start justify-between gap-4">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.1em] ${
                              SEVERITY[issue.severity].tag
                            }`}
                          >
                            {CATEGORIES[issue.category] || issue.category}
                          </span>
                          {issue.status === 'dismissed' && (
                            <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-ink/45">
                              set aside
                            </span>
                          )}
                          {issue.status === 'resolved' && (
                            <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-verified">
                              resolved
                            </span>
                          )}
                        </div>
                        <h3 className="mt-1.5 text-[14px] font-medium text-ink">{issue.title}</h3>
                        {issue.detail && (
                          <p className="mt-1 text-[13px] leading-relaxed text-ink/70">
                            {issue.detail}
                          </p>
                        )}
                        {issue.suggested_action && issue.status === 'open' && (
                          <p className="mt-1.5 text-[13px] leading-relaxed text-ink/60">
                            {issue.suggested_action}
                          </p>
                        )}
                        {issue.dismiss_reason && (
                          <p className="mt-1.5 font-mono text-[12px] text-ink/50">
                            {issue.dismiss_reason}
                          </p>
                        )}
                      </div>
                      <div className="flex shrink-0 flex-col gap-1.5">
                        {issue.status === 'open' && (
                          <>
                            <Button variant="quiet" onClick={() => jump(issue)}>Go there</Button>
                            <Button variant="quiet" onClick={() => dismiss(issue)}>
                              Set aside
                            </Button>
                          </>
                        )}
                        {issue.status === 'dismissed' && (
                          <Button variant="quiet" onClick={() => reopen(issue)}>Bring back</Button>
                        )}
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}

      <p className="mt-6 text-[12px] leading-relaxed text-ink/50">
        Every check is plain deterministic code — no model decides what appears here. Setting an
        issue aside is permanent for this year; it will not come back on the next run.
      </p>
    </div>
  );
}
