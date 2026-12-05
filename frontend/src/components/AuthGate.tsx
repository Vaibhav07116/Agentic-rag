import { useState, type FormEvent } from "react";

import { ArrowRight, Check, Mark } from "./Icons";
import { supabase } from "../lib/supabase";

type Mode = "choice" | "email" | "sent";

const FEATURES = [
  { label: "Citations verified", accent: true },
  { label: "Gmail · Notion · Jira", accent: false },
  { label: "No signup needed", accent: false },
];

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
    <div className="relative flex min-h-full items-center justify-center overflow-hidden px-5 py-12">
      <div
        aria-hidden
        className="aurora pointer-events-none absolute left-1/2 top-[-12%] h-[460px] w-[760px] -translate-x-1/2 opacity-90"
      />
      <div
        aria-hidden
        className="beam pointer-events-none absolute left-1/2 top-[-6%] h-[520px] w-[900px] -translate-x-1/2 opacity-70"
      />

      <div className="relative w-full max-w-[420px]">
        <div className="mb-8 text-center">
          <div className="card-lift mx-auto mb-5 flex h-11 w-11 items-center justify-center rounded-xl bg-white text-black shadow-[0_0_0_1px_rgba(255,255,255,0.15),0_12px_30px_-10px_rgba(255,255,255,0.25)]">
            <Mark className="h-6 w-6" />
          </div>
          <p className="font-mono text-[9px] uppercase tracking-[0.24em] text-neutral-600">
            agentic rag
          </p>
          <h1 className="mt-3 text-[30px] font-semibold leading-[1.1] tracking-[-0.03em] text-white">
            Ask your workspace <span className="text-gradient">anything.</span>
          </h1>
          <p className="mx-auto mt-3 max-w-[340px] text-[13px] leading-relaxed text-neutral-500">
            Answers grounded in Gmail, Notion and Jira — with citations the
            server verifies. Invented sources are rejected.
          </p>
        </div>

        <div className="card-lift relative rounded-2xl border border-line bg-surface/70 p-5 backdrop-blur-xl">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-14 top-0 h-px bg-gradient-to-r from-transparent via-white/25 to-transparent"
          />
          {mode === "choice" && (
            <div className="space-y-2.5">
              <button
                onClick={startGuest}
                disabled={busy}
                className="group flex w-full items-center justify-center gap-2 rounded-xl bg-white px-4 py-3 text-[13px] font-medium text-black transition hover:bg-neutral-200 active:scale-[0.99] disabled:cursor-not-allowed disabled:bg-neutral-800 disabled:text-neutral-500"
              >
                {busy ? "Starting a session…" : "Try the demo — no signup"}
                {!busy && (
                  <ArrowRight className="h-4 w-4 transition group-hover:translate-x-0.5" />
                )}
              </button>

              <button
                onClick={() => setMode("email")}
                className="w-full rounded-xl border border-line bg-transparent px-4 py-3 text-[13px] font-medium text-neutral-300 transition hover:border-neutral-700 hover:bg-white/[0.03] hover:text-white"
              >
                Sign in with email
              </button>

              <p className="pt-2 text-center text-[11px] leading-relaxed text-neutral-600">
                A guest session is a real, signed-in Supabase user. Your threads
                stay private to it; adding an email later keeps your history.
              </p>
            </div>
          )}

          {mode === "email" && (
            <form onSubmit={sendLink} className="space-y-3">
              <label
                className="block font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-500"
                htmlFor="email"
              >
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
                className="w-full rounded-xl border border-line bg-black/40 px-4 py-3 text-sm text-neutral-100 outline-none transition placeholder:text-neutral-600 focus:border-neutral-600 focus:ring-2 focus:ring-white/5"
              />
              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-xl bg-white px-4 py-3 text-[13px] font-medium text-black transition hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-neutral-800 disabled:text-neutral-500"
              >
                {busy ? "Sending…" : "Send magic link"}
              </button>
              <button
                type="button"
                onClick={() => setMode("choice")}
                className="w-full rounded-xl px-4 py-2 text-[11px] text-neutral-500 transition hover:text-neutral-200"
              >
                Back
              </button>
            </form>
          )}

          {mode === "sent" && (
            <div className="space-y-3 text-center">
              <div className="mx-auto flex h-9 w-9 items-center justify-center rounded-full border border-emerald-400/20 bg-emerald-500/10 text-emerald-400">
                <Check className="h-4 w-4" />
              </div>
              <p className="text-sm text-neutral-300">
                Check <span className="font-medium text-white">{email}</span> for
                a sign-in link.
              </p>
              <p className="text-[11px] leading-relaxed text-neutral-600">
                Supabase's free email service is rate-limited. If nothing
                arrives, use the guest option.
              </p>
              <button
                onClick={() => setMode("choice")}
                className="w-full rounded-xl border border-line bg-transparent px-4 py-2 text-[11px] text-neutral-300 transition hover:border-neutral-700 hover:bg-white/[0.03]"
              >
                Back
              </button>
            </div>
          )}

          {error && (
            <p className="mt-4 rounded-lg border border-rose-500/20 bg-rose-500/[0.06] px-3 py-2 text-[11px] leading-relaxed text-rose-200">
              {error}
            </p>
          )}
        </div>

        <div className="mt-3 grid grid-cols-3 gap-2">
          {FEATURES.map((feature) => (
            <div
              key={feature.label}
              className="rounded-lg border border-line/70 bg-surface/40 px-2 py-2.5 text-center"
            >
              <Check
                className={`mx-auto h-3 w-3 ${
                  feature.accent ? "text-emerald-400" : "text-neutral-600"
                }`}
              />
              <p className="mt-1.5 text-[9px] leading-tight text-neutral-600">
                {feature.label}
              </p>
            </div>
          ))}
        </div>

        <p className="mt-5 text-center text-[10px] leading-relaxed text-neutral-600">
          Demo data is fictional. Free-tier model inputs may be used to improve
          the provider's products.
        </p>
      </div>
    </div>
  );
}
