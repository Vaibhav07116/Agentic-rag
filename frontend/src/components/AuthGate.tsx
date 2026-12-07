import { useEffect, useState, type FormEvent } from "react";

import { ArrowRight, Check, Google, Mark } from "./Icons";
import { supabase, supabaseAnonKey, supabaseUrl } from "../lib/supabase";

type Mode = "choice" | "email" | "sent";
type Busy = "google" | "guest" | "email" | null;

const FEATURES = [
  { label: "Citations verified", accent: true },
  { label: "Gmail · Notion · Jira", accent: false },
  { label: "No signup needed", accent: false },
];

export default function AuthGate() {
  const [mode, setMode] = useState<Mode>("choice");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState<Busy>(null);
  const [error, setError] = useState<string | null>(null);
  // null = still checking. A disabled Google button is better than sending the
  // user to a raw Supabase JSON error page when the provider is not enabled.
  const [googleEnabled, setGoogleEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${supabaseUrl}/auth/v1/settings`, {
      headers: { apikey: supabaseAnonKey },
      signal: controller.signal,
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((settings) => {
        if (settings) setGoogleEnabled(Boolean(settings.external?.google));
      })
      .catch(() => {
        if (!controller.signal.aborted) setGoogleEnabled(false);
      });
    return () => controller.abort();
  }, []);

  // Google can send the user back with ?error=access_denied (or an OAuth
  // error). Surface it here instead of silently showing the login screen.
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const hash = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const message =
      query.get("error_description") ??
      query.get("error") ??
      hash.get("error_description") ??
      hash.get("error");
    if (!message) return;
    setError(decodeURIComponent(message.replace(/\+/g, " ")));
    window.history.replaceState({}, "", window.location.pathname);
  }, []);

  async function startGoogle() {
    setBusy("google");
    setError(null);
    const { error: authError } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: {
        // The default flow redirects this tab, not a popup. No duplicate tab.
        redirectTo: window.location.origin,
        queryParams: { prompt: "select_account" },
      },
    });
    if (authError) {
      const disabled = authError.message
        .toLowerCase()
        .includes("provider is not enabled");
      setError(
        disabled
          ? "Google sign-in is not enabled in Supabase yet. Enable Authentication → Providers → Google, then reload."
          : authError.message,
      );
      setBusy(null);
    }
    // On success the browser navigates to Google in this same tab.
  }

  async function startGuest() {
    setBusy("guest");
    setError(null);
    const { error: authError } = await supabase.auth.signInAnonymously();
    if (authError) {
      setError(
        authError.message.includes("anonymous_provider_disabled")
          ? "Guest sign-in is disabled in Supabase. Enable Authentication → Sign In / Providers → Anonymous sign-ins, then reload."
          : authError.message,
      );
      setBusy(null);
    }
    // On success the auth listener in App swaps this screen for the workspace.
  }

  async function sendLink(event: FormEvent) {
    event.preventDefault();
    setBusy("email");
    setError(null);
    const { error: authError } = await supabase.auth.signInWithOtp({
      email: email.trim(),
      options: { emailRedirectTo: window.location.origin },
    });
    setBusy(null);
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
                onClick={startGoogle}
                disabled={busy !== null || googleEnabled !== true}
                title={
                  googleEnabled === false
                    ? "Enable the Google provider in Supabase → Authentication → Providers."
                    : undefined
                }
                className="group flex w-full items-center justify-center gap-2 rounded-xl bg-white px-4 py-3 text-[13px] font-medium text-black transition hover:bg-neutral-200 active:scale-[0.99] disabled:cursor-not-allowed disabled:bg-neutral-800 disabled:text-neutral-500"
              >
                {busy === "google" ? (
                  "Opening Google…"
                ) : (
                  <>
                    <Google className="h-4 w-4" />
                    Continue with Google
                  </>
                )}
              </button>
              {googleEnabled === false && (
                <p className="text-center text-[10px] leading-relaxed text-neutral-600">
                  Google sign-in is not enabled in this Supabase project yet.
                </p>
              )}

              <button
                onClick={startGuest}
                disabled={busy !== null}
                className="group flex w-full items-center justify-center gap-2 rounded-xl border border-line bg-transparent px-4 py-3 text-[13px] font-medium text-neutral-200 transition hover:border-neutral-700 hover:bg-white/[0.03] hover:text-white disabled:cursor-not-allowed disabled:text-neutral-500"
              >
                {busy === "guest" ? "Starting a session…" : "Try the demo — no signup"}
                {busy !== "guest" && (
                  <ArrowRight className="h-4 w-4 transition group-hover:translate-x-0.5" />
                )}
              </button>

              <button
                onClick={() => setMode("email")}
                disabled={busy !== null}
                className="w-full rounded-xl px-4 py-2 text-[11px] text-neutral-500 transition hover:text-neutral-200 disabled:cursor-not-allowed"
              >
                Sign in with email instead
              </button>

              <p className="pt-1 text-center text-[11px] leading-relaxed text-neutral-600">
                Google sign-in shares your name and email — not your mail. A
                guest session is a real, signed-in user; adding an email later
                keeps your history.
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
                disabled={busy !== null}
                className="w-full rounded-xl bg-white px-4 py-3 text-[13px] font-medium text-black transition hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-neutral-800 disabled:text-neutral-500"
              >
                {busy === "email" ? "Sending…" : "Send magic link"}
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
