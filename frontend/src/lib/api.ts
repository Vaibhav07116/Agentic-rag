import { supabase } from "./supabase";
import type {
  AskResult,
  DocumentSummary,
  Fact,
  GmailStatus,
  ProviderStatus,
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

async function requestAt<T>(
  base: string,
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const isForm = init.body instanceof FormData;
  const response = await fetch(`${base}${path}`, {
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

function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  return requestAt<T>(API_URL, path, init);
}

/**
 * Integration routes stay on the app's own origin.
 *
 * The OAuth state is bound to an HttpOnly cookie. Calling the API's host
 * directly would make that cookie third-party in dev, and the callback — which
 * is a top-level navigation — would not send it. Vite proxies this prefix in
 * development and Vercel rewrites it in production.
 */
function sameOrigin<T>(path: string, init: RequestInit = {}): Promise<T> {
  return requestAt<T>("", path, init);
}

// ── integrations ─────────────────────────────────────────────────────

export const getGmailStatus = () => sameOrigin<GmailStatus>("/api/integrations/gmail");

export const startGmailConnect = () =>
  sameOrigin<{ authorize_url: string; expires_in: number }>(
    "/api/integrations/google/start",
  );

export const disconnectGmail = () =>
  sameOrigin<void>("/api/integrations/gmail", { method: "DELETE" });

export const getProviderStatus = (provider: "notion" | "jira") =>
  sameOrigin<ProviderStatus>(`/api/integrations/${provider}`);
export const startProviderConnect = (provider: "notion" | "jira") =>
  sameOrigin<{ authorize_url: string; expires_in: number }>(`/api/integrations/${provider}/start`);
export const disconnectProvider = (provider: "notion" | "jira") =>
  sameOrigin<void>(`/api/integrations/${provider}`, { method: "DELETE" });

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

export interface DocumentUploadResult {
  doc_id: string;
  thread_id: string;
  title: string;
  chunks: number;
  total_chunks: number;
  suggested_questions: string[];
}

export const listDocuments = (threadId: string) =>
  request<{ documents: DocumentSummary[] }>(
    `/api/documents?thread_id=${encodeURIComponent(threadId)}`,
  ).then((body) => body.documents);

export const addDocument = (title: string, content: string, threadId: string | null) =>
  request<DocumentUploadResult>("/api/documents", {
    method: "POST",
    body: JSON.stringify({
      title,
      content,
      source: "upload",
      thread_id: threadId,
    }),
  });

export const addPdfDocument = (file: File, title: string, threadId: string | null) => {
  const form = new FormData();
  form.append("file", file);
  form.append("title", title);
  form.append("source", "upload");
  if (threadId) form.append("thread_id", threadId);
  return request<DocumentUploadResult>("/api/documents/pdf", {
    method: "POST",
    body: form,
  });
};

export const deleteDocument = (id: string, threadId: string | null) =>
  request<void>(
    `/api/documents/${encodeURIComponent(id)}${
      threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ""
    }`,
    { method: "DELETE" },
  );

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
  timezone = "UTC",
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
    body: JSON.stringify({ question, thread_id: threadId, timezone }),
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
