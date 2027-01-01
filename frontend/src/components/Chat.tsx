import { useEffect, useRef, useState } from "react";

import CitationText from "./CitationText";
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  Copy,
  Mark,
} from "./Icons";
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
  documentSuggestions: { title: string; questions: string[] } | null;
  error: string | null;
  activeMarker: number | null;
  onCite: (marker: number) => void;
  onExample: (question: string) => void;
  onSuggestedQuestion: (question: string) => void;
}

const EXAMPLES = [
  {
    tag: "Decisions",
    question: "Summarize the key decisions in my documents.",
  },
  {
    tag: "Deadlines",
    question: "What deadlines are mentioned in my workspace?",
  },
  {
    tag: "Risks",
    question: "What blockers or open risks are listed?",
  },
];

const CAPABILITIES = ["PDF & text uploads", "Gmail · optional", "Cited answers"];

export default function Chat({
  messages,
  streaming,
  documentSuggestions,
  error,
  activeMarker,
  onCite,
  onExample,
  onSuggestedQuestion,
}: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, streaming?.answer, streaming?.status, error]);

  const empty = messages.length === 0 && !streaming && !documentSuggestions;

  async function copyMessage(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(key);
      window.setTimeout(() => setCopied((current) => (current === key ? null : current)), 1600);
    } catch {
      // Clipboard access can be denied; the answer is still on screen.
    }
  }

  return (
    <div ref={scroller} className="relative flex-1 overflow-y-auto overflow-x-hidden">
      <div className="mx-auto w-full max-w-[760px] px-5 pb-10 pt-8 md:px-8">
        {empty && (
          <div className="relative pb-6 pt-6 text-center md:pt-16">
            <div
              aria-hidden
              className="aurora pointer-events-none absolute left-1/2 top-4 h-64 w-[560px] -translate-x-1/2 opacity-90"
            />
            <div
              aria-hidden
              className="beam pointer-events-none absolute left-1/2 top-0 h-[380px] w-[820px] -translate-x-1/2 opacity-70"
            />

            <div className="relative">
              <span className="inline-flex items-center gap-2 rounded-full border border-line bg-surface/70 px-3 py-1 font-mono text-[10px] uppercase tracking-[0.16em] text-neutral-400 backdrop-blur">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.6)]" />
                Answers grounded in your sources
              </span>

              <h2 className="mx-auto mt-6 max-w-2xl text-[34px] font-semibold leading-[1.08] tracking-[-0.03em] text-white sm:text-5xl">
                {["Ask", "your", "workspace.", "Get", "cited", "answers."].map(
                  (word, index) => (
                    <span
                      key={word}
                      className={`hero-word ${
                        index >= 3 ? "text-gradient" : ""
                      }`}
                      style={{ animationDelay: `${120 + index * 90}ms` }}
                    >
                      {word}
                      {index < 3 ? "\u00A0" : ""}
                    </span>
                  ),
                )}
              </h2>

              <p
                className="hero-fade mx-auto mt-4 max-w-lg text-balance text-[14px] leading-relaxed text-neutral-500"
                style={{ animationDelay: "560ms" }}
              >
                Ask about uploaded PDFs and text, or connect Gmail for questions about your mail. Atlas cites the evidence it finds and says when it cannot verify an answer.
              </p>
            </div>

            <div
              className="hero-fade relative mx-auto mt-9 grid max-w-2xl gap-2 sm:grid-cols-3"
              style={{ animationDelay: "780ms" }}
            >
              {EXAMPLES.map((example) => (
                <button
                  key={example.question}
                  onClick={() => onExample(example.question)}
                  className="card-lift group relative overflow-hidden rounded-xl border border-line bg-surface/60 p-3.5 text-left transition duration-200 hover:-translate-y-0.5 hover:border-neutral-700 hover:bg-surface"
                >
                  <div
                    aria-hidden
                    className="pointer-events-none absolute inset-x-0 -top-16 h-24 bg-[radial-gradient(50%_100%_at_50%_100%,rgba(255,255,255,0.10),transparent)] opacity-0 transition group-hover:opacity-100"
                  />
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[9px] uppercase tracking-[0.16em] text-neutral-600">
                      {example.tag}
                    </span>
                    <ArrowUpRight className="h-3.5 w-3.5 text-neutral-700 transition group-hover:text-neutral-300" />
                  </div>
                  <p className="mt-3 text-[12.5px] leading-snug text-neutral-400 transition group-hover:text-neutral-200">
                    {example.question}
                  </p>
                </button>
              ))}
            </div>

            <div
              className="hero-fade relative mt-6 flex flex-wrap items-center justify-center gap-1.5"
              style={{ animationDelay: "920ms" }}
            >
              {CAPABILITIES.map((family) => (
                <span
                  key={family}
                  className="rounded-full border border-line/70 bg-surface/40 px-2.5 py-1 font-mono text-[9px] uppercase tracking-wider text-neutral-600"
                >
                  {family}
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="space-y-8">
          {messages.map((message, index) => {
            const key = message.id ?? String(index);
            if (message.role === "user") {
              return (
                <div key={key} className="animate-fade-up flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-br-md border border-line bg-raised px-4 py-2.5 text-[14.5px] leading-6 text-neutral-100">
                    {message.content}
                  </div>
                </div>
              );
            }

            return (
              <div key={key} className="group/message animate-fade-up">
                <div className="mb-2 flex items-center gap-2">
                  <span className="flex h-5 w-5 items-center justify-center rounded-md bg-white text-black">
                    <Mark className="h-3 w-3" />
                  </span>
                  <span className="font-mono text-[10px] uppercase tracking-[0.18em] text-neutral-500">
                    Atlas
                  </span>
                  {message.insufficient ? (
                    <span
                      title="The retrieved evidence did not answer this question, so the system refused rather than guess."
                      className="rounded border border-amber-400/20 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-amber-300"
                    >
                      no supporting evidence
                    </span>
                  ) : (
                    typeof message.confidence === "number" &&
                    message.confidence > 0 && (
                      <span className="rounded border border-line bg-surface px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-neutral-500">
                        confidence {message.confidence.toFixed(2)}
                      </span>
                    )
                  )}
                  <button
                    onClick={() => void copyMessage(key, message.content)}
                    aria-label="Copy answer"
                    title="Copy answer"
                    className="ml-auto rounded-md p-1 text-neutral-600 opacity-0 transition hover:bg-white/5 hover:text-neutral-300 group-hover/message:opacity-100"
                  >
                    {copied === key ? (
                      <Check className="h-3.5 w-3.5 text-emerald-400" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>
                <div className="pl-7">
                  <CitationText
                    text={message.content}
                    refs={message.citations}
                    activeMarker={activeMarker}
                    onCite={onCite}
                  />
                </div>
              </div>
            );
          })}

          {documentSuggestions && !streaming && (
            <section aria-label={`Suggested questions about ${documentSuggestions.title}`}>
              <h3 className="mb-3 pl-7 text-[12px] font-medium text-neutral-400">
                Try asking about {documentSuggestions.title}
              </h3>
              <div className="grid gap-2 sm:grid-cols-3">
                {documentSuggestions.questions.map((question) => (
                  <button
                    key={question}
                    type="button"
                    onClick={() => onSuggestedQuestion(question)}
                    className="card-lift rounded-xl border border-line bg-surface/60 p-3 text-left text-[12px] leading-snug text-neutral-400 transition hover:-translate-y-0.5 hover:border-neutral-700 hover:bg-surface hover:text-neutral-200"
                  >
                    {question}
                  </button>
                ))}
              </div>
            </section>
          )}

          {streaming && (
            <div className="animate-fade-up">
              <div className="mb-2 flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-md bg-white text-black">
                  <Mark className="h-3 w-3" />
                </span>
                <span className="font-mono text-[10px] uppercase tracking-[0.18em] text-neutral-500">
                  Atlas
                </span>
                {streaming.status === "retrieving" && (
                  <span className="font-mono text-[10px] text-neutral-600">
                    searching{" "}
                    {streaming.tools.length ? streaming.tools.join(", ") : "the workspace"}…
                  </span>
                )}
                {streaming.status === "writing" && streaming.sources.length > 0 && (
                  <span className="font-mono text-[10px] text-neutral-600">
                    reading {streaming.sources.length} sources
                  </span>
                )}
              </div>

              <div className="pl-7">
                {streaming.status === "retrieving" && !streaming.answer && (
                  <div className="space-y-2.5 py-1">
                    <div className="flex items-center gap-1.5">
                      <span className="dot-pulse h-1 w-1 rounded-full bg-neutral-400" />
                      <span className="dot-pulse h-1 w-1 rounded-full bg-neutral-400 [animation-delay:150ms]" />
                      <span className="dot-pulse h-1 w-1 rounded-full bg-neutral-400 [animation-delay:300ms]" />
                      <span className="ml-1 font-mono text-[10px] uppercase tracking-wider text-neutral-600">
                        retrieving evidence
                      </span>
                    </div>
                    <div className="shimmer h-3 w-4/5 rounded-full" />
                    <div className="shimmer h-3 w-3/5 rounded-full" />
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
                    <span className="caret h-4 bg-neutral-300" />
                  </>
                )}
              </div>
            </div>
          )}

          {error && (
            <div className="flex gap-3 rounded-xl border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <p className="text-[13px] leading-relaxed text-rose-200">{error}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
