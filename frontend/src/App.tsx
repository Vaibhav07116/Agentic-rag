import type { Session } from "@supabase/supabase-js";
import { useCallback, useEffect, useState } from "react";

import AuthGate from "./components/AuthGate";
import Chat, { type StreamingState } from "./components/Chat";
import Composer from "./components/Composer";
import DocumentsPanel from "./components/DocumentsPanel";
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
      <div className="flex h-full items-center justify-center text-sm text-slate-500">
        Loading…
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
    try {
      const thread = await getThread(id);
      setMessages(thread.messages);
    } catch (cause) {
      setError(errorText(cause));
    }
  }

  function newThread() {
    setActiveId(null);
    setMessages([]);
    setError(null);
    setActiveMarker(null);
    setDocumentsRetrieved(null);
  }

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
    <div className="flex h-full overflow-hidden bg-slate-950">
      <Sidebar
        threads={threads}
        activeId={activeId}
        email={email}
        isAnonymous={isAnonymous}
        backendOk={backendOk}
        onSelect={(id) => void selectThread(id)}
        onNew={newThread}
        onDelete={(id) => void removeThread(id)}
        onOpenMemory={() => setMemoryOpen(true)}
        onOpenDocuments={() => setDocumentsOpen(true)}
        onSignOut={() => void supabase.auth.signOut()}
      />

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-white/10 px-5 py-3">
          <span className="text-sm text-indigo-300 md:hidden">⌘</span>
          <h1 className="min-w-0 flex-1 truncate text-sm font-medium text-slate-300">
            {title}
          </h1>
          <button
            onClick={newThread}
            className="rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-slate-400 transition hover:bg-white/5 hover:text-slate-200 md:hidden"
          >
            New
          </button>
          <button
            onClick={() => setMemoryOpen(true)}
            className="rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-slate-400 transition hover:bg-white/5 hover:text-slate-200 md:hidden"
          >
            Memory
          </button>
          <button
            onClick={() => setDocumentsOpen(true)}
            className="rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-slate-400 transition hover:bg-white/5 hover:text-slate-200 md:hidden"
          >
            Docs
          </button>
          <span className="hidden text-[11px] text-slate-600 md:block">
            every claim is cited
          </span>
        </header>

        <Chat
          messages={messages}
          streaming={streaming}
          error={error}
          activeMarker={activeMarker}
          onCite={setActiveMarker}
          onExample={(question) => void ask(question)}
        />

        <Composer onSend={(question) => void ask(question)} disabled={streaming !== null} />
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
