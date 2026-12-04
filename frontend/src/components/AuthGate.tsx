import { useState, type FormEvent } from "react";

import { supabase } from "../lib/supabase";

type Mode = "choice" | "email" | "sent";

export default function AuthGate() {
  const [mode, setMode] = useState<Mode>("choice");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function startGuest() {
    setBusy(true);
    setError(null);
    const { error: authError } = await supabase.auth.signInAnonymously();
    if (authError) {
      setError(
        authError.message.includes("anonymous_provider_disabled")
          ? "Guest sign-in is disabled in Supabase. Enable Authentication → Sign In / Providers → Anonymous sign-ins, then reload."
          : authError.message,
      );
      setBusy(false);
    }
    // On success the auth listener in App swaps this screen for the workspace.
  }

  async function sendLink(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const { error: authError } = await supabase.auth.signInWithOtp({
      email: email.trim(),
      options: { emailRedirectTo: window.location.origin },
    });
    setBusy(false);
    if (authError) setError(authError.message);
    else setMode("sent");
  }

  return (
    <div className="flex min-h-full items-center justify-center px-6 py-12">
      <div className="w-full max-w-md">
        <div className="mb-8 text-center">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-500/15 text-xl text-indigo-300 ring-1 ring-indigo-400/30">
            ⌘
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">
            Atlas
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-slate-400">
            Ask questions across Gmail, Notion and Jira. Every claim comes back
            with a citation that the server has verified — invented sources are
            rejected.
          </p>
        </div>

        <div className="rounded-2xl border border-white/10 bg-slate-900/60 p-6 shadow-xl shadow-black/30 backdrop-blur">
          {mode === "choice" && (
            <div className="space-y-3">
              <button
                onClick={startGuest}
                disabled={busy}
                className="w-full rounded-xl bg-indigo-500 px-4 py-3 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {busy ? "Starting a session…" : "Try the demo — no signup"}
              </button>
              <button
                onClick={() => setMode("email")}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-sm font-medium text-slate-200 transition hover:bg-white/10"
              >
                Sign in with email
              </button>
              <p className="pt-2 text-center text-xs leading-relaxed text-slate-500">
                A guest session is a real, signed-in Supabase user. Your threads
                stay private to it; adding an email later keeps your history.
              </p>
            </div>
          )}

          {mode === "email" && (
            <form onSubmit={sendLink} className="space-y-3">
              <label className="block text-sm font-medium text-slate-300" htmlFor="email">
                Email address
              </label>
              <input
                id="email"
                type="email"
                required
                autoFocus
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-xl border border-white/10 bg-slate-950/60 px-4 py-3 text-sm text-slate-100 outline-none transition placeholder:text-slate-600 focus:border-indigo-400/60"
              />
              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-xl bg-indigo-500 px-4 py-3 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:opacity-60"
              >
                {busy ? "Sending…" : "Send magic link"}
              </button>
              <button
                type="button"
                onClick={() => setMode("choice")}
                className="w-full rounded-xl px-4 py-2 text-xs text-slate-400 transition hover:text-slate-200"
              >
                Back
              </button>
            </form>
          )}

          {mode === "sent" && (
            <div className="space-y-3 text-center">
              <p className="text-sm text-slate-300">
                Check <span className="font-medium text-white">{email}</span> for
                a sign-in link.
              </p>
              <p className="text-xs text-slate-500">
                Supabase's free email service is rate-limited. If nothing arrives,
                use the guest option.
              </p>
              <button
                onClick={() => setMode("choice")}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-xs text-slate-300 transition hover:bg-white/10"
              >
                Back
              </button>
            </div>
          )}

          {error && (
            <p className="mt-4 rounded-lg border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-xs leading-relaxed text-rose-200">
              {error}
            </p>
          )}
        </div>

        <p className="mt-6 text-center text-xs text-slate-600">
          Demo data is fictional. Free-tier model inputs may be used to improve
          the provider's products.
        </p>
      </div>
    </div>
  );
}
