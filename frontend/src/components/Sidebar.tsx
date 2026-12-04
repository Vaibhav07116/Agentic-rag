import type { Thread } from "../lib/types";

interface Props {
  threads: Thread[];
  activeId: string | null;
  email: string | null;
  isAnonymous: boolean;
  backendOk: boolean | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (id: string) => void;
  onOpenMemory: () => void;
  onOpenDocuments: () => void;
  onSignOut: () => void;
}

export default function Sidebar({
  threads,
  activeId,
  email,
  isAnonymous,
  backendOk,
  onSelect,
  onNew,
  onDelete,
  onOpenMemory,
  onOpenDocuments,
  onSignOut,
}: Props) {
  return (
    <aside className="hidden w-72 shrink-0 flex-col border-r border-white/10 bg-slate-950/80 md:flex">
      <div className="flex items-center gap-2 px-5 py-5">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/15 text-sm text-indigo-300 ring-1 ring-indigo-400/30">
          ⌘
        </div>
        <div>
          <p className="text-sm font-semibold leading-none text-white">Atlas</p>
          <p className="mt-1 text-[11px] leading-none text-slate-500">
            cited answers
          </p>
        </div>
        <span
          title={backendOk ? "API and database reachable" : "API unreachable"}
          className={`ml-auto h-2 w-2 rounded-full ${
            backendOk === null
              ? "bg-slate-600"
              : backendOk
                ? "bg-emerald-400"
                : "bg-rose-400"
          }`}
        />
      </div>

      <div className="px-3">
        <button
          onClick={onNew}
          className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-left text-sm font-medium text-slate-200 transition hover:bg-white/10"
        >
          + New conversation
        </button>
      </div>

      <div className="mt-4 flex-1 overflow-y-auto px-3 pb-3">
        <p className="px-2 pb-2 text-[11px] font-medium uppercase tracking-wider text-slate-600">
          Conversations
        </p>
        {threads.length === 0 && (
          <p className="px-2 text-xs leading-relaxed text-slate-600">
            No conversations yet. Ask something to start one.
          </p>
        )}
        <ul className="space-y-0.5">
          {threads.map((thread) => (
            <li key={thread.id} className="group relative">
              <button
                onClick={() => onSelect(thread.id)}
                className={`w-full truncate rounded-lg py-2 pl-2 pr-8 text-left text-sm transition ${
                  thread.id === activeId
                    ? "bg-indigo-500/15 text-indigo-200"
                    : "text-slate-400 hover:bg-white/5 hover:text-slate-200"
                }`}
                title={thread.title}
              >
                {thread.title}
              </button>
              <button
                onClick={() => onDelete(thread.id)}
                title="Delete conversation"
                className="absolute right-1 top-1/2 hidden -translate-y-1/2 rounded p-1 text-slate-600 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:block"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      </div>

      <div className="border-t border-white/10 p-3">
        <button
          onClick={onOpenDocuments}
          className="w-full rounded-lg px-2 py-2 text-left text-sm text-slate-400 transition hover:bg-white/5 hover:text-slate-200"
        >
          Documents
        </button>
        <button
          onClick={onOpenMemory}
          className="w-full rounded-lg px-2 py-2 text-left text-sm text-slate-400 transition hover:bg-white/5 hover:text-slate-200"
        >
          Memory
        </button>
        <div className="mt-1 flex items-center gap-2 rounded-lg px-2 py-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-full bg-slate-800 text-xs text-slate-400">
            {isAnonymous ? "G" : (email?.[0] ?? "U").toUpperCase()}
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs text-slate-300">
              {isAnonymous ? "Guest session" : email}
            </p>
            <p className="text-[10px] text-slate-600">
              {isAnonymous ? "anonymous Supabase user" : "signed in"}
            </p>
          </div>
          <button
            onClick={onSignOut}
            title="Sign out"
            className="rounded p-1 text-slate-600 transition hover:text-slate-300"
          >
            ⏻
          </button>
        </div>
      </div>
    </aside>
  );
}
