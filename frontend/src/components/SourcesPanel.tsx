import { useEffect, useRef } from "react";

import type { MarkerRef } from "./CitationText";

interface Props {
  refs: MarkerRef[];
  activeMarker: number | null;
  onSelect: (marker: number) => void;
  documentsRetrieved: number | null;
  streaming: boolean;
}

const SOURCE_STYLES: Record<string, string> = {
  gmail: "bg-rose-500/15 text-rose-300 ring-rose-400/20",
  notion: "bg-slate-500/15 text-slate-300 ring-slate-400/20",
  jira: "bg-sky-500/15 text-sky-300 ring-sky-400/20",
  notes: "bg-emerald-500/15 text-emerald-300 ring-emerald-400/20",
  upload: "bg-amber-500/15 text-amber-300 ring-amber-400/20",
};

function sourceStyle(source: string): string {
  return SOURCE_STYLES[source] ?? "bg-indigo-500/15 text-indigo-300 ring-indigo-400/20";
}

export default function SourcesPanel({
  refs,
  activeMarker,
  onSelect,
  documentsRetrieved,
  streaming,
}: Props) {
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (activeMarker === null) return;
    const card = listRef.current?.querySelector<HTMLElement>(`[data-marker="${activeMarker}"]`);
    card?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [activeMarker]);

  return (
    <aside className="hidden w-80 shrink-0 flex-col border-l border-white/10 bg-slate-950/60 lg:flex">
      <div className="border-b border-white/10 px-5 py-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-medium uppercase tracking-wider text-slate-500">
            Sources
          </h2>
          {refs.length > 0 && (
            <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-500">
              {refs.length}
            </span>
          )}
        </div>
        <p className="mt-1 text-[11px] leading-relaxed text-slate-600">
          {streaming
            ? "Retrieved before the answer was written."
            : documentsRetrieved !== null
              ? `${documentsRetrieved} document chunks retrieved for the last answer.`
              : "Citations for the selected answer appear here."}
        </p>
      </div>

      <div ref={listRef} className="flex-1 space-y-2 overflow-y-auto p-3">
        {refs.length === 0 && (
          <p className="px-2 py-6 text-center text-xs leading-relaxed text-slate-600">
            No sources yet. Ask a question about the demo workspace.
          </p>
        )}

        {refs.map((ref) => {
          const active = activeMarker === ref.marker;
          return (
            <button
              key={`${ref.marker}-${ref.title}`}
              data-marker={ref.marker}
              onClick={() => onSelect(ref.marker)}
              className={`w-full rounded-xl border p-3 text-left transition ${
                active
                  ? "border-indigo-400/50 bg-indigo-500/10"
                  : "border-white/10 bg-slate-900/50 hover:border-white/20 hover:bg-slate-900"
              }`}
            >
              <div className="flex items-center gap-2">
                <span className="flex h-5 min-w-5 items-center justify-center rounded bg-white/10 px-1 text-[10px] font-semibold text-slate-300">
                  {ref.marker}
                </span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ring-1 ${sourceStyle(ref.source)}`}
                >
                  {ref.source}
                </span>
              </div>
              <p className="mt-2 line-clamp-3 text-xs leading-relaxed text-slate-300">
                {ref.title}
              </p>
              {ref.uri && (
                <p className="mt-2 truncate text-[10px] text-slate-600">{ref.uri}</p>
              )}
            </button>
          );
        })}
      </div>
    </aside>
  );
}
