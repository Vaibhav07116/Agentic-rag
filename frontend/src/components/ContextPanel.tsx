import { useEffect, useRef } from "react";

import { ArrowUpRight, Layers } from "./Icons";
import type { MarkerRef } from "./CitationText";

interface Props {
  refs: MarkerRef[];
  activeMarker: number | null;
  onSelect: (marker: number) => void;
  documentsRetrieved: number | null;
  streaming: boolean;
}

const SOURCE_DOT: Record<string, string> = {
  gmail: "bg-rose-400",
  notion: "bg-neutral-300",
  jira: "bg-sky-400",
  notes: "bg-emerald-400",
  upload: "bg-amber-400",
};

function dotClass(source: string): string {
  return SOURCE_DOT[source] ?? "bg-neutral-500";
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
    <aside className="hidden w-[320px] shrink-0 flex-col border-l border-line bg-panel/60 lg:flex">
      <div className="border-b border-line px-4 py-4">
        <div className="flex items-center justify-between">
          <h2 className="font-mono text-[10px] uppercase tracking-[0.18em] text-neutral-500">
            Sources
          </h2>
          <span className="rounded border border-line bg-surface px-1.5 py-0.5 font-mono text-[9px] text-neutral-500">
            {refs.length}
          </span>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-neutral-600">
          {streaming
            ? "Retrieved before the answer was written."
            : documentsRetrieved !== null
              ? `${documentsRetrieved} document chunks retrieved for the last answer.`
              : "Citations for the selected answer appear here."}
        </p>
      </div>

      <div ref={listRef} className="flex-1 space-y-1.5 overflow-y-auto p-3">
        {refs.length === 0 && (
          <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-neutral-600">
              <Layers className="h-4.5 w-4.5" />
            </div>
            <p className="mt-3 text-xs text-neutral-600">No sources yet</p>
            <p className="mt-1 text-[11px] leading-relaxed text-neutral-700">
              Ask a question to see the evidence behind the answer.
            </p>
          </div>
        )}

        {refs.map((ref) => {
          const active = activeMarker === ref.marker;
          return (
            <button
              key={`${ref.marker}-${ref.title}`}
              data-marker={ref.marker}
              onClick={() => onSelect(ref.marker)}
              className={`group w-full rounded-xl border p-3 text-left transition ${
                active
                  ? "border-neutral-600 bg-white/[0.05]"
                  : "border-line bg-surface/40 hover:border-neutral-800 hover:bg-surface"
              }`}
            >
              <div className="flex items-center gap-2">
                <span
                  className={`flex h-5 min-w-5 items-center justify-center rounded-[5px] font-mono text-[10px] font-medium ${
                    active
                      ? "bg-white text-black"
                      : "bg-white/[0.06] text-neutral-400"
                  }`}
                >
                  {ref.marker}
                </span>
                <span className={`h-1.5 w-1.5 rounded-full ${dotClass(ref.source)}`} />
                <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-neutral-500">
                  {ref.source}
                </span>
                <ArrowUpRight className="ml-auto h-3 w-3 text-neutral-700 opacity-0 transition group-hover:opacity-100" />
              </div>
              <p className="mt-2.5 line-clamp-3 text-[12px] leading-relaxed text-neutral-400 transition group-hover:text-neutral-300">
                {ref.title}
              </p>
              {ref.uri && (
                <p className="mt-2 truncate font-mono text-[9px] text-neutral-700">
                  {ref.uri}
                </p>
              )}
            </button>
          );
        })}
      </div>
    </aside>
  );
}
