import { useEffect, useState, type ChangeEvent, type FormEvent } from "react";

import { addDocument, deleteDocument, listDocuments } from "../lib/api";
import type { DocumentSummary } from "../lib/types";

interface Props {
  open: boolean;
  onClose: () => void;
}

const MAX_CONTENT = 200_000;

export default function DocumentsPanel({ open, onClose }: Props) {
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function refresh() {
    try {
      const all = await listDocuments();
      setDocuments(all.filter((document) => !document.shared));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load documents.");
    }
  }

  useEffect(() => {
    if (!open) return;
    setError(null);
    setNotice(null);
    void refresh();
    // `refresh` only depends on state setters, which are stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function pickFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setError(null);
    setNotice(null);
    try {
      const text = await file.text();
      setContent(text);
      if (!title.trim()) setTitle(file.name.replace(/\.[^.]+$/, ""));
    } catch {
      setError("Could not read that file.");
    } finally {
      event.target.value = "";
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || !content.trim() || content.length > MAX_CONTENT) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await addDocument(title.trim(), content.trim());
      setTitle("");
      setContent("");
      setNotice(
        `Indexed ${result.chunks} chunk${result.chunks === 1 ? "" : "s"}. ` +
          "Ask a question and the answer will cite it.",
      );
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not add the document.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await deleteDocument(id);
      setDocuments((current) => current.filter((document) => document.id !== id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete the document.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const tooLong = content.length > MAX_CONTENT;

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <button
        aria-label="Close documents"
        onClick={onClose}
        className="absolute inset-0 bg-slate-950/70 backdrop-blur-sm"
      />
      <div className="relative flex h-full w-full max-w-md flex-col border-l border-white/10 bg-slate-950 shadow-2xl">
        <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-white">Your documents</h2>
            <p className="mt-1 text-xs text-slate-500">
              Uploads are private to this account and cited like any other source.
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
          {documents.length === 0 && (
            <p className="px-1 py-6 text-center text-xs leading-relaxed text-slate-600">
              No documents yet. Paste text or pick a .txt/.md file below.
            </p>
          )}
          {documents.map((document) => (
            <div
              key={document.id ?? document.title}
              className="group rounded-xl border border-white/10 bg-slate-900/60 p-3"
            >
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-slate-200" title={document.title}>
                    {document.title}
                  </p>
                  <p className="mt-1 text-[11px] text-slate-500">
                    {document.chunks} chunk{document.chunks === 1 ? "" : "s"}
                    {" · "}
                    {document.source}
                    {document.added_at
                      ? ` · ${new Date(document.added_at).toLocaleDateString()}`
                      : ""}
                  </p>
                </div>
                {document.id && (
                  <button
                    onClick={() => remove(document.id as string)}
                    disabled={busy}
                    title="Delete document"
                    className="rounded p-1 text-slate-600 opacity-0 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:opacity-100"
                  >
                    ×
                  </button>
                )}
              </div>
            </div>
          ))}
          <p className="px-1 pt-3 text-[11px] leading-relaxed text-slate-600">
            The 13-document demo workspace is always searchable and is not listed here.
          </p>
        </div>

        <form onSubmit={save} className="space-y-2 border-t border-white/10 p-4">
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Title, e.g. Incident review"
            className="w-full rounded-lg border border-white/10 bg-slate-900/60 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/50"
          />
          <label className="flex cursor-pointer items-center justify-between rounded-lg border border-dashed border-white/15 px-3 py-2 text-xs text-slate-500 transition hover:border-indigo-400/40 hover:text-slate-300">
            <span>Choose a .txt or .md file</span>
            <span className="text-indigo-300">Browse</span>
            <input
              type="file"
              accept=".txt,.md,text/plain,text/markdown"
              onChange={(event) => void pickFile(event)}
              className="hidden"
            />
          </label>
          <textarea
            value={content}
            onChange={(event) => setContent(event.target.value)}
            placeholder="…or paste the text here."
            rows={6}
            className="w-full resize-none rounded-lg border border-white/10 bg-slate-900/60 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/50"
          />
          <div className="flex items-center justify-between text-[11px] text-slate-600">
            <span>{tooLong ? "Too long for the API" : "Text is embedded as-is"}</span>
            <span>
              {content.length.toLocaleString()} / {MAX_CONTENT.toLocaleString()}
            </span>
          </div>
          {error && <p className="text-xs text-rose-300">{error}</p>}
          {notice && <p className="text-xs text-emerald-300">{notice}</p>}
          <button
            type="submit"
            disabled={busy || !title.trim() || !content.trim() || tooLong}
            className="w-full rounded-lg bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:opacity-50"
          >
            {busy ? "Indexing…" : "Add to workspace"}
          </button>
        </form>
      </div>
    </div>
  );
}
