import { useState, type ChangeEvent, type KeyboardEvent } from "react";

import { ArrowUp, Paperclip } from "./Icons";

interface Props {
  onSend: (question: string) => void;
  onAttach: () => void;
  disabled: boolean;
}

export default function Composer({ onSend, onAttach, disabled }: Props) {
  const [value, setValue] = useState("");
  const [rows, setRows] = useState(1);

  function submit() {
    const question = value.trim();
    if (!question || disabled) return;
    setValue("");
    onSend(question);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  function handleInput(event: ChangeEvent<HTMLTextAreaElement>) {
    const textarea = event.target;
    const paddingTop = parseInt(window.getComputedStyle(textarea).paddingTop);
    const paddingBottom = parseInt(window.getComputedStyle(textarea).paddingBottom);
    const fontSize = parseInt(window.getComputedStyle(textarea).fontSize);
    const lineHeight = parseFloat(window.getComputedStyle(textarea).lineHeight);
    const rawHeight = textarea.scrollHeight - paddingTop - paddingBottom;
    // Only grow if the user has typed more than one character – a single
    // letter often exceeds 1 row because of line‑height, which we now
    // account for by dividing by fontSize × lineHeight.
    const newRows = Math.max(
      1,
      Math.min(
        8,
        Math.ceil(rawHeight / (fontSize * lineHeight))
      )
    );
    // Reset to 1 row when the field is cleared, otherwise grow only after
    // the user has typed at least two characters.
    if (event.target.value.length === 0) {
      setRows(1);
    } else if (event.target.value.length > 1 && newRows !== rows) {
      setRows(newRows);
    }
  }

  return (
    <div className="relative z-10 shrink-0 px-4 pb-4 pt-3 sm:px-6 sm:pb-5">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-x-0 -top-10 h-10 bg-gradient-to-t from-canvas to-transparent"
      />

      <div className="mx-auto w-full max-w-[760px]">
        <div className="card-lift relative rounded-2xl border border-line bg-surface/90 p-1.5 backdrop-blur-xl transition duration-200 focus-within:border-neutral-600 focus-within:shadow-[0_0_0_1px_rgba(255,255,255,0.06),0_0_50px_-12px_rgba(255,255,255,0.10)]">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-12 top-0 h-px bg-gradient-to-r from-transparent via-white/25 to-transparent"
          />
          <div className="flex items-end gap-1">
            <button
              type="button"
              onClick={onAttach}
              title="Add a document"
              aria-label="Add a document"
              className="mb-0.5 shrink-0 rounded-lg p-2 text-neutral-600 transition hover:bg-white/5 hover:text-neutral-300"
            >
              <Paperclip className="h-4 w-4" />
            </button>

            <textarea
              value={value}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={onKeyDown}
              rows={rows}
              placeholder="Ask about the workspace…"
              className="flex-1 bg-transparent px-1.5 py-2 text-[14.5px] leading-6 text-neutral-100 outline-none placeholder:text-neutral-600 resize-none"
              onInput={handleInput}
            />

            <button
              onClick={submit}
              disabled={disabled || !value.trim()}
              className="mb-0.5 flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-white pl-3.5 pr-2.5 text-[13px] font-medium text-black transition hover:bg-neutral-200 active:scale-[0.98] disabled:cursor-not-allowed disabled:bg-raised disabled:text-neutral-600"
            >
              {disabled ? "…" : "Ask"}
              <ArrowUp className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        <div className="mt-2 flex items-center justify-between px-1 font-mono text-[9px] uppercase tracking-[0.12em] text-neutral-700">
          <span className="flex items-center gap-1.5">
            <span className="h-1 w-1 rounded-full bg-neutral-700" />
            answers cite verified sources only
          </span>
          <span className="hidden items-center gap-1 sm:flex">
            enter to send <span className="text-neutral-800">·</span> shift enter
            for a new line
          </span>
        </div>
      </div>
    </div>
  );
}
