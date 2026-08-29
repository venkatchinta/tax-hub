// Shared UI pieces. The FormBox is the app's signature element: extracted fields
// are rendered as the boxed, numbered cells they came from on the source form.

export function FormBox({ boxLabel, label, children, state = 'neutral', hint }) {
  const borders = {
    neutral: 'border-rule',
    review: 'border-amber ring-1 ring-amber/25',
    verified: 'border-verified',
    empty: 'border-dashed border-rule/70',
  };
  return (
    <label className={`relative block rounded-sm border bg-paper px-3 pb-2 pt-4 ${borders[state]}`}>
      {boxLabel && (
        <span className="absolute left-2 top-1 font-mono text-[9px] uppercase tracking-[0.14em] text-ink/45">
          {boxLabel}
        </span>
      )}
      <span className="block text-[11px] uppercase tracking-[0.09em] text-ink/60">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[11px] text-ink/50">{hint}</span>}
    </label>
  );
}

export function Amount({ value, onChange, readOnly }) {
  return (
    <input
      type="text"
      inputMode="decimal"
      value={value ?? ''}
      readOnly={readOnly}
      onChange={(e) => onChange?.(e.target.value)}
      placeholder="—"
      className="w-full bg-transparent font-mono text-[15px] tabular-nums text-ink outline-none placeholder:text-ink/25 focus:ring-0"
    />
  );
}

export function Button({ children, variant = 'primary', className = '', ...props }) {
  const styles = {
    primary: 'bg-ledger text-paper hover:bg-ledger/90 disabled:bg-ledger/40',
    quiet: 'border border-rule bg-paper text-ink hover:border-ink/40 disabled:text-ink/30',
    danger: 'border border-danger/40 bg-paper text-danger hover:bg-danger/5',
  };
  return (
    <button
      className={`rounded-sm px-3.5 py-2 text-[13px] font-medium transition-colors
        focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2
        focus-visible:outline-ledger disabled:cursor-not-allowed ${styles[variant]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}

export function StatusTag({ status }) {
  const map = {
    verified: ['Verified', 'bg-verified/10 text-verified border-verified/30'],
    extracted: ['Needs review', 'bg-amber/10 text-amber border-amber/30'],
    received: ['Received', 'bg-ledger/10 text-ledger border-ledger/30'],
    expected: ['Expected', 'bg-ink/5 text-ink/55 border-rule'],
    error: ['Could not read', 'bg-danger/10 text-danger border-danger/30'],
    not_expected: ['Not expected', 'bg-ink/5 text-ink/35 border-rule'],
  };
  const [text, classes] = map[status] || [status, 'bg-ink/5 text-ink/55 border-rule'];
  return (
    <span
      className={`inline-block whitespace-nowrap rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.1em] ${classes}`}
    >
      {text}
    </span>
  );
}

export function ReadinessBar({ readiness }) {
  const pct = readiness?.readiness_pct ?? 0;
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between">
        <span className="font-mono text-[11px] uppercase tracking-[0.14em] text-paper/55">
          Ready to file
        </span>
        <span className="font-mono text-[26px] tabular-nums leading-none text-paper">{pct}%</span>
      </div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-paper/15">
        <div
          className="h-full bg-verified transition-[width] duration-500 motion-reduce:transition-none"
          style={{ width: `${pct}%` }}
        />
      </div>
      <p className="font-mono text-[11px] tabular-nums text-paper/50">
        {readiness?.verified ?? 0} verified · {readiness?.outstanding ?? 0} outstanding ·{' '}
        {readiness?.expected ?? 0} expected
      </p>
    </div>
  );
}

export function Empty({ title, children }) {
  return (
    <div className="rounded-sm border border-dashed border-rule px-6 py-10 text-center">
      <p className="text-[14px] text-ink">{title}</p>
      {children && <p className="mt-1.5 text-[13px] text-ink/55">{children}</p>}
    </div>
  );
}

export function Notice({ tone = 'info', title, children, onDismiss }) {
  const tones = {
    info: 'border-ledger/30 bg-ledger/5',
    warn: 'border-amber/40 bg-amber/5',
    error: 'border-danger/40 bg-danger/5',
  };
  return (
    <div className={`rounded-sm border px-3.5 py-3 ${tones[tone]}`}>
      <div className="flex items-start justify-between gap-3">
        <div>
          {title && <p className="text-[13px] font-medium text-ink">{title}</p>}
          <div className="text-[13px] leading-relaxed text-ink/75">{children}</div>
        </div>
        {onDismiss && (
          <button
            onClick={onDismiss}
            className="shrink-0 font-mono text-[11px] uppercase tracking-wider text-ink/45 hover:text-ink"
          >
            Dismiss
          </button>
        )}
      </div>
    </div>
  );
}

export function humanizeField(key) {
  return key
    .replace(/_box(\d+[a-z]?)$/i, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function boxNumber(key) {
  const match = key.match(/_box(\d+[a-z]?)$/i);
  return match ? `Box ${match[1]}` : null;
}
