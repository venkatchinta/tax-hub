import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Button, Notice } from './Primitives';

const FALLBACK_PRESETS = [
  {
    preset: 'lmstudio',
    label: 'LM Studio',
    provider: 'openai_compatible',
    base_url: 'http://127.0.0.1:1234/v1',
    extract_model: '',
    classify_model: '',
    vision_model: '',
    embed_model: '',
    notes: 'LM Studio Local Server on port 1234 (/v1). Leave role models blank to use the active loaded model.',
  },
  {
    preset: 'ollama',
    label: 'Ollama (native)',
    provider: 'ollama',
    base_url: 'http://127.0.0.1:11434',
    extract_model: 'qwen2.5:7b-instruct-q4_K_M',
    classify_model: 'llama3.2:3b',
    vision_model: 'qwen2-vl:7b',
    embed_model: 'nomic-embed-text',
    notes: 'Native Ollama API on port 11434.',
  },
  {
    preset: 'llamacpp',
    label: 'llama.cpp server',
    provider: 'openai_compatible',
    base_url: 'http://127.0.0.1:8080/v1',
    extract_model: '',
    classify_model: '',
    vision_model: '',
    embed_model: '',
    notes: 'llama-server OpenAI-compatible API on port 8080.',
  },
  {
    preset: 'vllm',
    label: 'vLLM (local)',
    provider: 'openai_compatible',
    base_url: 'http://127.0.0.1:8000/v1',
    extract_model: '',
    classify_model: '',
    vision_model: '',
    embed_model: '',
    notes: 'Local vLLM OpenAI-compatible server on port 8000.',
  },
  {
    preset: 'jan',
    label: 'Jan (local)',
    provider: 'openai_compatible',
    base_url: 'http://127.0.0.1:1337/v1',
    extract_model: '',
    classify_model: '',
    vision_model: '',
    embed_model: '',
    notes: 'Jan Local API Server on port 1337.',
  },
  {
    preset: 'custom_local',
    label: 'Custom local',
    provider: 'openai_compatible',
    base_url: 'http://127.0.0.1:1234/v1',
    extract_model: '',
    classify_model: '',
    vision_model: '',
    embed_model: '',
    notes: 'Any OpenAI-compatible server bound to 127.0.0.1, localhost, or [::1].',
  },
];

export default function ModelSettingsModal({ onClose, onSaved }) {
  const [presets, setPresets] = useState(FALLBACK_PRESETS);
  const [form, setForm] = useState(null);
  const [status, setStatus] = useState(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    api.llmSettings()
      .then((res) => {
        if (!active) return;
        if (res.presets?.length) setPresets(res.presets);
        setForm(res.config);
        setStatus(res.status);
      })
      .catch((err) => {
        if (active) setError(err.message);
      });
    return () => { active = false; };
  }, []);

  const applyPreset = (preset) => {
    setError(null);
    setStatus(null);
    setForm((prev) => ({
      ...(prev || {}),
      preset: preset.preset,
      provider: preset.provider,
      base_url: preset.base_url,
      extract_model: preset.extract_model,
      classify_model: preset.classify_model,
      vision_model: preset.vision_model,
      embed_model: preset.embed_model,
      api_key: '',
    }));
  };

  const runTest = async () => {
    if (!form) return;
    setTesting(true);
    setError(null);
    try {
      const res = await api.testLlmSettings(form);
      setStatus(res);
    } catch (err) {
      setStatus(null);
      setError(err.message);
    } finally {
      setTesting(false);
    }
  };

  const save = async (e) => {
    e.preventDefault();
    if (!form) return;
    setSaving(true);
    setError(null);
    try {
      await api.saveLlmSettings(form);
      onSaved?.();
      onClose?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const discovered = status?.models_available || [];
  const activePresetMeta = presets.find((p) => p.preset === form?.preset);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/60 p-4">
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-sm border border-rule bg-paper shadow-xl">
        <header className="flex items-center justify-between border-b border-rule px-6 py-4">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-ink/45">
              Local-only inference
            </p>
            <h2 className="mt-0.5 text-[18px] font-medium text-ink">Model server settings</h2>
          </div>
          <Button variant="quiet" onClick={onClose}>Close</Button>
        </header>

        <form onSubmit={save} className="space-y-5 px-6 py-5">
          {error && (
            <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>
          )}

          {!form ? (
            <p className="text-[13px] text-ink/55">Loading current model configuration…</p>
          ) : (
            <>
              <div>
                <span className="mb-2 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                  Local server preset
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {presets.map((p) => (
                    <button
                      type="button"
                      key={p.preset}
                      onClick={() => applyPreset(p)}
                      className={`rounded-sm px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] transition-colors ${
                        form.preset === p.preset
                          ? 'bg-ink text-paper'
                          : 'border border-rule text-ink/70 hover:text-ink'
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
                {activePresetMeta?.notes && (
                  <p className="mt-2 text-[12px] text-ink/55">{activePresetMeta.notes}</p>
                )}
              </div>

              <div className="grid grid-cols-3 gap-3">
                <label className="col-span-2 block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Server URL (localhost / 127.0.0.1 / [::1] only)
                  </span>
                  <input
                    value={form.base_url}
                    onChange={(e) => setForm((f) => ({ ...f, base_url: e.target.value }))}
                    placeholder="http://127.0.0.1:1234/v1"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[13px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    API protocol
                  </span>
                  <select
                    value={form.provider}
                    onChange={(e) => setForm((f) => ({ ...f, provider: e.target.value }))}
                    className="w-full rounded-sm border border-rule bg-paper px-2.5 py-2 text-[13px] text-ink outline-none focus:border-ledger"
                  >
                    <option value="openai_compatible">OpenAI-compatible (/v1)</option>
                    <option value="ollama">Ollama native (/api)</option>
                  </select>
                </label>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-sm border border-rule bg-canvas/60 px-3.5 py-2.5">
                <div className="min-w-0 text-[12px]">
                  {status ? (
                    status.reachable ? (
                      <p className="text-verified">
                        Connected to <span className="font-mono">{status.base_url}</span> ·{' '}
                        {discovered.length} model{discovered.length === 1 ? '' : 's'} available
                      </p>
                    ) : (
                      <p className="text-amber">
                        Not reachable at <span className="font-mono">{status.base_url}</span>
                        {status.error ? ` (${status.error})` : ''}
                      </p>
                    )
                  ) : (
                    <p className="text-ink/55">Test connection to discover loaded models.</p>
                  )}
                </div>
                <Button type="button" variant="quiet" onClick={runTest} disabled={testing}>
                  {testing ? 'Testing…' : 'Test & fetch models'}
                </Button>
              </div>

              <datalist id="taxhub-discovered-models">
                {discovered.map((m) => <option key={m} value={m} />)}
              </datalist>

              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Extraction model
                  </span>
                  <input
                    list="taxhub-discovered-models"
                    value={form.extract_model}
                    onChange={(e) => setForm((f) => ({ ...f, extract_model: e.target.value }))}
                    placeholder={form.provider === 'openai_compatible' ? 'Auto (active loaded model)' : 'qwen2.5:7b-instruct-q4_K_M'}
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Classification model (optional)
                  </span>
                  <input
                    list="taxhub-discovered-models"
                    value={form.classify_model}
                    onChange={(e) => setForm((f) => ({ ...f, classify_model: e.target.value }))}
                    placeholder="Same as extraction model"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Vision / OCR model (optional)
                  </span>
                  <input
                    list="taxhub-discovered-models"
                    value={form.vision_model}
                    onChange={(e) => setForm((f) => ({ ...f, vision_model: e.target.value }))}
                    placeholder="Same as extraction model"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Embedding model (optional)
                  </span>
                  <input
                    list="taxhub-discovered-models"
                    value={form.embed_model}
                    onChange={(e) => setForm((f) => ({ ...f, embed_model: e.target.value }))}
                    placeholder="Leave blank to disable search"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
              </div>

              {form.provider === 'openai_compatible' && (
                <label className="block">
                  <span className="mb-1 block text-[11px] uppercase tracking-[0.09em] text-ink/60">
                    Local API key (optional — only if your local server requires a header)
                  </span>
                  <input
                    type="password"
                    autoComplete="off"
                    value={form.api_key}
                    onChange={(e) => setForm((f) => ({ ...f, api_key: e.target.value }))}
                    placeholder="Leave blank for LM Studio default"
                    className="w-full rounded-sm border border-rule bg-paper px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-ledger"
                  />
                </label>
              )}

              <p className="text-[12px] leading-relaxed text-ink/50">
                Remote or cloud URLs are strictly blocked by the backend. Only loopback endpoints
                (<code className="font-mono">127.0.0.1</code>, <code className="font-mono">localhost</code>,{' '}
                <code className="font-mono">[::1]</code>) are allowed so tax documents never leave this machine.
              </p>

              <div className="flex justify-end gap-2 border-t border-rule pt-4">
                <Button type="button" variant="quiet" onClick={onClose}>Cancel</Button>
                <Button type="submit" disabled={saving}>
                  {saving ? 'Saving…' : 'Save settings'}
                </Button>
              </div>
            </>
          )}
        </form>
      </div>
    </div>
  );
}
