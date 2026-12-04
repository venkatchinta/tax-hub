import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Button, Empty, Notice, ReadinessBar, StatusTag } from '../components/Primitives';

const CATEGORY_LABELS = {
  returns: 'Filed tax returns',
  income: 'Income',
  primary_home: 'Primary home',
  rental: 'Rental property',
  hsa: 'HSA',
  other: 'Other',
};

const CATEGORY_ORDER = ['returns', 'income', 'primary_home', 'rental', 'hsa', 'other'];

export default function Dashboard({
  year,
  defaultYear,
  currentCalendarYear,
  health,
  onOpenDocument,
  onEditProfile,
  onOpenIssues,
}) {
  const [data, setData] = useState(null);
  const [uploading, setUploading] = useState([]);
  const [errors, setErrors] = useState([]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState(null);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef(null);

  const load = useCallback(() => {
    api.dashboard(year).then(setData).catch(() => setData(null));
  }, [year]);

  useEffect(load, [load]);

  const upload = async (files) => {
    const list = Array.from(files);
    setUploading(list.map((f) => f.name));
    setErrors([]);
    for (const file of list) {
      try {
        await api.uploadDocument(year, file);
      } catch (err) {
        setErrors((e) => [...e, `${file.name}: ${err.message}`]);
      }
      setUploading((u) => u.filter((n) => n !== file.name));
    }
    load();
  };

  const search = async (e) => {
    e.preventDefault();
    if (!query.trim()) return setResults(null);
    try {
      setResults(await api.searchDocuments(year, query));
    } catch (err) {
      setErrors([err.message]);
    }
  };

  if (!data) {
    return (
      <div className="px-8 py-10">
        <Empty title="Loading your year…" />
      </div>
    );
  }

  const needsReview = data.needs_review || [];
  const isPastYear = defaultYear != null && year < defaultYear;
  const isCurrentYear = currentCalendarYear != null && year >= currentCalendarYear;

  return (
    <div className="grid grid-cols-[1fr_340px] gap-8 px-8 py-8">
      <div className="space-y-6">
        {isPastYear && (
          <Notice tone="info" title={`Tax year ${year} — Prior-year return archive`}>
            Drop your filed Federal (Form 1040) and State tax return PDFs, IRS transcripts, or
            supporting records here to maintain your 7-year tax history.
          </Notice>
        )}
        {isCurrentYear && (
          <Notice tone="info" title={`Tax year ${year} — Current year in progress`}>
            Collect mid-year receipts, estimated tax payments, property tax statements, and rental
            expenses as the year unfolds.
          </Notice>
        )}
        <div
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); upload(e.dataTransfer.files); }}
          className={`rounded-sm border-2 border-dashed px-6 py-8 text-center transition-colors
            ${dragging ? 'border-ledger bg-ledger/5' : 'border-rule'}`}
        >
          <p className="text-[15px] text-ink">Drop tax documents here</p>
          <p className="mt-1 text-[13px] text-ink/55">
            PDFs and scans. Each one is read, classified, and filed for your review.
          </p>
          <input
            ref={inputRef}
            type="file"
            multiple
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
            className="hidden"
            onChange={(e) => upload(e.target.files)}
          />
          <Button variant="quiet" className="mt-3" onClick={() => inputRef.current?.click()}>
            Choose files
          </Button>
        </div>

        {uploading.length > 0 && (
          <Notice tone="info" title="Reading documents">
            <ul className="mt-1 space-y-0.5 font-mono text-[12px]">
              {uploading.map((n) => <li key={n}>{n}</li>)}
            </ul>
            Extraction runs locally and can take a minute per document.
          </Notice>
        )}

        {errors.length > 0 && (
          <Notice tone="error" title="Some files could not be processed" onDismiss={() => setErrors([])}>
            <ul className="mt-1 space-y-0.5">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
          </Notice>
        )}

        <form onSubmit={search} className="flex gap-2">
          <input
            value={query}
            onChange={(e) => { setQuery(e.target.value); if (!e.target.value) setResults(null); }}
            placeholder={
              health?.embeddings?.enabled
                ? 'Search your documents by meaning — "roof repair", "second mortgage"'
                : 'Search filenames and text'
            }
            className="flex-1 rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink
              outline-none placeholder:text-ink/35 focus:border-ledger"
          />
          <Button variant="quiet" type="submit">Search</Button>
        </form>

        {results && (
          <section className="rounded-sm border border-rule bg-paper">
            <header className="flex items-baseline justify-between border-b border-rule px-4 py-2.5">
              <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                {results.results.length} result{results.results.length === 1 ? '' : 's'}
              </h2>
              <span className="font-mono text-[10px] uppercase tracking-wider text-ink/40">
                {results.semantic ? 'by meaning' : 'by text match'}
              </span>
            </header>
            {results.results.length === 0 ? (
              <p className="px-4 py-6 text-center text-[13px] text-ink/55">
                Nothing matched. Try different words.
              </p>
            ) : (
              <ul className="divide-y divide-rule">
                {results.results.map((r) => (
                  <li key={r.id}>
                    <button
                      onClick={() => onOpenDocument(r.id)}
                      className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left hover:bg-ink/[0.03]"
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-[14px] text-ink">{r.original_filename}</span>
                        <span className="font-mono text-[11px] text-ink/50">
                          {r.doc_type} {r.source ? `· ${r.source}` : ''}
                        </span>
                      </span>
                      <StatusTag status={r.status} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {CATEGORY_ORDER.filter((c) => data.categories[c]?.length).map((category) => (
          <section key={category} className="rounded-sm border border-rule bg-paper">
            <header className="border-b border-rule px-4 py-2.5">
              <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
                {CATEGORY_LABELS[category]}
              </h2>
            </header>
            <ul className="divide-y divide-rule">
              {data.categories[category].map((item) => (
                <li key={item.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                  <div className="min-w-0">
                    <p className="truncate text-[14px] text-ink">{item.label}</p>
                    {item.notes && <p className="text-[12px] text-ink/50">{item.notes}</p>}
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <StatusTag status={item.status} />
                    {item.document_id && (
                      <Button variant="quiet" onClick={() => onOpenDocument(item.document_id)}>
                        Open
                      </Button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      <aside className="space-y-5">
        <div className="rounded-sm bg-ink p-5">
          <ReadinessBar readiness={data.readiness} />
        </div>

        {data.issues && (data.issues.blockers > 0 || data.issues.warnings > 0) && (
          <button
            onClick={onOpenIssues}
            className={`w-full rounded-sm border px-4 py-3 text-left transition-colors ${
              data.issues.blockers > 0
                ? 'border-danger/40 bg-danger/[0.04] hover:bg-danger/[0.07]'
                : 'border-amber/40 bg-amber/[0.04] hover:bg-amber/[0.07]'
            }`}
          >
            <p className="text-[14px] font-medium text-ink">
              {data.issues.blockers > 0
                ? `${data.issues.blockers} thing${data.issues.blockers === 1 ? '' : 's'} to resolve`
                : `${data.issues.warnings} thing${data.issues.warnings === 1 ? '' : 's'} worth a look`}
            </p>
            <p className="mt-0.5 text-[13px] text-ink/60">
              {data.issues.blockers > 0 && data.issues.warnings > 0
                ? `Plus ${data.issues.warnings} worth a look.`
                : 'Open the checks to see what they are.'}
            </p>
          </button>
        )}

        <section className="rounded-sm border border-rule bg-paper">
          <header className="border-b border-rule px-4 py-2.5">
            <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
              Waiting on you
            </h2>
          </header>
          {needsReview.length === 0 ? (
            <p className="px-4 py-5 text-center text-[13px] text-ink/55">
              Nothing to review. Add documents to get started.
            </p>
          ) : (
            <ul className="divide-y divide-rule">
              {needsReview.map((doc) => (
                <li key={doc.id}>
                  <button
                    onClick={() => onOpenDocument(doc.id)}
                    className="w-full px-4 py-3 text-left hover:bg-ink/[0.03]"
                  >
                    <span className="block truncate text-[14px] text-ink">
                      {doc.doc_type || 'Unidentified'}
                    </span>
                    <span className="block truncate font-mono text-[11px] text-ink/50">
                      {doc.original_filename}
                    </span>
                    {doc.verification_notes && (
                      <span className="mt-1 block text-[12px] leading-snug text-amber">
                        {doc.verification_notes.split('\n')[0]}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="rounded-sm border border-rule bg-paper px-4 py-3">
          <p className="text-[13px] leading-relaxed text-ink/60">
            Documents are filed under{' '}
            <span className="font-mono text-[12px] text-ink">Documents/TaxHub/years/{year}</span>.
          </p>
          <div className="mt-2.5 flex gap-2">
            <Button variant="quiet" onClick={onEditProfile}>Edit profile</Button>
            {health?.data_root && window.taxhub && (
              <Button variant="quiet" onClick={() => window.taxhub.openDataFolder(health.data_root)}>
                Open folder
              </Button>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
