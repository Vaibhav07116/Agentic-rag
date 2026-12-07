import type { Session } from "@supabase/supabase-js";
import { lazy, Suspense, useEffect, useState } from "react";

import AuthGate from "./components/AuthGate";
import GravityGrid from "./components/GravityGrid";
import { Mark } from "./components/Icons";
import { supabase } from "./lib/supabase";

// The workspace (chat, composer, drawers, command palette) is most of the
// bundle, but a signed-out visitor never needs it. Loading it on demand keeps
// the login screen small without changing the signed-in experience.
const Workspace = lazy(() => import("./components/Workspace"));

function Loading({ label }: { label: string }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 bg-canvas">
      <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white text-black">
        <Mark className="h-5 w-5" />
      </div>
      <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-neutral-600">
        {label}
      </p>
    </div>
  );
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

  let content;
  if (loading) {
    content = <Loading label="Loading workspace" />;
  } else if (!session) {
    content = <AuthGate />;
  } else {
    content = (
      <Suspense fallback={<Loading label="Opening workspace" />}>
        <Workspace session={session} />
      </Suspense>
    );
  }

  return (
    <>
      <GravityGrid />
      {/* Keeps the app above the fixed mesh, which is a positioned layer. */}
      <div className="relative z-10 h-full">{content}</div>
    </>
  );
}
