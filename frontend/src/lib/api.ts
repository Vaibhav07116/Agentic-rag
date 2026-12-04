import { supabase } from "./supabase";
import type {
  AskResult,
  DocumentSummary,
  Fact,
  Health,
  Message,
  StreamEvent,
  Thread,
} from "./types";

export const API_URL = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function authHeaders(): Promise<Record<string, string>> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) {
    throw new ApiError(401, "You are signed out. Reload and start a session.");
  }
  return { Authorization: `Bearer ${token}` };
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isForm = init.body instanceof FormData;
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      ...(await authHeaders()),
      // FormData must set its own multipart boundary.
      ...(init.body && !isForm ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
  });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      detail = body.detail ?? detail;
    } catch {
      // Non-JSON error body: keep the status text.
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

// ── threads ──────────────────────────────────────────────────────────

export const listThreads = () =>
  request<{ threads: Thread[] }>("/api/threads").then((body) => body.threads);

export const createThread = (title = "New conversation") =>
  request<Thread>("/api/threads", {
    method: "POST",
    body: JSON.stringify({ title }),
  });

export const getThread = (id: string) =>
  request<{ thread: Thread; messages: Message[] }>(`/api/threads/${id}`);

export const deleteThread = (id: string) =>
  request<void>(`/api/threads/${id}`, { method: "DELETE" });

// ── memory ───────────────────────────────────────────────────────────

export const listFacts = () =>
  request<{ facts: Fact[] }>("/api/memory").then((body) => body.facts);

export const addFact = (key: string, value: string) =>
  request<Fact>("/api/memory", {
    method: "POST",
    body: JSON.stringify({ key, value, source: "user" }),
  });

export const deleteFact = (key: string) =>
  request<void>(`/api/memory/${encodeURIComponent(key)}`, { method: "DELETE" });

// ── documents ────────────────────────────────────────────────────────

export const listDocuments = () =>
  request<{ documents: DocumentSummary[] }>("/api/documents").then(
    (body) => body.documents,
  );

export const addDocument = (title: string, content: string) =>
  request<{ doc_id: string; title: string; chunks: number; total_chunks: number }>(
    "/api/documents",
    {
      method: "POST",
      body: JSON.stringify({ title, content, source: "upload" }),
    },
  );

export const addPdfDocument = (file: File, title: string) => {
  const form = new FormData();
  form.append("file", file);
  form.append("title", title);
  form.append("source", "upload");
  return request<{ doc_id: string; title: string; chunks: number; total_chunks: number }>(
    "/api/documents/pdf",
    { method: "POST", body: form },
  );
};

export const deleteDocument = (id: string) =>
  request<void>(`/api/documents/${encodeURIComponent(id)}`, { method: "DELETE" });

// ── health ───────────────────────────────────────────────────────────

export const getHealth = () => request<Health>("/health");

// ── ask (SSE over fetch) ─────────────────────────────────────────────

/**
 * POST /api/ask and parse the SSE stream.
 *
 * EventSource cannot be used here: it only does GET and cannot send an
 * Authorization header. Reading the response body directly gives the same
 * streaming behaviour with a real POST and a bearer token.
 */
export async function askStream(
  question: string,
  threadId: string | null,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<AskResult | null> {
  const response = await fetch(`${API_URL}/api/ask`, {
    method: "POST",
    signal,
    headers: {
      ...(await authHeaders()),
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify({ question, thread_id: threadId }),
  });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      detail = body.detail ?? detail;
    } catch {
      // keep status text
    }
    throw new ApiError(response.status, detail);
  }

  if (!response.body) {
    throw new ApiError(500, "The browser did not expose a response stream.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: AskResult | null = null;

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      const line = frame.split("\n").find((part) => part.startsWith("data: "));
      if (!line) continue;

      const event = JSON.parse(line.slice(6)) as StreamEvent;
      onEvent(event);
      if (event.type === "done") result = event.result;
    }
  }

  return result;
}
