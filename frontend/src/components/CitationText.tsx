export interface MarkerRef {
  marker: number;
  source: string;
  title: string;
  uri: string;
}

interface Props {
  text: string;
  refs: MarkerRef[];
  activeMarker: number | null;
  onCite: (marker: number) => void;
}

/**
 * Render answer text, turning `[3]` into a clickable citation chip.
 *
 * Markers with no matching source are shown as a warning instead of a link:
 * the server should have replaced them with `[unverified]`, so seeing one means
 * something went wrong and the reader should not trust it.
 */
export default function CitationText({ text, refs, activeMarker, onCite }: Props) {
  const byMarker = new Map(refs.map((ref) => [ref.marker, ref]));
  const parts = text.split(/(\[\d+\])/g);

  return (
    <p className="whitespace-pre-wrap text-[15px] leading-7 text-slate-200">
      {parts.map((part, index) => {
        const match = /^\[(\d+)\]$/.exec(part);
        if (!match) return <span key={index}>{part}</span>;

        const marker = Number(match[1]);
        const ref = byMarker.get(marker);

        if (!ref) {
          return (
            <span
              key={index}
              title="This marker does not match any retrieved source"
              className="mx-0.5 rounded bg-rose-500/15 px-1 text-xs font-medium text-rose-300"
            >
              {part}
            </span>
          );
        }

        const active = activeMarker === marker;
        return (
          <button
            key={index}
            onClick={() => onCite(marker)}
            title={`${ref.source}: ${ref.title}`}
            className={`mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded px-1 align-baseline text-xs font-semibold transition ${
              active
                ? "bg-indigo-400 text-slate-950"
                : "bg-indigo-500/20 text-indigo-300 hover:bg-indigo-500/35"
            }`}
          >
            {marker}
          </button>
        );
      })}
    </p>
  );
}
