import { useState, type KeyboardEvent } from "react";

interface Props {
  onSend: (question: string) => void;
  disabled: boolean;
}

export default function Composer({ onSend, disabled }: Props) {
  const [value, setValue] = useState("");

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

  return (
    <div className="border-t border-white/10 bg-slate-950/80 px-4 py-4 backdrop-blur">
      <div className="mx-auto w-full max-w-3xl">
        <div className="flex items-end gap-2 rounded-2xl border border-white/10 bg-slate-900/70 p-2 focus-within:border-indigo-400/40">
          <textarea
            value={value}
            onChange={(event) => setValue(event.target.value)}
            onKeyDown={onKeyDown}
            rows={1}
            placeholder="Ask about the workspace…"
            className="max-h-40 min-h-[2.5rem] flex-1 resize-none bg-transparent px-3 py-2 text-[15px] leading-6 text-slate-100 outline-none placeholder:text-slate-600"
          />
          <button
            onClick={submit}
            disabled={disabled || !value.trim()}
            className="mb-0.5 rounded-xl bg-indigo-500 px-4 py-2 text-sm font-medium text-white transition hover:bg-indigo-400 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {disabled ? "…" : "Ask"}
          </button>
        </div>
        <p className="mt-2 text-center text-[11px] text-slate-600">
          Enter to send · Shift+Enter for a new line · answers cite verified sources only
        </p>
      </div>
    </div>
  );
}
