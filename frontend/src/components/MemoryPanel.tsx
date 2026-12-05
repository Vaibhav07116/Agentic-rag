import { useEffect, useState, type FormEvent } from "react";

import Drawer from "./Drawer";
import { Brain, Trash } from "./Icons";
import { addFact, deleteFact, listFacts } from "../lib/api";
import type { Fact } from "../lib/types";

interface Props {
  open: boolean;
  onClose: () => void;
}

const FIELD =
  "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-neutral-100 outline-none transition placeholder:text-neutral-600 focus:border-neutral-600 focus:ring-2 focus:ring-white/5";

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

  return (
    <Drawer
      open={open}
      onClose={onClose}
      closeLabel="Close memory"
      icon={<Brain className="h-4.5 w-4.5" />}
      title="Long-term memory"
      description="Facts are injected into every answer prompt."
      footer={
        <form onSubmit={save} className="space-y-2">
          <input
            value={key}
            onChange={(event) => setKey(event.target.value)}
            placeholder="key, e.g. staging.region"
            className={FIELD}
          />
          <textarea
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="value, e.g. The staging cluster runs in eu-west-1."
            rows={2}
            className={`${FIELD} resize-none`}
          />
          {error && <p className="text-xs text-rose-300">{error}</p>}
          <button
            type="submit"
            disabled={busy || !key.trim() || !value.trim()}
            className="w-full rounded-lg bg-white px-3 py-2 text-[13px] font-medium text-black transition hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-raised disabled:text-neutral-600"
          >
            {busy ? "Saving…" : "Remember this"}
          </button>
        </form>
      }
    >
      <div className="space-y-1.5">
        {facts.length === 0 && (
          <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-neutral-600">
              <Brain className="h-4.5 w-4.5" />
            </div>
            <p className="mt-3 text-xs text-neutral-600">Nothing remembered yet</p>
            <p className="mt-1 max-w-[240px] text-[11px] leading-relaxed text-neutral-700">
              Add something like “staging runs in eu-west-1” and it will be
              available to every answer.
            </p>
          </div>
        )}

        {facts.map((fact) => (
          <div
            key={fact.key}
            className="group rounded-xl border border-line bg-surface/60 p-3 transition hover:border-neutral-800"
          >
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <p className="font-mono text-[9px] uppercase tracking-[0.14em] text-neutral-500">
                  {fact.key}
                </p>
                <p className="mt-1.5 text-[13px] leading-relaxed text-neutral-300">
                  {fact.value}
                </p>
              </div>
              <button
                onClick={() => remove(fact.key)}
                disabled={busy}
                title="Delete fact"
                aria-label="Delete fact"
                className="rounded-md p-1 text-neutral-600 opacity-0 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:opacity-100"
              >
                <Trash className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>
    </Drawer>
  );
}
