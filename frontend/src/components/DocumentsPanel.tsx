import { useEffect, useState, type ChangeEvent, type FormEvent } from "react";

import Drawer from "./Drawer";
import { FileText, Paperclip, Trash } from "./Icons";
import { addDocument, addPdfDocument, deleteDocument, listDocuments } from "../lib/api";
import type { DocumentSummary } from "../lib/types";

interface Props {
  open: boolean;
  threadId: string | null;
  onClose: () => void;
  onThreadCreated: (threadId: string) => void;
  onSuggestedQuestions: (title: string, questions: string[]) => void;
  onChanged?: (threadId: string) => void;
}

const MAX_CONTENT = 200_000;

const FIELD =
  "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-neutral-100 outline-none transition placeholder:text-neutral-600 focus:border-neutral-600 focus:ring-2 focus:ring-white/5";

export default function DocumentsPanel({
  open,
  threadId,
  onClose,
  onThreadCreated,
  onSuggestedQuestions,
  onChanged,
}: Props) {
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function refresh(target: string | null = threadId) {
    if (!target) {
      setDocuments([]);
      return;
    }
    try {
      const all = await listDocuments(target);
      setDocuments(all.filter((document) => !document.shared));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load files.");
    }
  }

  // Clear stale feedback when the drawer opens. Kept separate from the
  // refresh below so the "Indexed…" notice survives the new thread id that an
  // upload returns.
  useEffect(() => {
    if (!open) return;
    setError(null);
    setNotice(null);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    void refresh(threadId);
    // `refresh` only depends on state setters, which are stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, threadId]);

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
        ? await addPdfDocument(selected, title.trim(), threadId)
        : await addDocument(title.trim(), content.trim(), threadId);
      const startedThread = !threadId;
      if (startedThread) onThreadCreated(result.thread_id);
      setTitle("");
      setContent("");
      setFile(null);
      setNotice(
        `Indexed ${result.chunks} chunk${result.chunks === 1 ? "" : "s"} from ` +
          `${selected ? selected.name : "your text"}. ` +
          (startedThread
            ? "A new conversation was started for it. "
            : "") +
          "Ask a question and the answer will cite it.",
      );
      await refresh(result.thread_id);
      onChanged?.(result.thread_id);
      if (result.suggested_questions.length > 0) {
        onSuggestedQuestions(result.title, result.suggested_questions);
        onClose();
      } else {
        setNotice("Document indexed. You can ask about it in the chat.");
      }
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
      await deleteDocument(id, threadId);
      setDocuments((current) => current.filter((document) => document.id !== id));
      if (threadId) onChanged?.(threadId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete the document.");
    } finally {
      setBusy(false);
    }
  }

  const tooLong = content.length > MAX_CONTENT;

  return (
    <Drawer
      open={open}
      onClose={onClose}
      closeLabel="Close documents"
      icon={<FileText className="h-4.5 w-4.5" />}
      title="Files in this chat"
      description="Files are scoped to this conversation and private to your account."
      footer={
        <form onSubmit={save} className="space-y-2">
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Title, e.g. Incident review"
            className={FIELD}
          />

          <label className="flex cursor-pointer items-center justify-between rounded-lg border border-dashed border-line px-3 py-2 text-xs text-neutral-500 transition hover:border-neutral-700 hover:text-neutral-300">
            <span className="flex items-center gap-2">
              <Paperclip className="h-3.5 w-3.5" />
              Choose a .txt, .md or .pdf file
            </span>
            <span className="font-mono text-[9px] uppercase tracking-wider text-neutral-400">
              Browse
            </span>
            <input
              type="file"
              accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf"
              onChange={(event) => void pickFile(event)}
              className="hidden"
            />
          </label>

          {file && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-xs">
              <span className="min-w-0 truncate text-neutral-300" title={file.name}>
                {file.name}
              </span>
              <button
                type="button"
                onClick={() => setFile(null)}
                className="shrink-0 font-mono text-[9px] uppercase tracking-wider text-neutral-500 transition hover:text-white"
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
                ? "PDF selected — text is extracted, and scans are OCR'd, on the server."
                : "…or paste the text here."
            }
            rows={5}
            className={`${FIELD} resize-none`}
          />

          <div className="flex items-center justify-between font-mono text-[9px] uppercase tracking-wider text-neutral-600">
            <span>
              {file
                ? "PDF text, or OCR for scans, extracted server-side (max 20 MB)"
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
          {notice && <p className="text-xs leading-relaxed text-emerald-300">{notice}</p>}

          <button
            type="submit"
            disabled={
              busy ||
              !title.trim() ||
              (!file && !content.trim()) ||
              (!file && tooLong)
            }
            className="w-full rounded-lg bg-white px-3 py-2 text-[13px] font-medium text-black transition hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-raised disabled:text-neutral-600"
          >
            {busy ? "Indexing…" : "Add to this chat"}
          </button>
        </form>
      }
    >
      <div className="space-y-1.5">
        {documents.length === 0 && (
          <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-surface text-neutral-600">
              <FileText className="h-4.5 w-4.5" />
            </div>
            <p className="mt-3 text-xs text-neutral-600">No files in this chat yet</p>
            <p className="mt-1 max-w-[240px] text-[11px] leading-relaxed text-neutral-700">
              Paste text or pick a .txt, .md or .pdf file below. It stays scoped
              to this conversation.
            </p>
          </div>
        )}

        {documents.map((document) => (
          <div
            key={document.id ?? document.title}
            className="group rounded-xl border border-line bg-surface/60 p-3 transition hover:border-neutral-800"
          >
            <div className="flex items-start gap-2.5">
              <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-line bg-surface text-neutral-500">
                <FileText className="h-3.5 w-3.5" />
              </div>
              <div className="min-w-0 flex-1">
                <p
                  className="truncate text-[13px] font-medium text-neutral-200"
                  title={document.title}
                >
                  {document.title}
                </p>
                <p className="mt-1 font-mono text-[9px] uppercase tracking-wider text-neutral-600">
                  {document.chunks} chunk{document.chunks === 1 ? "" : "s"}
                  <span className="px-1 text-neutral-800">/</span>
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
                  aria-label="Delete document"
                  className="rounded-md p-1 text-neutral-600 opacity-0 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:opacity-100"
                >
                  <Trash className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        ))}

        <div className="pt-3">
          <p className="rounded-lg border border-line/70 bg-surface/40 px-3 py-2 text-[10px] leading-relaxed text-neutral-600">
            Files are scoped to this conversation. The 13-document demo
            workspace is always searchable and is not listed here.
          </p>
        </div>
      </div>
    </Drawer>
  );
}
