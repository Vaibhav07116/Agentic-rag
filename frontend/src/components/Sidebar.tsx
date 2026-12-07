import {
  Brain,
  FileText,
  LogOut,
  Mark,
  Plug,
  Plus,
  Trash,
  X,
} from "./Icons";
import type { Thread } from "../lib/types";

interface Props {
  threads: Thread[];
  activeId: string | null;
  email: string | null;
  isAnonymous: boolean;
  backendOk: boolean | null;
  open: boolean;
  onClose: () => void;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (id: string) => void;
  onOpenMemory: () => void;
  onOpenDocuments: () => void;
  onOpenConnections: () => void;
  onSignOut: () => void;
}

export default function Sidebar({
  threads,
  activeId,
  email,
  isAnonymous,
  backendOk,
  open,
  onClose,
  onSelect,
  onNew,
  onDelete,
  onOpenMemory,
  onOpenDocuments,
  onOpenConnections,
  onSignOut,
}: Props) {
  return (
    <>
      {open && (
        <button
          aria-label="Close conversations"
          onClick={onClose}
          className="fixed inset-0 z-40 bg-black/70 backdrop-blur-sm md:hidden"
        />
      )}

      <aside
        className={`fixed inset-y-0 left-0 z-50 flex w-[272px] shrink-0 flex-col border-r border-line bg-panel transition-transform duration-300 ease-out md:static md:z-auto md:translate-x-0 ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex items-center gap-2.5 px-4 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-white text-black shadow-[0_0_0_1px_rgba(255,255,255,0.15)]">
            <Mark className="h-[18px] w-[18px]" />
          </div>
          <div className="min-w-0">
            <p className="text-[15px] font-semibold leading-none tracking-tight text-white">
              Atlas
            </p>
            <p className="mt-1.5 font-mono text-[9px] uppercase leading-none tracking-[0.22em] text-neutral-600">
              rag workspace
            </p>
          </div>
          <span
            title={backendOk ? "API and database reachable" : "API unreachable"}
            className={`ml-auto h-1.5 w-1.5 rounded-full ${
              backendOk === null
                ? "bg-neutral-600"
                : backendOk
                  ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.6)]"
                  : "bg-rose-400"
            }`}
          />
          <button
            onClick={onClose}
            aria-label="Close conversations"
            className="rounded-md p-1 text-neutral-500 transition hover:bg-white/5 hover:text-white md:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="px-3">
          <button
            onClick={onNew}
            className="group flex w-full items-center gap-2 rounded-lg bg-white px-3 py-2 text-left text-[13px] font-medium text-black transition hover:bg-neutral-200 active:scale-[0.99]"
          >
            <Plus className="h-4 w-4" />
            New conversation
            <span className="ml-auto rounded border border-black/10 bg-black/5 px-1.5 py-0.5 font-mono text-[9px] font-medium text-black/45">
              ⌘K
            </span>
          </button>
        </div>

        <div className="mt-5 px-3">
          <p className="px-2 pb-2 font-mono text-[9px] uppercase tracking-[0.18em] text-neutral-600">
            Library
          </p>
          <div className="space-y-0.5">
            <button
              onClick={onOpenDocuments}
              className="group flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-[13px] text-neutral-400 transition hover:bg-white/[0.04] hover:text-neutral-100"
            >
              <FileText className="h-4 w-4 text-neutral-600 transition group-hover:text-neutral-300" />
              Files
            </button>
            <button
              onClick={onOpenMemory}
              className="group flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-[13px] text-neutral-400 transition hover:bg-white/[0.04] hover:text-neutral-100"
            >
              <Brain className="h-4 w-4 text-neutral-600 transition group-hover:text-neutral-300" />
              Memory
            </button>
            <button
              onClick={onOpenConnections}
              className="group flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-[13px] text-neutral-400 transition hover:bg-white/[0.04] hover:text-neutral-100"
            >
              <Plug className="h-4 w-4 text-neutral-600 transition group-hover:text-neutral-300" />
              Connections
            </button>
          </div>
        </div>

        <div className="mt-5 flex min-h-0 flex-1 flex-col px-3 pb-3">
          <div className="flex items-center justify-between px-2 pb-2">
            <p className="font-mono text-[9px] uppercase tracking-[0.18em] text-neutral-600">
              Conversations
            </p>
            {threads.length > 0 && (
              <span className="font-mono text-[9px] text-neutral-700">
                {threads.length}
              </span>
            )}
          </div>

          <div className="-mx-1 flex-1 overflow-y-auto px-1 pb-1">
            {threads.length === 0 && (
              <p className="px-2 py-3 text-xs leading-relaxed text-neutral-600">
                No conversations yet. Ask something to start one.
              </p>
            )}
            <ul className="space-y-0.5">
              {threads.map((thread) => {
                const active = thread.id === activeId;
                return (
                  <li key={thread.id} className="group relative">
                    {active && (
                      <span className="absolute inset-y-1.5 left-0 w-[2px] rounded-full bg-white" />
                    )}
                    <button
                      onClick={() => onSelect(thread.id)}
                      className={`w-full truncate rounded-lg py-2 pl-3 pr-8 text-left text-[13px] transition ${
                        active
                          ? "bg-white/[0.07] text-white"
                          : "text-neutral-400 hover:bg-white/[0.04] hover:text-neutral-100"
                      }`}
                      title={thread.title}
                    >
                      {thread.title}
                    </button>
                    <button
                      onClick={() => onDelete(thread.id)}
                      aria-label="Delete conversation"
                      title="Delete conversation"
                      className="absolute right-1 top-1/2 hidden -translate-y-1/2 rounded-md p-1 text-neutral-600 transition hover:bg-rose-500/10 hover:text-rose-300 group-hover:block"
                    >
                      <Trash className="h-3.5 w-3.5" />
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>

        <div className="border-t border-line p-3">
          <div className="flex items-center gap-2.5 rounded-lg px-1 py-1.5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-b from-neutral-600 to-neutral-800 font-mono text-[11px] font-medium text-white ring-1 ring-white/10">
              {isAnonymous ? "G" : (email?.[0] ?? "U").toUpperCase()}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-[12px] leading-tight text-neutral-300">
                {isAnonymous ? "Guest session" : email}
              </p>
              <p className="mt-0.5 font-mono text-[9px] uppercase tracking-wider text-neutral-600">
                {isAnonymous ? "anonymous user" : "signed in"}
              </p>
            </div>
            <button
              onClick={onSignOut}
              title="Sign out"
              aria-label="Sign out"
              className="rounded-md p-1.5 text-neutral-600 transition hover:bg-white/5 hover:text-neutral-200"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </aside>
    </>
  );
}
