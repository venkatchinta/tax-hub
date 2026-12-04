import { useCallback, useEffect, useState } from 'react';
import { api } from './lib/api';
import Setup from './pages/Setup';
import Dashboard from './pages/Dashboard';
import DocumentReview from './pages/DocumentReview';
import RentalExpenses from './pages/RentalExpenses';
import ScheduleESummary from './pages/ScheduleESummary';
import Crypto from './pages/Crypto';
import Carryforwards from './pages/Carryforwards';
import Issues from './pages/Issues';
import Package from './pages/Package';
import ModelSettingsModal from './components/ModelSettingsModal';

export default function App() {
  const [health, setHealth] = useState(null);
  const [year, setYear] = useState(null);
  const [years, setYears] = useState([]);
  const [view, setView] = useState('loading');
  const [documentId, setDocumentId] = useState(null);
  const [bootError, setBootError] = useState(null);
  const [hasRentals, setHasRentals] = useState(false);
  const [hasCrypto, setHasCrypto] = useState(false);
  const [gate, setGate] = useState(null);
  const [showModels, setShowModels] = useState(false);

  const boot = useCallback(async () => {
    try {
      const [h, y] = await Promise.all([api.health(), api.years()]);
      setHealth(h);
      setYears(y.years);
      const active = y.years[0] ?? y.default_year;
      setYear(active);
      try {
        const profile = await api.getProfile(active);
        setHasRentals((profile.rentals || []).length > 0);
        setHasCrypto(Boolean(profile.has_crypto) || (profile.crypto_exchanges || []).length > 0);
        api.readiness(active).then(setGate).catch(() => setGate(null));
        setView((v) => (v === 'loading' || v === 'setup' ? 'dashboard' : v));
      } catch {
        setView('setup');
      }
    } catch (err) {
      setBootError(err.message);
      setView('error');
    }
  }, []);

  useEffect(() => { boot(); }, [boot]);

  const openDocument = (id) => { setDocumentId(id); setView('review'); };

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
          <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-paper/40">
            local only
          </span>
        </div>
        <nav className="flex gap-1">
          {[
            ['dashboard', 'Documents'],
            ...(hasRentals ? [['expenses', 'Rental expenses']] : []),
            ...(hasCrypto ? [['crypto', 'Crypto']] : []),
            ['carryforwards', 'Carryforwards'],
            ['issues', gate?.blockers ? `Issues (${gate.blockers})` : 'Issues'],
            ['package', 'Package'],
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
            const ok = Boolean(llm?.reachable) && missingCount === 0;
            return (
              <button
                onClick={() => setShowModels(true)}
                title="Configure local model server (LM Studio, Ollama, llama.cpp, vLLM, Jan)"
                className={`rounded-sm border px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] transition-colors ${
                  ok
                    ? 'border-paper/20 text-paper/75 hover:border-paper/40 hover:text-paper'
                    : 'border-amber/50 text-amber hover:border-amber'
                }`}
              >
                {label}
                {!llm?.reachable
                  ? ' · offline'
                  : missingCount > 0
                    ? ` · ${missingCount} missing`
                    : ''}
              </button>
            );
          })()}
          <select
            value={year ?? ''}
            onChange={(e) => { setYear(Number(e.target.value)); setView('dashboard'); }}
            className="rounded-sm border border-paper/20 bg-transparent px-2 py-1 font-mono
              text-[12px] tabular-nums text-paper outline-none"
          >
            {(years.length ? years : [year]).map((y) => (
              <option key={y} value={y} className="text-ink">{y}</option>
            ))}
          </select>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto">
        {view === 'setup' && (
          <Setup
            year={year}
            health={health}
            onSaved={() => { boot(); setView('dashboard'); }}
            onOpenModelSettings={() => setShowModels(true)}
          />
        )}
        {view === 'dashboard' && (
          <Dashboard
            year={year}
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
            onChanged={boot}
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
      </main>

      {showModels && (
        <ModelSettingsModal
          onClose={() => setShowModels(false)}
          onSaved={() => boot()}
        />
      )}
    </div>
  );
}
