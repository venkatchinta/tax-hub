import { useState } from 'react';
import { api } from '../lib/api';
import { Button, Notice } from './Primitives';

export default function LockScreen({ authStatus, onUnlocked }) {
  const [passphrase, setPassphrase] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!passphrase) return;
    setBusy(true);
    setError(null);
    try {
      await api.authUnlock({ passphrase });
      setPassphrase('');
      onUnlocked?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const unlockWithKeychain = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.authUnlock({ use_keychain: true });
      setPassphrase('');
      onUnlocked?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex h-screen items-center justify-center bg-ink px-6">
      <div className="w-full max-w-md rounded-sm border border-paper/15 bg-paper p-7 shadow-xl">
        <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-ink/50">
          Tax Document Hub · Locked
        </p>
        <h1 className="mt-1 text-[22px] font-medium tracking-tight text-ink">
          Unlock your tax vault
        </h1>
        <p className="mt-1.5 text-[13px] leading-relaxed text-ink/60">
          {authStatus?.vault_encryption_enabled
            ? 'Your stored documents and receipts are encrypted at rest with AES-256-GCM. Enter your passphrase to derive the decryption key in memory.'
            : 'Enter your passphrase to unlock local tax records and resume your session.'}
        </p>

        {error && (
          <div className="mt-4">
            <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>
          </div>
        )}

        <form onSubmit={submit} className="mt-5 space-y-4">
          <label className="block">
            <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
              Passphrase
            </span>
            <input
              type="password"
              autoFocus
              autoComplete="current-password"
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
              placeholder="Enter passphrase"
              className="w-full rounded-sm border border-rule bg-paper px-3 py-2 text-[14px] text-ink outline-none focus:border-ledger"
            />
          </label>

          <div className="flex items-center justify-between gap-2">
            {authStatus?.keychain_unlock_enabled ? (
              <Button type="button" variant="quiet" onClick={unlockWithKeychain} disabled={busy}>
                Unlock with OS Keychain
              </Button>
            ) : (
              <span />
            )}
            <Button type="submit" disabled={busy || !passphrase}>
              {busy ? 'Unlocking…' : 'Unlock'}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
