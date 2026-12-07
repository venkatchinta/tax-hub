import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import {
  Amount, Button, FormBox, Notice, StatusTag, boxNumber, humanizeField,
} from '../components/Primitives';

const DEFAULT_DOC_TYPES = [
  'tax_return_federal', 'tax_return_state', 'irs_transcript',
  'W-2', 'paystub', 'monthly_brokerage_statement',
  '1099-B', '1099-DA', '1099-DIV', '1099-INT', '1099-NEC', '1099-MISC', '1099-R',
  '1098', '1098-E', '1095-A', '5498-SA', '1099-SA', 'property_tax_statement',
  'hoa_statement', 'insurance_statement', 'charitable_receipt', 'vehicle_purchase',
  'foreign_account_statement', 'K-1',
  'in_form16', 'in_ais_26as', 'in_capital_gains', 'in_itr',
  'unknown',
];

export default function DocumentReview({ documentId, onBack, onChanged }) {
  const [doc, setDoc] = useState(null);
  const [docTypes, setDocTypes] = useState(DEFAULT_DOC_TYPES);
  const [fields, setFields] = useState({});
  const [docType, setDocType] = useState('');
  const [source, setSource] = useState('');
  const [fileUrl, setFileUrl] = useState(null);
  const [pdfPassword, setPdfPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [dismissedNotes, setDismissedNotes] = useState(false);

  useEffect(() => {
    let active = true;
    api.docTypes()
      .then((res) => { if (active && res?.doc_types?.length) setDocTypes(res.doc_types); })
      .catch(() => {});
    api.document(documentId).then((d) => {
      if (!active) return;
      setDoc(d);
      setFields(d.extracted || {});
      setDocType(d.doc_type || 'unknown');
      setSource(d.source || '');
      setPdfPassword('');
      setDismissedNotes(false);
    });
    api.fileUrl(documentId).then((u) => active && setFileUrl(u));
    return () => { active = false; };
  }, [documentId]);

  if (!doc) {
    return <div className="px-8 py-10 text-[14px] text-ink/55">Loading document…</div>;
  }

  const parseValue = (key, raw) => {
    if (typeof raw === 'boolean') return raw;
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
      const cleanFields = Object.fromEntries(
        Object.entries(fields).filter(([k]) => !k.startsWith('_')),
      );
      await api.saveFields(documentId, { fields: cleanFields, doc_type: docType, source: source || null });
      onChanged?.();
      onBack();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rerun = async (password = null) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.reextract(documentId, password);
      setDoc(updated);
      setFields(updated.extracted || {});
      setDocType(updated.doc_type || 'unknown');
      setSource(updated.source || '');
      setPdfPassword('');
      onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const unlockAndRead = async (e) => {
    e.preventDefault();
    if (!pdfPassword) return;
    const pwd = pdfPassword;
    setPdfPassword('');
    await rerun(pwd);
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
  const passwordRequired = Boolean(fields._password_required);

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
          <Button variant="quiet" onClick={() => rerun()} disabled={busy}>Read again</Button>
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

          {passwordRequired && (
            <div className="mb-4">
              <Notice tone="warn" title="Password-protected PDF">
                <p>
                  Enter the PDF password to unlock and extract this document locally. The password
                  is used once in memory and is never stored on disk or in logs.
                </p>
                <form onSubmit={unlockAndRead} className="mt-3 flex gap-2">
                  <input
                    type="password"
                    autoComplete="off"
                    value={pdfPassword}
                    onChange={(e) => setPdfPassword(e.target.value)}
                    placeholder="PDF password"
                    className="flex-1 rounded-sm border border-rule bg-paper px-2.5 py-1.5 text-[13px] text-ink
                      outline-none placeholder:text-ink/35 focus:border-ledger"
                  />
                  <Button type="submit" disabled={busy || !pdfPassword}>
                    {busy ? 'Unlocking…' : 'Unlock & read'}
                  </Button>
                </form>
              </Notice>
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
                {docTypes.map((t) => <option key={t} value={t}>{t}</option>)}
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
              {passwordRequired
                ? 'Unlock the PDF above to extract its fields.'
                : 'No fields were extracted. Change the document type above and read it again.'}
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
                  {typeof value === 'boolean' ? (
                    <div className="mt-1 flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={value}
                        onChange={(e) => setFields((f) => ({ ...f, [key]: e.target.checked }))}
                        className="h-4 w-4 accent-ledger"
                      />
                      <span className="font-mono text-[13px] text-ink">{value ? 'Yes' : 'No'}</span>
                    </div>
                  ) : (
                    <Amount
                      value={value}
                      onChange={(raw) => setFields((f) => ({ ...f, [key]: parseValue(key, raw) }))}
                    />
                  )}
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
