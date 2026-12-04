import { useEffect, useState, type ChangeEvent, type FormEvent } from "react";

import { addDocument, addPdfDocument, deleteDocument, listDocuments } from "../lib/api";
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
  const [file, setFile] = useState<File | null>(null);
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
    const selected = event.target.files?.[0];
    if (!selected) return;
    setError(null);
    setNotice(null);
    const isPdf =
      selected.type === "application/pdf" || selected.name.toLowerCase().endsWith(".pdf");
    try {
      if (isPdf) {
        // Never decode PDF bytes as text: the server extracts the text layer.
        setFile(selected);
        setContent("");
      } else {
        setFile(null);
        setContent(await selected.text());
      }
      if (!title.trim()) setTitle(selected.name.replace(/\.[^.]+$/, ""));
    } catch {
      setError("Could not read that file.");
    } finally {
      event.target.value = "";
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || (!file && !content.trim()) || (!file && content.length > MAX_CONTENT)) {
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    const selected = file;
    try {
      const result = selected
        ? await addPdfDocument(selected, title.trim())
        : await addDocument(title.trim(), content.trim());
      setTitle("");
      setContent("");
      setFile(null);
      setNotice(
        `Indexed ${result.chunks} chunk${result.chunks === 1 ? "" : "s"} from ` +
          `${selected ? selected.name : "your text"}. ` +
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
              No documents yet. Paste text or pick a .txt, .md or .pdf file below.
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
            <span>Choose a .txt, .md or .pdf file</span>
            <span className="text-indigo-300">Browse</span>
            <input
              type="file"
              accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf"
              onChange={(event) => void pickFile(event)}
              className="hidden"
            />
          </label>
          {file && (
            <div className="flex items-center justify-between gap-2 rounded-lg bg-indigo-500/10 px-3 py-2 text-xs">
              <span className="min-w-0 truncate text-indigo-200" title={file.name}>
                {file.name}
              </span>
              <button
                type="button"
                onClick={() => setFile(null)}
                className="shrink-0 text-indigo-300 transition hover:text-white"
              >
                remove
              </button>
            </div>
          )}
          <textarea
            value={content}
            onChange={(event) => {
              setContent(event.target.value);
              setFile(null);
            }}
            placeholder={
              file
                ? "PDF selected — its text will be extracted on the server."
                : "…or paste the text here."
            }
            rows={6}
            className="w-full resize-none rounded-lg border border-white/10 bg-slate-900/60 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/50"
          />
          <div className="flex items-center justify-between text-[11px] text-slate-600">
            <span>
              {file
                ? "PDF text is extracted server-side (max 20 MB)"
                : tooLong
                  ? "Too long for the API"
                  : "Text is embedded as-is"}
            </span>
            <span>
              {file
                ? `${Math.ceil(file.size / 1024).toLocaleString()} KB`
                : `${content.length.toLocaleString()} / ${MAX_CONTENT.toLocaleString()}`}
            </span>
          </div>
          {error && <p className="text-xs text-rose-300">{error}</p>}
          {notice && <p className="text-xs text-emerald-300">{notice}</p>}
          <button
            type="submit"
            disabled={
              busy ||
              !title.trim() ||
              (!file && !content.trim()) ||
              (!file && tooLong)
            }
            className="w-full rounded-lg bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:opacity-50"
          >
            {busy ? "Indexing…" : "Add to workspace"}
          </button>
        </form>
      </div>
    </div>
  );
}
