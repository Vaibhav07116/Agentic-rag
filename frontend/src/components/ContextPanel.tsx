import { useEffect, useMemo, useRef, useState } from "react";

import { ArrowUpRight, Check, FileText, Layers, Plus } from "./Icons";
import type { MarkerRef } from "./CitationText";
import type { DocumentSummary, Source } from "../lib/types";

interface Props {
  refs: MarkerRef[];
  retrieved: Source[];
  activeMarker: number | null;
  onSelect: (marker: number) => void;
  documentsRetrieved: number | null;
  streaming: boolean;
  documents: DocumentSummary[];
  documentsLoading: boolean;
  usedTitles: ReadonlySet<string>;
  onAddDocument: () => void;
}

type Tab = "sources" | "files";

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

function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

interface RetrievedGroup {
  key: string;
  source: string;
  title: string;
  uri: string;
  chunks: number;
}

export default function ContextPanel({
  refs,
  retrieved,
  activeMarker,
  onSelect,
  documentsRetrieved,
  streaming,
  documents,
  documentsLoading,
  usedTitles,
  onAddDocument,
}: Props) {
  const [tab, setTab] = useState<Tab>("sources");
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (tab !== "sources" || activeMarker === null) return;
    const card = listRef.current?.querySelector<HTMLElement>(`[data-marker="${activeMarker}"]`);
    card?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [activeMarker, tab]);

  // Retrieved chunks are grouped by file: five chunks of one PDF should read
  // as one document, not five identical cards.
  const uncited = useMemo(() => {
    const groups = new Map<string, RetrievedGroup>();
    for (const item of retrieved) {
      const key = `${item.source}|${item.title}|${item.uri}`;
      const current = groups.get(key);
      if (current) current.chunks += 1;
      else
        groups.set(key, {
          key,
          source: item.source,
          title: item.title || "(untitled)",
          uri: item.uri,
          chunks: 1,
        });
    }
    const citedKeys = new Set(refs.map((ref) => `${ref.source}|${ref.title}|${ref.uri}`));
    return [...groups.values()].filter((group) => !citedKeys.has(group.key));
  }, [retrieved, refs]);

  const usedDocuments = documents.filter((document) => usedTitles.has(document.title));
  const otherDocuments = documents.filter((document) => !usedTitles.has(document.title));
  const retrievedChunks = documentsRetrieved ?? retrieved.length;

  const subtitle =
    tab === "files"
      ? "Files in this chat. Private to your account."
      : streaming
        ? "Retrieving evidence before the answer is written."
        : documentsRetrieved !== null
          ? `${plural(retrievedChunks, "chunk")} retrieved · ${refs.length} cited in the last answer.`
          : "Citations for the selected answer appear here.";

  return (
    <aside className="hidden w-[320px] shrink-0 flex-col border-l border-line bg-panel/60 lg:flex">
      <div className="border-b border-line px-4 py-3.5">
        <div className="flex items-center gap-1 rounded-lg border border-line bg-surface/60 p-0.5">
          <button
            onClick={() => setTab("sources")}
            aria-pressed={tab === "sources"}
            className={`flex flex-1 items-center justify-center gap-1.5 rounded-[6px] px-2 py-1.5 font-mono text-[9px] uppercase tracking-[0.14em] transition ${
              tab === "sources"
                ? "bg-white text-black"
                : "text-neutral-500 hover:text-neutral-200"
            }`}
          >
            Sources
            <span
              className={`rounded px-1 text-[9px] ${
                tab === "sources" ? "bg-black/10 text-black/70" : "bg-white/[0.06] text-neutral-600"
              }`}
            >
              {refs.length}
            </span>
          </button>
          <button
            onClick={() => setTab("files")}
            aria-pressed={tab === "files"}
            className={`flex flex-1 items-center justify-center gap-1.5 rounded-[6px] px-2 py-1.5 font-mono text-[9px] uppercase tracking-[0.14em] transition ${
              tab === "files"
                ? "bg-white text-black"
                : "text-neutral-500 hover:text-neutral-200"
            }`}
          >
            Files
            <span
              className={`rounded px-1 text-[9px] ${
                tab === "files" ? "bg-black/10 text-black/70" : "bg-white/[0.06] text-neutral-600"
              }`}
            >
              {documents.length}
            </span>
          </button>
        </div>
        <p className="mt-2.5 text-[11px] leading-relaxed text-neutral-600">{subtitle}</p>
      </div>

      {tab === "sources" ? (
        <div ref={listRef} className="flex-1 space-y-1.5 overflow-y-auto p-3">
          {refs.length === 0 && uncited.length === 0 && (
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

          {uncited.length > 0 && (
            <div className={refs.length > 0 ? "pt-2" : ""}>
              <div className="flex items-center gap-2 px-1 pb-1.5">
                <p className="font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
                  Retrieved, not cited
                </p>
                <span className="h-px flex-1 bg-line" />
              </div>
              <div className="space-y-1.5">
                {uncited.map((group) => (
                  <div
                    key={group.key}
                    className="rounded-xl border border-line bg-surface/40 p-3"
                  >
                    <div className="flex items-center gap-2">
                      <span className={`h-1.5 w-1.5 rounded-full ${dotClass(group.source)}`} />
                      <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-neutral-500">
                        {group.source}
                      </span>
                      <span className="ml-auto font-mono text-[9px] text-neutral-600">
                        {plural(group.chunks, "chunk")}
                      </span>
                    </div>
                    <p className="mt-2.5 line-clamp-3 text-[12px] leading-relaxed text-neutral-400">
                      {group.title}
                    </p>
                    {group.uri && (
                      <p className="mt-2 truncate font-mono text-[9px] text-neutral-700">
                        {group.uri}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto p-3">
          {usedDocuments.length > 0 && (
            <>
              <div className="flex items-center gap-2 px-1 pb-1.5">
                <p className="font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
                  Used in this chat
                </p>
                <span className="h-px flex-1 bg-line" />
                <span className="font-mono text-[9px] text-neutral-600">
                  {usedDocuments.length}
                </span>
              </div>
              <div className="space-y-1.5">
                {usedDocuments.map((document) => (
                  <FileCard key={document.id ?? document.title} document={document} used />
                ))}
              </div>
            </>
          )}

          {(otherDocuments.length > 0 || usedDocuments.length === 0) && (
            <>
              <div
                className={`flex items-center gap-2 px-1 pb-1.5 ${
                  usedDocuments.length > 0 ? "pt-4" : ""
                }`}
              >
                <p className="font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
                  {usedDocuments.length > 0 ? "Not used yet" : "Files in this chat"}
                </p>
                <span className="h-px flex-1 bg-line" />
                <span className="font-mono text-[9px] text-neutral-600">
                  {otherDocuments.length}
                </span>
              </div>

              <div className="space-y-1.5">
                {otherDocuments.map((document) => (
                  <FileCard key={document.id ?? document.title} document={document} />
                ))}
              </div>
            </>
          )}

          {documents.length === 0 && (
            <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-neutral-600">
                <FileText className="h-4.5 w-4.5" />
              </div>
              <p className="mt-3 text-xs text-neutral-600">
                {documentsLoading ? "Loading files…" : "No files in this chat yet"}
              </p>
              <p className="mt-1 text-[11px] leading-relaxed text-neutral-700">
                Add a .txt, .md or .pdf file. It stays scoped to this
                conversation.
              </p>
            </div>
          )}

          <button
            onClick={onAddDocument}
            className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg border border-line bg-surface/60 px-3 py-2 text-[11px] font-medium text-neutral-300 transition hover:border-neutral-700 hover:bg-raised hover:text-white"
          >
            <Plus className="h-3.5 w-3.5" />
            Add a file to this chat
          </button>

          <p className="mt-3 rounded-lg border border-line/70 bg-surface/40 px-3 py-2 text-[10px] leading-relaxed text-neutral-600">
            Files are scoped to this conversation. The 13-document demo
            workspace is always searchable and is not listed here.
          </p>
        </div>
      )}
    </aside>
  );
}

function FileCard({ document, used = false }: { document: DocumentSummary; used?: boolean }) {
  return (
    <div className="rounded-xl border border-line bg-surface/50 p-3">
      <div className="flex items-start gap-2.5">
        <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-line bg-surface text-neutral-500">
          <FileText className="h-3.5 w-3.5" />
        </div>
        <div className="min-w-0 flex-1">
          <p
            className="truncate text-[12px] font-medium text-neutral-200"
            title={document.title}
          >
            {document.title}
          </p>
          <p className="mt-1 font-mono text-[9px] uppercase tracking-wider text-neutral-600">
            {plural(document.chunks, "chunk")}
            <span className="px-1 text-neutral-800">/</span>
            {document.source}
            {document.added_at
              ? ` · ${new Date(document.added_at).toLocaleDateString()}`
              : ""}
          </p>
        </div>
        {used && (
          <span title="Retrieved or cited in this chat" className="mt-0.5 text-emerald-400">
            <Check className="h-3.5 w-3.5" />
          </span>
        )}
      </div>
    </div>
  );
}
