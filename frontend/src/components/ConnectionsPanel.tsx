import { useEffect, useState } from "react";

import Drawer from "./Drawer";
import { Check, Mail, Plug } from "./Icons";
import { disconnectGmail, getGmailStatus, startGmailConnect } from "../lib/api";
import type { GmailStatus } from "../lib/types";

interface Props {
  open: boolean;
  onClose: () => void;
  /** Short code from `?gmail=` after Google redirects back. */
  result: string | null;
  onDismissResult: () => void;
}

const RESULTS: Record<string, { ok: boolean; text: string }> = {
  connected: {
    ok: true,
    text: "Gmail connected. Ask a question and Atlas can search your mailbox.",
  },
  denied: {
    ok: false,
    text: "Google consent was cancelled. Nothing was connected.",
  },
  invalid_state: {
    ok: false,
    text: "That connection link expired or belongs to another browser. Start again.",
  },
  exchange_failed: {
    ok: false,
    text: "Google rejected the token exchange. Try connecting again.",
  },
  scope_denied: {
    ok: false,
    text: "Read-only Gmail access was not granted. Nothing was connected.",
  },
  no_refresh_token: {
    ok: false,
    text: "Google did not return a refresh token. Remove Atlas from your Google account, then try again.",
  },
  server_misconfigured: {
    ok: false,
    text: "The server is missing its token encryption key. Nothing was stored.",
  },
};

const SCOPE_LABELS: Record<string, string> = {
  "https://www.googleapis.com/auth/gmail.readonly": "Read mail (gmail.readonly)",
  email: "Account email",
  openid: "Sign-in identity",
};

function scopeLabel(scope: string): string {
  return SCOPE_LABELS[scope] ?? scope;
}

function formatDate(value: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export default function ConnectionsPanel({
  open,
  onClose,
  result,
  onDismissResult,
}: Props) {
  const [status, setStatus] = useState<GmailStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<"connect" | "disconnect" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      setStatus(await getGmailStatus());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load connections.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    setConfirming(false);
    void refresh();
  }, [open]);

  async function connect() {
    setBusy("connect");
    setError(null);
    try {
      const { authorize_url } = await startGmailConnect();
      // Same-tab navigation: the OAuth state cookie is first-party and the
      // callback returns to this origin.
      window.location.assign(authorize_url);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start the connection.");
      setBusy(null);
    }
  }

  async function disconnect() {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setBusy("disconnect");
    setError(null);
    try {
      await disconnectGmail();
      setConfirming(false);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not disconnect Gmail.");
    } finally {
      setBusy(null);
    }
  }

  const banner = result
    ? (RESULTS[result] ?? {
        ok: false,
        text: "The Gmail connection did not complete. Try again.",
      })
    : null;
  const connectedAt = formatDate(status?.connected_at ?? null);
  const connected = status?.connected === true;

  return (
    <Drawer
      open={open}
      onClose={onClose}
      closeLabel="Close connections"
      icon={<Plug className="h-4.5 w-4.5" />}
      title="Connections"
      description="Read-only access to your own tools. Revocable at any time."
    >
      {banner && (
        <div
          className={`mb-3 flex items-start gap-2 rounded-xl border px-3 py-2.5 text-[11px] leading-relaxed ${
            banner.ok
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/30 bg-rose-500/10 text-rose-200"
          }`}
        >
          <p className="min-w-0 flex-1">{banner.text}</p>
          <button
            onClick={onDismissResult}
            aria-label="Dismiss connection message"
            className="shrink-0 font-mono text-[9px] uppercase tracking-wider opacity-70 transition hover:opacity-100"
          >
            dismiss
          </button>
        </div>
      )}

      <div className="rounded-xl border border-line bg-surface/50">
        <div className="flex items-start gap-3 border-b border-line/70 p-3.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line bg-surface text-neutral-400">
            <Mail className="h-4.5 w-4.5" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <p className="text-[13px] font-medium text-neutral-100">Gmail</p>
              <span
                className={`rounded-full border px-1.5 py-0.5 font-mono text-[8px] uppercase tracking-wider ${
                  connected
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                    : "border-line bg-surface text-neutral-500"
                }`}
              >
                {loading ? "checking" : connected ? "connected" : "not connected"}
              </span>
              <span className="ml-auto rounded border border-line px-1.5 py-0.5 font-mono text-[8px] uppercase tracking-wider text-neutral-600">
                read-only
              </span>
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-neutral-500">
              Search your mailbox for one question at a time. Atlas reads mail
              live and never stores message bodies.
            </p>
          </div>
        </div>

        <div className="space-y-3 p-3.5">
          {error && <p className="text-xs leading-relaxed text-rose-300">{error}</p>}

          {connected && status && (
            <div className="space-y-2">
              <div>
                <p className="font-mono text-[9px] uppercase tracking-[0.14em] text-neutral-600">
                  Account
                </p>
                <p className="mt-1 truncate text-[12px] text-neutral-200">
                  {status.account_email ?? "Google account"}
                </p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {status.scopes.map((scope) => (
                  <span
                    key={scope}
                    className="rounded-md border border-line bg-surface px-1.5 py-1 font-mono text-[9px] text-neutral-400"
                  >
                    {scopeLabel(scope)}
                  </span>
                ))}
              </div>
              {connectedAt && (
                <p className="font-mono text-[9px] uppercase tracking-wider text-neutral-700">
                  connected {connectedAt}
                </p>
              )}
            </div>
          )}

          {!connected && !loading && status && !status.can_connect && (
            <p className="rounded-lg border border-amber-500/25 bg-amber-500/[0.07] px-2.5 py-2 text-[11px] leading-relaxed text-amber-200/90">
              {status.reason ?? "This connection is not available yet."}
            </p>
          )}

          {!loading && status && (
            <div className="flex items-center gap-2">
              {connected ? (
                <>
                  <button
                    onClick={() => void disconnect()}
                    disabled={busy !== null}
                    className={`rounded-lg border px-3 py-1.5 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${
                      confirming
                        ? "border-rose-500/40 bg-rose-500/10 text-rose-200 hover:bg-rose-500/15"
                        : "border-line bg-surface text-neutral-300 hover:border-neutral-700 hover:text-white"
                    }`}
                  >
                    {busy === "disconnect"
                      ? "Disconnecting…"
                      : confirming
                        ? "Confirm disconnect"
                        : "Disconnect Gmail"}
                  </button>
                  {confirming && (
                    <button
                      onClick={() => setConfirming(false)}
                      disabled={busy !== null}
                      className="rounded-lg px-2 py-1.5 text-[11px] text-neutral-500 transition hover:text-neutral-200"
                    >
                      Cancel
                    </button>
                  )}
                  <span className="ml-auto font-mono text-[9px] uppercase tracking-wider text-neutral-700">
                    revokes at google
                  </span>
                </>
              ) : (
                <button
                  onClick={() => void connect()}
                  disabled={busy !== null || !status.can_connect}
                  className="rounded-lg bg-white px-3 py-1.5 text-[11px] font-medium text-black transition hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-raised disabled:text-neutral-600"
                >
                  {busy === "connect" ? "Opening Google…" : "Connect Gmail"}
                </button>
              )}
            </div>
          )}

          {loading && !status && (
            <p className="font-mono text-[9px] uppercase tracking-wider text-neutral-600">
              checking connection…
            </p>
          )}
        </div>
      </div>

      <div className="mt-3 rounded-xl border border-line bg-surface/40 p-3.5">
        <p className="font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
          How mail is handled
        </p>
        <ul className="mt-2 space-y-1.5">
          {[
            "Only gmail.readonly is requested — Atlas cannot send, delete or label mail.",
            "Message bodies are fetched for one question and discarded afterwards.",
            "OTP, password-reset and security-alert emails are dropped before the model sees them.",
            "A no-training model provider answers questions that use mail.",
            "Disconnect revokes access at Google and deletes the stored refresh token.",
          ].map((line) => (
            <li key={line} className="flex gap-2 text-[11px] leading-relaxed text-neutral-500">
              <Check className="mt-0.5 h-3 w-3 shrink-0 text-neutral-600" />
              <span>{line}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-3 space-y-1.5">
        <p className="px-1 font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
          Up next
        </p>
        {[
          { name: "Notion", note: "Search pages and databases" },
          { name: "Jira", note: "Search issues and project updates" },
        ].map((connector) => (
          <div
            key={connector.name}
            className="flex items-center gap-2.5 rounded-xl border border-line/70 bg-surface/30 px-3 py-2.5"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-line bg-surface text-neutral-700">
              <Plug className="h-3.5 w-3.5" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[12px] text-neutral-400">{connector.name}</p>
              <p className="text-[10px] text-neutral-700">{connector.note}</p>
            </div>
            <span className="rounded border border-line px-1.5 py-0.5 font-mono text-[8px] uppercase tracking-wider text-neutral-700">
              soon
            </span>
          </div>
        ))}
      </div>
    </Drawer>
  );
}
