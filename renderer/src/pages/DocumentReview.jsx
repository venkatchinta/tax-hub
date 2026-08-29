import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import {
  Amount, Button, FormBox, Notice, StatusTag, boxNumber, humanizeField,
} from '../components/Primitives';

const DOC_TYPES = [
  'W-2', '1099-B', '1099-DIV', '1099-INT', '1099-NEC', '1099-MISC', '1098', '1098-E',
  '1095-A', '5498-SA', '1099-SA', 'property_tax_statement', 'hoa_statement',
  'insurance_statement', 'K-1', 'unknown',
];

export default function DocumentReview({ documentId, onBack, onChanged }) {
  const [doc, setDoc] = useState(null);
  const [fields, setFields] = useState({});
  const [docType, setDocType] = useState('');
  const [source, setSource] = useState('');
  const [fileUrl, setFileUrl] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [dismissedNotes, setDismissedNotes] = useState(false);

  useEffect(() => {
    let active = true;
    api.document(documentId).then((d) => {
      if (!active) return;
      setDoc(d);
      setFields(d.extracted || {});
      setDocType(d.doc_type || 'unknown');
      setSource(d.source || '');
      setDismissedNotes(false);
    });
    api.fileUrl(documentId).then((u) => active && setFileUrl(u));
    return () => { active = false; };
  }, [documentId]);

  if (!doc) {
    return <div className="px-8 py-10 text-[14px] text-ink/55">Loading document…</div>;
  }

  const parseValue = (key, raw) => {
    if (raw === '' || raw === null) return null;
    const isNumeric = typeof doc.extracted?.[key] === 'number' || /^-?[\d.,]+$/.test(raw);
    if (!isNumeric) return raw;
    const n = Number(String(raw).replace(/[$,\s]/g, ''));
    return Number.isNaN(n) ? raw : n;
  };

  const verify = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.saveFields(documentId, { fields, doc_type: docType, source: source || null });
      onChanged?.();
      onBack();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rerun = async () => {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.reextract(documentId);
      setDoc(updated);
      setFields(updated.extracted || {});
      setDocType(updated.doc_type || 'unknown');
      setSource(updated.source || '');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.deleteDocument(documentId);
      onChanged?.();
      onBack();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const notes = (doc.verification_notes || '').split('\n').filter(Boolean);
  const entries = Object.entries(fields).filter(([k]) => !k.startsWith('_'));
  const extractionError = fields._extraction_error;

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between gap-4 border-b border-rule bg-paper px-6 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <Button variant="quiet" onClick={onBack}>Back</Button>
          <div className="min-w-0">
            <p className="truncate text-[14px] text-ink">{doc.original_filename}</p>
            <p className="font-mono text-[11px] text-ink/50">
              {doc.extraction_model || 'not extracted'}
              {doc.extraction_confidence != null &&
                ` · ${Math.round(doc.extraction_confidence * 100)}% of fields found`}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <StatusTag status={doc.status} />
          <Button variant="quiet" onClick={rerun} disabled={busy}>Read again</Button>
          <Button variant="danger" onClick={remove} disabled={busy}>Remove</Button>
          <Button onClick={verify} disabled={busy}>
            {busy ? 'Saving…' : 'Confirm these figures'}
          </Button>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-2">
        <div className="border-r border-rule bg-ink/90">
          {fileUrl ? (
            <iframe title="Source document" src={fileUrl} className="h-full w-full" />
          ) : (
            <div className="flex h-full items-center justify-center text-[13px] text-paper/50">
              Preview unavailable
            </div>
          )}
        </div>

        <div className="overflow-y-auto px-6 py-5">
          {error && (
            <div className="mb-4">
              <Notice tone="error" title="Something went wrong">{error}</Notice>
            </div>
          )}

          {extractionError && (
            <div className="mb-4">
              <Notice tone="error" title="This document could not be read">
                The model did not return usable fields. Try “Read again”, or enter the values by
                hand below.
                <pre className="mt-2 overflow-x-auto rounded-sm bg-ink/5 p-2 font-mono text-[11px]">
                  {String(extractionError).slice(0, 300)}
                </pre>
              </Notice>
            </div>
          )}

          {notes.length > 0 && !dismissedNotes && (
            <div className="mb-4">
              <Notice tone="warn" title="Check these before confirming" onDismiss={() => setDismissedNotes(true)}>
                <ul className="mt-1 list-disc space-y-1 pl-4">
                  {notes.map((n) => <li key={n}>{n}</li>)}
                </ul>
              </Notice>
            </div>
          )}

          <div className="mb-5 grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Document type
              </span>
              <select
                value={docType}
                onChange={(e) => setDocType(e.target.value)}
                className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[14px] text-ink
                  outline-none focus:border-ledger"
              >
                {DOC_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                Issued by
              </span>
              <input
                value={source}
                onChange={(e) => setSource(e.target.value)}
                placeholder="Employer or institution"
                className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[14px] text-ink
                  outline-none placeholder:text-ink/30 focus:border-ledger"
              />
            </label>
          </div>

          <h2 className="mb-3 font-mono text-[11px] uppercase tracking-[0.14em] text-ink/55">
            Extracted figures
          </h2>

          {entries.length === 0 ? (
            <p className="rounded-sm border border-dashed border-rule px-4 py-8 text-center text-[13px] text-ink/55">
              No fields were extracted. Change the document type above and read it again.
            </p>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              {entries.map(([key, value]) => (
                <FormBox
                  key={key}
                  boxLabel={boxNumber(key)}
                  label={humanizeField(key)}
                  state={
                    doc.status === 'verified' ? 'verified' : value === null ? 'empty' : 'neutral'
                  }
                >
                  <Amount
                    value={value}
                    onChange={(raw) => setFields((f) => ({ ...f, [key]: parseValue(key, raw) }))}
                  />
                </FormBox>
              ))}
            </div>
          )}

          <p className="mt-5 text-[12px] leading-relaxed text-ink/50">
            Nothing counts toward your return until you confirm it. Correct anything the model got
            wrong — your edits are what get saved.
          </p>
        </div>
      </div>
    </div>
  );
}
