import type { ReactNode } from "react";

import { X } from "./Icons";

interface Props {
  open: boolean;
  title: string;
  description: string;
  icon: ReactNode;
  closeLabel: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

export default function Drawer({
  open,
  title,
  description,
  icon,
  closeLabel,
  onClose,
  children,
  footer,
}: Props) {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <button
        aria-label={closeLabel}
        onClick={onClose}
        className="absolute inset-0 bg-black/70 backdrop-blur-sm"
      />
      <div className="animate-slide-in relative flex h-full w-full max-w-md flex-col border-l border-line bg-panel shadow-[0_0_80px_rgba(0,0,0,0.8)]">
        <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="flex min-w-0 items-start gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line bg-surface text-neutral-400">
              {icon}
            </div>
            <div className="min-w-0">
              <h2 className="text-sm font-semibold tracking-tight text-white">
                {title}
              </h2>
              <p className="mt-1 text-[11px] leading-relaxed text-neutral-500">
                {description}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label={closeLabel}
            className="rounded-lg p-1.5 text-neutral-500 transition hover:bg-white/5 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4">{children}</div>

        {footer && <div className="border-t border-line p-4">{footer}</div>}
      </div>
    </div>
  );
}
