import { useCallback, useEffect, useState } from 'react';
import { api } from './lib/api';
import Setup from './pages/Setup';
import Dashboard from './pages/Dashboard';
import DocumentReview from './pages/DocumentReview';
import RentalExpenses from './pages/RentalExpenses';
import ScheduleESummary from './pages/ScheduleESummary';
import Crypto from './pages/Crypto';
import Carryforwards from './pages/Carryforwards';
import Forecast from './pages/Forecast';
import Issues from './pages/Issues';
import Package from './pages/Package';
import Settings from './pages/Settings';
import LockScreen from './components/LockScreen';

export default function App() {
  const [health, setHealth] = useState(null);
  const [authStatus, setAuthStatus] = useState(null);
  const [year, setYear] = useState(null);
  const [years, setYears] = useState([]);
  const [configuredYears, setConfiguredYears] = useState([]);
  const [currentCalendarYear, setCurrentCalendarYear] = useState(new Date().getFullYear());
  const [defaultYear, setDefaultYear] = useState(new Date().getFullYear() - 1);
  const [view, setView] = useState('loading');
  const [documentId, setDocumentId] = useState(null);
  const [bootError, setBootError] = useState(null);
  const [hasRentals, setHasRentals] = useState(false);
  const [hasCrypto, setHasCrypto] = useState(false);
  const [gate, setGate] = useState(null);

  const loadYear = useCallback(async (activeYear, forceDashboard = false) => {
    setYear(activeYear);
    try {
      const profile = await api.getProfile(activeYear);
      setHasRentals((profile.rentals || []).length > 0);
      setHasCrypto(Boolean(profile.has_crypto) || (profile.crypto_exchanges || []).length > 0);
      api.readiness(activeYear).then(setGate).catch(() => setGate(null));
      setView((v) => (forceDashboard || v === 'loading' || v === 'setup' ? 'dashboard' : v));
    } catch {
      setHasRentals(false);
      setHasCrypto(false);
      setGate(null);
      setView('setup');
    }
  }, []);

  const boot = useCallback(async (preferredYear = null) => {
    try {
      const st = await api.authStatus();
      setAuthStatus(st);
      if (st.locked) {
        setView('locked');
        return;
      }
      const [h, y] = await Promise.all([api.health(), api.years()]);
      setHealth(h);
      const selectable = y.years?.length ? y.years : [y.default_year];
      setYears(selectable);
      setConfiguredYears(y.configured_years || []);
      if (y.current_year) setCurrentCalendarYear(y.current_year);
      if (y.default_year) setDefaultYear(y.default_year);
      const active = preferredYear ?? y.default_year ?? selectable[0];
      await loadYear(active, preferredYear !== null);
    } catch (err) {
      setBootError(err.message);
      setView('error');
    }
  }, [loadYear]);

  useEffect(() => { boot(); }, [boot]);

  useEffect(() => {
    const onLocked = () => {
      api.authStatus().then(setAuthStatus).catch(() => {});
      setView('locked');
    };
    window.addEventListener('taxhub:locked', onLocked);
    return () => window.removeEventListener('taxhub:locked', onLocked);
  }, []);

  const lockNow = async () => {
    try {
      const res = await api.authLock();
      setAuthStatus(res.status);
    } catch (_) { /* still show lock screen */ }
    setView('locked');
  };

  const openDocument = (id) => { setDocumentId(id); setView('review'); };

  if (view === 'locked') {
    return (
      <LockScreen
        authStatus={authStatus}
        onUnlocked={() => boot(year)}
      />
    );
  }

  if (view === 'loading') {
    return (
      <div className="flex h-screen items-center justify-center bg-ink">
        <p className="font-mono text-[12px] uppercase tracking-[0.2em] text-paper/50">
          Starting local services
        </p>
      </div>
    );
  }

  if (view === 'error') {
    return (
      <div className="flex h-screen items-center justify-center bg-ink px-8">
        <div className="max-w-md text-center">
          <p className="text-[16px] text-paper">The local service is not responding.</p>
          <p className="mt-2 text-[14px] leading-relaxed text-paper/60">{bootError}</p>
          <p className="mt-4 font-mono text-[12px] text-paper/45">
            Check that Python dependencies are installed, then restart the app.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col bg-canvas text-ink">
      <header className="flex items-center justify-between border-b border-rule bg-ink px-6 py-2.5">
        <div className="flex items-baseline gap-3">
          <span className="text-[14px] font-medium tracking-tight text-paper">Tax Document Hub</span>
          <span
            className={`font-mono text-[10px] uppercase tracking-[0.16em] ${
              health?.llm?.is_cloud ? 'text-amber' : 'text-paper/40'
            }`}
          >
            {health?.llm?.is_cloud
              ? (health?.llm?.hybrid_local_enabled ? 'hybrid cloud' : 'cloud opt-in')
              : 'local only'}
          </span>
        </div>
        <nav className="flex gap-1">
          {[
            ['dashboard', 'Documents'],
            ...(hasRentals ? [['expenses', 'Rental expenses']] : []),
            ...(hasCrypto ? [['crypto', 'Crypto']] : []),
            ['carryforwards', 'Carryforwards'],
            ['forecast', 'Forecast'],
            ['issues', gate?.blockers ? `Issues (${gate.blockers})` : 'Issues'],
            ['package', 'Package'],
            ['settings', 'Settings'],
          ].map(([value, label]) => (
            <button
              key={value}
              onClick={() => setView(value)}
              className={`rounded-sm px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.1em] transition-colors
                ${
                  view === value || (value === 'expenses' && view === 'schedule-e')
                    ? 'bg-paper/15 text-paper'
                    : 'text-paper/50 hover:text-paper/80'
                }`}
            >
              {label}
            </button>
          ))}
        </nav>

        <div className="flex items-center gap-3">
          {(() => {
            const llm = health?.llm || health?.ollama;
            const missingCount = llm?.models_missing?.length || 0;
            const label = health?.llm?.label || 'Model server';
            const isCloud = Boolean(health?.llm?.is_cloud);
            const ok = Boolean(llm?.reachable) && missingCount === 0;
            return (
              <button
                onClick={() => setView('settings')}
                title="Open Settings to configure LM Studio, Ollama, Google Gemini, or Anthropic Claude"
                className={`rounded-sm border px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] transition-colors ${
                  isCloud
                    ? 'border-amber/60 text-amber hover:border-amber'
                    : ok
                      ? 'border-paper/20 text-paper/75 hover:border-paper/40 hover:text-paper'
                      : 'border-amber/50 text-amber hover:border-amber'
                }`}
              >
                {isCloud ? 'CLOUD · ' : ''}
                {label}
                {!llm?.reachable
                  ? ' · offline'
                  : missingCount > 0
                    ? ` · ${missingCount} missing`
                    : ''}
              </button>
            );
          })()}
          {authStatus?.auth_enabled && (
            <button
              onClick={lockNow}
              title="Lock Tax Document Hub now"
              className="rounded-sm border border-paper/20 px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] text-paper/75 hover:border-paper/40 hover:text-paper"
            >
              Lock
            </button>
          )}
          <select
            value={year ?? ''}
            onChange={(e) => loadYear(Number(e.target.value), true)}
            aria-label="Select tax year"
            className="rounded-sm border border-paper/20 bg-transparent px-2 py-1 font-mono
              text-[12px] tabular-nums text-paper outline-none"
          >
            {(years.length ? years : [year]).map((y) => {
              const isConfigured = configuredYears.includes(y);
              const tag =
                y === currentCalendarYear
                  ? 'current'
                  : y < defaultYear
                    ? (isConfigured ? 'archive ✓' : 'past return')
                    : (isConfigured ? 'active ✓' : '');
              return (
                <option key={y} value={y} className="text-ink">
                  {tag ? `${y} · ${tag}` : y}
                </option>
              );
            })}
          </select>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto">
        {view === 'setup' && (
          <Setup
            year={year}
            defaultYear={defaultYear}
            currentCalendarYear={currentCalendarYear}
            health={health}
            onSaved={() => boot(year)}
            onOpenModelSettings={() => setView('settings')}
          />
        )}
        {view === 'dashboard' && (
          <Dashboard
            year={year}
            defaultYear={defaultYear}
            currentCalendarYear={currentCalendarYear}
            health={health}
            onOpenDocument={openDocument}
            onEditProfile={() => setView('setup')}
            onOpenIssues={() => setView('issues')}
          />
        )}
        {view === 'review' && (
          <DocumentReview
            documentId={documentId}
            onBack={() => setView('dashboard')}
            onChanged={() => boot(year)}
          />
        )}
        {view === 'expenses' && (
          <RentalExpenses
            year={year}
            health={health}
            onOpenSummary={() => setView('schedule-e')}
          />
        )}
        {view === 'schedule-e' && (
          <ScheduleESummary year={year} onBack={() => setView('expenses')} />
        )}
        {view === 'crypto' && <Crypto year={year} />}
        {view === 'carryforwards' && <Carryforwards year={year} />}
        {view === 'forecast' && (
          <Forecast
            year={year}
            onOpenSetup={() => setView('setup')}
            onOpenSettings={() => setView('settings')}
          />
        )}
        {view === 'package' && (
          <Package year={year} onOpenIssues={() => setView('issues')} />
        )}
        {view === 'issues' && (
          <Issues
            year={year}
            onNavigate={(target, id) => {
              if (id != null) setDocumentId(id);
              setView(target);
            }}
          />
        )}
        {view === 'settings' && (
          <Settings year={year} onSaved={() => boot(year)} />
        )}
      </main>
    </div>
  );
}
