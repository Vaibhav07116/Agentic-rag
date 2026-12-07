import type { SVGProps } from "react";

interface IconProps extends SVGProps<SVGSVGElement> {
  className?: string;
}

function base(props: IconProps) {
  return {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.6,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
    ...props,
  };
}

export function Mark({ className, ...rest }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.1}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
      {...rest}
    >
      <path d="M5 19 12 5l7 14" />
      <path d="M8.4 14h7.2" />
    </svg>
  );
}

export function Plus({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M12 5v14M5 12h14" />
    </svg>
  );
}

export function Menu({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M4 7h16M4 12h16M4 17h16" />
    </svg>
  );
}

export function X({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="m6 6 12 12M18 6 6 18" />
    </svg>
  );
}

export function ChevronRight({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="m9 6 6 6-6 6" />
    </svg>
  );
}

export function ArrowUp({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M12 19V5M6 11l6-6 6 6" />
    </svg>
  );
}

export function ArrowRight({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  );
}

export function ArrowUpRight({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M7 17 17 7M8 7h9v9" />
    </svg>
  );
}

export function Search({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4 4" />
    </svg>
  );
}

export function FileText({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5M9 13h6M9 17h4" />
    </svg>
  );
}

export function Brain({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M9.5 4.5a2.5 2.5 0 0 0-2.5 2.5 2.5 2.5 0 0 0-1 4.8A2.7 2.7 0 0 0 8 16.6 2.4 2.4 0 0 0 12 18V5.5a2 2 0 0 0-2.5-1Z" />
      <path d="M14.5 4.5A2.5 2.5 0 0 1 17 7a2.5 2.5 0 0 1 1 4.8 2.7 2.7 0 0 1-2 4.8A2.4 2.4 0 0 1 12 18" />
      <path d="M9 9h1.5M13.5 9H15M8 13h1.5M14.5 13H16" />
    </svg>
  );
}

export function Layers({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="m12 3 9 5-9 5-9-5 9-5Z" />
      <path d="m3 13 9 5 9-5" />
    </svg>
  );
}

export function Trash({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6" />
    </svg>
  );
}

export function LogOut({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4" />
      <path d="M10 17l5-5-5-5M15 12H3" />
    </svg>
  );
}

export function Check({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="m4 12 5 5L20 6" />
    </svg>
  );
}

export function AlertTriangle({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M12 4 2.8 20h18.4L12 4Z" />
      <path d="M12 10v4M12 17.2v.1" />
    </svg>
  );
}

export function Copy({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1" />
    </svg>
  );
}

export function Sparkles({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6L12 3Z" />
      <path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2Z" />
    </svg>
  );
}

export function Paperclip({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M20 11.5 12 19.5a5 5 0 0 1-7-7l8-8a3.5 3.5 0 0 1 5 5l-8 8a2 2 0 0 1-3-3l7-7" />
    </svg>
  );
}

export function Database({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <ellipse cx="12" cy="5" rx="7" ry="3" />
      <path d="M5 5v7c0 1.7 3.1 3 7 3s7-1.3 7-3V5" />
      <path d="M5 12v7c0 1.7 3.1 3 7 3s7-1.3 7-3v-7" />
    </svg>
  );
}

export function Command({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6Z" />
    </svg>
  );
}

/** Monochrome Google "G" so it sits inside the black-and-white palette. */
export function Google({ className, ...rest }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      className={className}
      {...rest}
    >
      <path d="M21.35 11.1h-9.17v2.73h6.51c-.33 3.81-3.5 5.44-6.5 5.44C8.36 19.27 5 16.25 5 12c0-4.1 3.2-7.27 7.2-7.27 3.09 0 4.9 1.97 4.9 1.97L19 4.72S16.56 2 12.1 2C6.42 2 2.03 6.8 2.03 12c0 5.05 4.13 10 10.22 10 5.35 0 9.25-3.67 9.25-9.09 0-1.15-.15-1.81-.15-1.81Z" />
    </svg>
  );
}

/** A plug, for the Connections drawer and sidebar entry. */
export function Plug({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0V8ZM12 16v5" />
    </svg>
  );
}

/** An envelope, for the Gmail connector card. */
export function Mail({ className, ...rest }: IconProps) {
  return (
    <svg {...base({ className, ...rest })}>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="m3 7 9 6 9-6" />
    </svg>
  );
}
