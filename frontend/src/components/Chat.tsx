import { useEffect, useRef } from "react";

import CitationText from "./CitationText";
import type { Message, Source } from "../lib/types";

export interface StreamingState {
  answer: string;
  sources: Source[];
  status: "retrieving" | "writing";
  tools: string[];
}

interface Props {
  messages: Message[];
  streaming: StreamingState | null;
  error: string | null;
  activeMarker: number | null;
  onCite: (marker: number) => void;
  onExample: (question: string) => void;
}

const EXAMPLES = [
  "When is the Atlas cutover, and what could delay it?",
  "What is blocking ATLAS-142?",
  "What did the cutover rehearsal find?",
];

export default function Chat({
  messages,
  streaming,
  error,
  activeMarker,
  onCite,
  onExample,
}: Props) {
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, streaming?.answer, streaming?.status, error]);

  const empty = messages.length === 0 && !streaming;

  return (
    <div ref={scroller} className="flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-3xl px-5 py-8">
        {empty && (
          <div className="animate-fade-up pt-10 text-center">
            <h2 className="text-xl font-semibold text-white">
              Ask the demo workspace
            </h2>
            <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-slate-400">
              Thirteen fictional documents from Gmail, Notion, Jira and notes are
              indexed. Answers cite them, and the server rejects citations the
              model invents.
            </p>
            <div className="mt-6 space-y-2">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  onClick={() => onExample(example)}
                  className="mx-auto block w-full max-w-md rounded-xl border border-white/10 bg-slate-900/60 px-4 py-3 text-left text-sm text-slate-300 transition hover:border-indigo-400/40 hover:bg-slate-900"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="space-y-6">
          {messages.map((message, index) =>
            message.role === "user" ? (
              <div key={message.id ?? index} className="flex justify-end">
                <div className="max-w-[85%] rounded-2xl rounded-br-md bg-indigo-500/15 px-4 py-2.5 text-[15px] leading-6 text-indigo-100 ring-1 ring-indigo-400/20">
                  {message.content}
                </div>
              </div>
            ) : (
              <div key={message.id ?? index} className="animate-fade-up">
                <div className="mb-1.5 flex items-center gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                    Atlas
                  </span>
                  {message.insufficient ? (
                    <span
                      title="The retrieved evidence did not answer this question, so the system refused rather than guess."
                      className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300 ring-1 ring-amber-400/20"
                    >
                      no supporting evidence
                    </span>
                  ) : (
                    typeof message.confidence === "number" &&
                    message.confidence > 0 && (
                      <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-500">
                        confidence {message.confidence.toFixed(2)}
                      </span>
                    )
                  )}
                </div>
                <CitationText
                  text={message.content}
                  refs={message.citations}
                  activeMarker={activeMarker}
                  onCite={onCite}
                />
              </div>
            ),
          )}

          {streaming && (
            <div className="animate-fade-up">
              <div className="mb-1.5 flex items-center gap-2">
                <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                  Atlas
                </span>
                {streaming.status === "retrieving" && (
                  <span className="text-[11px] text-slate-500">
                    searching {streaming.tools.length ? streaming.tools.join(", ") : "the workspace"}…
                  </span>
                )}
                {streaming.status === "writing" && streaming.sources.length > 0 && (
                  <span className="text-[11px] text-slate-500">
                    reading {streaming.sources.length} sources
                  </span>
                )}
              </div>

              {streaming.status === "retrieving" && !streaming.answer && (
                <div className="flex items-center gap-2 py-1">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-indigo-400" />
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-indigo-400 [animation-delay:150ms]" />
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-indigo-400 [animation-delay:300ms]" />
                </div>
              )}

              {streaming.answer && (
                <>
                  <CitationText
                    text={streaming.answer}
                    refs={streaming.sources}
                    activeMarker={activeMarker}
                    onCite={onCite}
                  />
                  <span className="caret h-4 bg-indigo-400" />
                </>
              )}
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-rose-500/20 bg-rose-500/10 px-4 py-3 text-sm leading-relaxed text-rose-200">
              {error}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
