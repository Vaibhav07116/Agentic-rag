import type { Session } from "@supabase/supabase-js";
import { useCallback, useEffect, useMemo, useState } from "react";

import Chat, { type StreamingState } from "./Chat";
import Composer from "./Composer";
import ConnectionsPanel from "./ConnectionsPanel";
import ContextPanel from "./ContextPanel";
import DocumentsPanel from "./DocumentsPanel";
import { ChevronRight, Menu } from "./Icons";
import MemoryPanel from "./MemoryPanel";
import Sidebar from "./Sidebar";
import {
  ApiError,
  askStream,
  deleteThread,
  getHealth,
  getThread,
  listDocuments,
  listThreads,
} from "../lib/api";
import { supabase } from "../lib/supabase";
import type { DocumentSummary, Message, Source, Thread } from "../lib/types";

function validTimezone(value: string | null): value is string {
  if (!value) return false;
  try {
    new Intl.DateTimeFormat(undefined, { timeZone: value });
    return true;
  } catch {
    return false;
  }
}

function initialTimezone(): string {
  const saved = localStorage.getItem("atlas.date-timezone");
  if (validTimezone(saved)) return saved;
  const browser = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return validTimezone(browser) ? browser : "UTC";
}

function errorText(cause: unknown): string {
  if (cause instanceof ApiError) return cause.message;
  if (cause instanceof Error) return cause.message;
  return "Something went wrong.";
}

export default function Workspace({ session }: { session: Session }) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [streaming, setStreaming] = useState<StreamingState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeMarker, setActiveMarker] = useState<number | null>(null);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [documentsOpen, setDocumentsOpen] = useState(false);
  const [connectionsOpen, setConnectionsOpen] = useState(false);
  const [gmailResult, setGmailResult] = useState<string | null>(null);
  const [providerResult, setProviderResult] = useState<{ provider: "notion" | "jira"; result: string } | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [documentsRetrieved, setDocumentsRetrieved] = useState<number | null>(null);
  const [retrievedSources, setRetrievedSources] = useState<Source[]>([]);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(false);
  const [documentSuggestions, setDocumentSuggestions] = useState<{
    title: string;
    questions: string[];
  } | null>(null);
  const [dateTimezone, setDateTimezone] = useState(initialTimezone);

  useEffect(() => {
    localStorage.setItem("atlas.date-timezone", dateTimezone);
  }, [dateTimezone]);

  const refreshThreads = useCallback(async () => {
    try {
      setThreads(await listThreads());
    } catch {
      // A failed list is not worth a banner; the ask path reports real errors.
    }
  }, []);

  const refreshDocuments = useCallback(async (threadId: string | null) => {
    if (!threadId) {
      setDocuments([]);
      setDocumentsLoading(false);
      return;
    }
    setDocumentsLoading(true);
    // Clear first so a failed request can never leave another chat's files
    // visible in this one.
    setDocuments([]);
    try {
      const all = await listDocuments(threadId);
      setDocuments(all.filter((document) => !document.shared));
    } catch {
      // The files tab stays empty; uploads report their own errors.
    } finally {
      setDocumentsLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshThreads();
    getHealth()
      .then((health) => setBackendOk(health.ok))
      .catch(() => setBackendOk(false));
  }, [refreshThreads]);

  useEffect(() => {
    void refreshDocuments(activeId);
  }, [activeId, refreshDocuments]);

  // The OAuth callback redirects here with a short result code. Read it once,
  // open the Connections drawer, then strip it from the URL so a refresh does
  // not replay the message.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get("gmail");
    const notionResult = params.get("notion");
    const jiraResult = params.get("jira");
    if (!result && !notionResult && !jiraResult) return;
    if (result) setGmailResult(result);
    if (notionResult || jiraResult) setProviderResult({ provider: notionResult ? "notion" : "jira", result: notionResult ?? jiraResult ?? "" });
    setConnectionsOpen(true);
    params.delete("gmail");
    params.delete("notion");
    params.delete("jira");
    const query = params.toString();
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`,
    );
  }, []);

  async function selectThread(id: string) {
    setActiveId(id);
    setDocumentSuggestions(null);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
    setRetrievedSources([]);
    setSidebarOpen(false);
    try {
      const thread = await getThread(id);
      setMessages(thread.messages);
    } catch (cause) {
      setError(errorText(cause));
    }
  }

  const newThread = useCallback(() => {
    setActiveId(null);
    setDocumentSuggestions(null);
    setMessages([]);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
    setRetrievedSources([]);
    setSidebarOpen(false);
  }, []);

  const handleThreadCreated = useCallback(
    (threadId: string) => {
      setActiveId(threadId);
      setMessages([]);
      setError(null);
      setActiveMarker(null);
      setDocumentsRetrieved(null);
      setRetrievedSources([]);
      void refreshThreads();
    },
    [refreshThreads],
  );

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        newThread();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [newThread]);

  async function removeThread(id: string) {
    try {
      await deleteThread(id);
      if (id === activeId) newThread();
      await refreshThreads();
    } catch (cause) {
      setError(errorText(cause));
    }
  }

  async function ask(question: string) {
    setDocumentSuggestions(null);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
    setRetrievedSources([]);
    setMessages((current) => [
      ...current,
      { role: "user", content: question, citations: [] },
    ]);
    setStreaming({ answer: "", sources: [], status: "retrieving", tools: [] });

    try {
      const result = await askStream(question, activeId, (event) => {
        switch (event.type) {
          case "thread":
            setActiveId(event.thread_id);
            break;
          case "sources":
            setRetrievedSources(event.sources);
            setDocumentsRetrieved(event.documents_retrieved);
            setStreaming({
              answer: "",
              sources: event.sources,
              status: "writing",
              tools: event.selected_tools,
            });
            break;
          case "token":
            setStreaming((current) =>
              current ? { ...current, answer: current.answer + event.text } : current,
            );
            break;
          case "done":
            setMessages((current) => [
              ...current,
              {
                role: "assistant",
                content: event.result.answer,
                citations: event.result.citations,
                confidence: event.result.confidence,
                insufficient: event.result.insufficient_evidence,
              },
            ]);
            setDocumentsRetrieved(event.result.documents_retrieved);
            setRetrievedSources(event.result.sources);
            if (event.result.errors && event.result.errors.length > 0) {
              setError(event.result.errors.join(" · "));
            }
            setStreaming(null);
            void refreshThreads();
            break;
          case "error":
            setError(event.message);
            setRetrievedSources([]);
            setStreaming(null);
            break;
        }
      }, dateTimezone);

      if (!result) {
        setError("The stream ended before the answer was completed.");
        setStreaming(null);
      }
    } catch (cause) {
      setError(errorText(cause));
      setStreaming(null);
    }
  }

  const activeThread = threads.find((thread) => thread.id === activeId);
  const title = activeThread?.title ?? "New conversation";
  const lastAssistant = [...messages].reverse().find((message) => message.role === "assistant");
  const refs = streaming ? streaming.sources : (lastAssistant?.citations ?? []);
  const retrieved = streaming ? streaming.sources : retrievedSources;
  const usedTitles = useMemo(() => {
    const titles = new Set<string>();
    for (const message of messages) {
      for (const citation of message.citations) {
        if (citation.title) titles.add(citation.title);
      }
    }
    for (const source of retrieved) {
      if (source.title) titles.add(source.title);
    }
    return titles;
  }, [messages, retrieved]);
  const email = session.user.email ?? null;
  const isAnonymous = session.user.is_anonymous === true;

  return (
    <div className="relative flex h-full overflow-hidden">
      <Sidebar
        threads={threads}
        activeId={activeId}
        email={email}
        isAnonymous={isAnonymous}
        backendOk={backendOk}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onSelect={(id) => void selectThread(id)}
        onNew={newThread}
        onDelete={(id) => void removeThread(id)}
        onOpenMemory={() => {
          setSidebarOpen(false);
          setMemoryOpen(true);
        }}
        onOpenDocuments={() => {
          setSidebarOpen(false);
          setDocumentsOpen(true);
        }}
        onOpenConnections={() => {
          setSidebarOpen(false);
          setConnectionsOpen(true);
        }}
        onSignOut={() => void supabase.auth.signOut()}
      />

      <main className="relative flex min-w-0 flex-1 flex-col">
        <header className="z-20 flex h-14 shrink-0 items-center gap-2 border-b border-line/80 bg-canvas/60 px-3 backdrop-blur-xl sm:px-5">
          <button
            onClick={() => setSidebarOpen(true)}
            aria-label="Open conversations"
            className="rounded-lg p-2 text-neutral-400 transition hover:bg-white/5 hover:text-white md:hidden"
          >
            <Menu className="h-4.5 w-4.5" />
          </button>

          <div className="flex min-w-0 items-center gap-2">
            <span className="hidden font-mono text-[10px] uppercase tracking-[0.18em] text-neutral-600 sm:block">
              Workspace
            </span>
            <ChevronRight className="hidden h-3 w-3 text-neutral-700 sm:block" />
            <h1 className="min-w-0 truncate text-[13px] font-medium text-neutral-200">
              {title}
            </h1>
          </div>

          <div className="ml-auto flex items-center gap-1.5">
            <span
              title={backendOk ? "API and database reachable" : "API unreachable"}
              className="hidden items-center gap-1.5 rounded-full border border-line bg-surface/70 px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider text-neutral-500 sm:flex"
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  backendOk === null
                    ? "bg-neutral-600"
                    : backendOk
                      ? "bg-emerald-400"
                      : "bg-rose-400"
                }`}
              />
              {backendOk === null ? "checking" : backendOk ? "api live" : "api down"}
            </span>

            <button
              onClick={newThread}
              className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-neutral-300 transition hover:border-neutral-700 hover:bg-raised hover:text-white md:hidden"
            >
              New
            </button>
            <button
              onClick={() => setDocumentsOpen(true)}
              className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-neutral-300 transition hover:border-neutral-700 hover:bg-raised hover:text-white md:hidden"
            >
              Files
            </button>
            <button
              onClick={() => setMemoryOpen(true)}
              className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-neutral-300 transition hover:border-neutral-700 hover:bg-raised hover:text-white md:hidden"
            >
              Memory
            </button>

            <span className="hidden items-center gap-1.5 pl-1 font-mono text-[10px] uppercase tracking-[0.16em] text-neutral-700 lg:flex">
              <span className="h-1 w-1 rounded-full bg-neutral-700" />
              every claim cited
            </span>
          </div>
        </header>

        <Chat
          messages={messages}
          streaming={streaming}
          documentSuggestions={documentSuggestions}
          error={error}
          activeMarker={activeMarker}
          onCite={setActiveMarker}
          onExample={(question) => void ask(question)}
          onSuggestedQuestion={(question) => void ask(question)}
        />

        <Composer
          onSend={(question) => void ask(question)}
          onAttach={() => setDocumentsOpen(true)}
          disabled={streaming !== null}
        />
      </main>

      <ContextPanel
        refs={refs}
        retrieved={retrieved}
        activeMarker={activeMarker}
        onSelect={setActiveMarker}
        documentsRetrieved={documentsRetrieved}
        streaming={streaming !== null}
        documents={documents}
        documentsLoading={documentsLoading}
        usedTitles={usedTitles}
        onAddDocument={() => setDocumentsOpen(true)}
      />

      <MemoryPanel open={memoryOpen} onClose={() => setMemoryOpen(false)} />
      <DocumentsPanel
        open={documentsOpen}
        threadId={activeId}
        onClose={() => setDocumentsOpen(false)}
        onThreadCreated={handleThreadCreated}
        onSuggestedQuestions={(title, questions) =>
          setDocumentSuggestions({ title, questions })
        }
        onChanged={(threadId) => {
          setDocumentSuggestions(null);
          void refreshDocuments(threadId);
        }}
      />

      <ConnectionsPanel
        open={connectionsOpen}
        onClose={() => setConnectionsOpen(false)}
        result={gmailResult}
        onDismissResult={() => setGmailResult(null)}
        dateTimezone={dateTimezone}
        onDateTimezoneChange={setDateTimezone}
        providerResult={providerResult}
        onDismissProviderResult={() => setProviderResult(null)}
      />
    </div>
  );
}
