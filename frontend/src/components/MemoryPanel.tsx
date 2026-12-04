import { useEffect, useState, type FormEvent } from "react";

import { addFact, deleteFact, listFacts } from "../lib/api";
import type { Fact } from "../lib/types";

interface Props {
  open: boolean;
  onClose: () => void;
}

export default function MemoryPanel({ open, onClose }: Props) {
  const [facts, setFacts] = useState<Fact[]>([]);
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    listFacts()
      .then(setFacts)
      .catch((cause: unknown) =>
        setError(cause instanceof Error ? cause.message : "Could not load memory."),
      );
  }, [open]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!key.trim() || !value.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await addFact(key.trim(), value.trim());
      setFacts(await listFacts());
      setKey("");
      setValue("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save the fact.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(factKey: string) {
    setBusy(true);
    setError(null);
    try {
      await deleteFact(factKey);
      setFacts((current) => current.filter((fact) => fact.key !== factKey));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete the fact.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <button
        aria-label="Close memory"
        onClick={onClose}
        className="absolute inset-0 bg-slate-950/70 backdrop-blur-sm"
      />
      <div className="relative flex h-full w-full max-w-md flex-col border-l border-white/10 bg-slate-950 shadow-2xl">
        <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-white">Long-term memory</h2>
            <p className="mt-1 text-xs text-slate-500">
              Facts are injected into every answer prompt.
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-2 text-slate-500 transition hover:bg-white/5 hover:text-slate-200"
          >
            ×
          </button>
        </div>

        <div className="flex-1 space-y-2 overflow-y-auto p-4">
          {facts.length === 0 && (
            <p className="px-1 py-6 text-center text-xs leading-relaxed text-slate-600">
              Nothing remembered yet. Add something like “staging runs in eu-west-1”.
            </p>
          )}
          {facts.map((fact) => (
            <div
              key={fact.key}
              className="group rounded-xl border border-white/10 bg-slate-900/60 p-3"
            >
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] font-medium uppercase tracking-wide text-indigo-300">
                    {fact.key}
                  </p>
                  <p className="mt-1 text-sm leading-relaxed text-slate-300">{fact.value}</p>
                </div>
                <button
                  onClick={() => remove(fact.key)}
                  disabled={busy}
                  title="Delete fact"
                  className="rounded p-1 text-slate-600 opacity-0 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:opacity-100"
                >
                  ×
                </button>
              </div>
            </div>
          ))}
        </div>

        <form onSubmit={save} className="space-y-2 border-t border-white/10 p-4">
          <input
            value={key}
            onChange={(event) => setKey(event.target.value)}
            placeholder="key, e.g. staging.region"
            className="w-full rounded-lg border border-white/10 bg-slate-900/60 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/50"
          />
          <textarea
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="value, e.g. The staging cluster runs in eu-west-1."
            rows={2}
            className="w-full resize-none rounded-lg border border-white/10 bg-slate-900/60 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/50"
          />
          {error && <p className="text-xs text-rose-300">{error}</p>}
          <button
            type="submit"
            disabled={busy || !key.trim() || !value.trim()}
            className="w-full rounded-lg bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:opacity-50"
          >
            {busy ? "Saving…" : "Remember this"}
          </button>
        </form>
      </div>
    </div>
  );
}
