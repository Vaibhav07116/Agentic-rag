export type Role = "user" | "assistant";

export interface Citation {
  marker: number;
  source: string;
  source_id: string;
  uri: string;
  title: string;
}

export interface Source {
  marker: number;
  evidence_id: string;
  source: string;
  source_id: string;
  title: string;
  uri: string;
  occurred_at: string | null;
  confidence: number;
}

export interface Message {
  id?: string;
  role: Role;
  content: string;
  citations: Citation[];
  confidence?: number | null;
  /** The model declined for lack of support; the answer says what is missing. */
  insufficient?: boolean;
  created_at?: string;
}

export interface Thread {
  id: string;
  title: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface Fact {
  key: string;
  value: string;
  source: string;
  importance: number;
  updated_at: string | null;
}

export interface DocumentSummary {
  /** Null for the shared demo workspace, which cannot be deleted. */
  id: string | null;
  title: string;
  source: string;
  chunks: number;
  added_at: string | null;
  shared: boolean;
}

export interface AskResult {
  answer: string;
  citations: Citation[];
  confidence: number;
  sources: Source[];
  invalid_citations: string[];
  /** Figures in the answer that did not appear in the retrieved evidence. */
  unsupported_numbers?: string[];
  insufficient_evidence: boolean;
  documents_retrieved: number;
  errors?: string[];
}

export type StreamEvent =
  | { type: "thread"; thread_id: string; title: string }
  | {
      type: "sources";
      sources: Source[];
      subtasks: string[];
      selected_tools: string[];
      documents_retrieved: number;
    }
  | { type: "token"; text: string }
  | { type: "done"; result: AskResult }
  | { type: "error"; message: string };

export interface GmailStatus {
  connected: boolean;
  account_email: string | null;
  scopes: string[];
  connected_at: string | null;
  updated_at: string | null;
  can_connect: boolean;
  reason: string | null;
  oauth_configured: boolean;
  sensitive_llm_configured: boolean;
  read_only_scope: string;
}

export interface ProviderStatus {
  connected: boolean;
  account: string | null;
  scopes: string[];
  connected_at: string | null;
  updated_at: string | null;
  can_connect: boolean;
  reason: string | null;
  oauth_configured: boolean;
  sensitive_llm_configured: boolean;
}

export interface Health {
  ok: boolean;
  version: string;
  environment: string;
  database: { ok: boolean; chunks?: number; demo_chunks?: number; postgres?: string };
  llm: { provider: string; configured_model: string; embedding_model: string };
  quota: { daily_per_user: number; daily_per_ip: number };
}
