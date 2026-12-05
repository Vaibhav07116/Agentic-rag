import type { Session } from "@supabase/supabase-js";
import { useCallback, useEffect, useState } from "react";

import AuthGate from "./components/AuthGate";
import Chat, { type StreamingState } from "./components/Chat";
import Composer from "./components/Composer";
import DocumentsPanel from "./components/DocumentsPanel";
import { ChevronRight, Menu, Mark } from "./components/Icons";
import MemoryPanel from "./components/MemoryPanel";
import Sidebar from "./components/Sidebar";
import SourcesPanel from "./components/SourcesPanel";
import {
  ApiError,
  askStream,
  deleteThread,
  getHealth,
  getThread,
  listThreads,
} from "./lib/api";
import { supabase } from "./lib/supabase";
import type { Message, Thread } from "./lib/types";

function errorText(cause: unknown): string {
  if (cause instanceof ApiError) return cause.message;
  if (cause instanceof Error) return cause.message;
  return "Something went wrong.";
}

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    supabase.auth
      .getSession()
      .then(({ data }) => setSession(data.session))
      .finally(() => setLoading(false));

    const { data } = supabase.auth.onAuthStateChange((_event, next) => {
      setSession(next);
    });
    return () => data.subscription.unsubscribe();
  }, []);

  if (loading) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 bg-canvas">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white text-black">
          <Mark className="h-5 w-5" />
        </div>
        <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-neutral-600">
          Loading workspace
        </p>
      </div>
    );
  }

  if (!session) return <AuthGate />;
  return <Workspace session={session} />;
}

function Workspace({ session }: { session: Session }) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [streaming, setStreaming] = useState<StreamingState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeMarker, setActiveMarker] = useState<number | null>(null);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [documentsOpen, setDocumentsOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [documentsRetrieved, setDocumentsRetrieved] = useState<number | null>(null);

  const refreshThreads = useCallback(async () => {
    try {
      setThreads(await listThreads());
    } catch {
      // A failed list is not worth a banner; the ask path reports real errors.
    }
  }, []);

  useEffect(() => {
    void refreshThreads();
    getHealth()
      .then((health) => setBackendOk(health.ok))
      .catch(() => setBackendOk(false));
  }, [refreshThreads]);

  async function selectThread(id: string) {
    setActiveId(id);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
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
    setMessages([]);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
    setSidebarOpen(false);
  }, []);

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
    setError(null);
    setActiveMarker(null);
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
            setStreaming(null);
            void refreshThreads();
            break;
          case "error":
            setError(event.message);
            setStreaming(null);
            break;
        }
      });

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
              Docs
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
          error={error}
          activeMarker={activeMarker}
          onCite={setActiveMarker}
          onExample={(question) => void ask(question)}
        />

        <Composer
          onSend={(question) => void ask(question)}
          onAttach={() => setDocumentsOpen(true)}
          disabled={streaming !== null}
        />
      </main>

      <SourcesPanel
        refs={refs}
        activeMarker={activeMarker}
        onSelect={setActiveMarker}
        documentsRetrieved={documentsRetrieved}
        streaming={streaming !== null}
      />

      <MemoryPanel open={memoryOpen} onClose={() => setMemoryOpen(false)} />
      <DocumentsPanel open={documentsOpen} onClose={() => setDocumentsOpen(false)} />
    </div>
  );
}
