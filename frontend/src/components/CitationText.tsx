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
    <p className="whitespace-pre-wrap text-[14.5px] leading-[1.8] text-neutral-300">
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
              className="mx-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-[5px] border border-rose-500/30 bg-rose-500/10 px-1 align-baseline font-mono text-[10px] font-medium text-rose-300"
            >
              {marker}
            </span>
          );
        }

        const active = activeMarker === marker;
        return (
          <button
            key={index}
            onClick={() => onCite(marker)}
            title={`${ref.source}: ${ref.title}`}
            className={`mx-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-[5px] border px-1 align-baseline font-mono text-[10px] font-medium transition ${
              active
                ? "border-white bg-white text-black"
                : "border-line bg-white/[0.04] text-neutral-400 hover:border-neutral-600 hover:bg-white/[0.08] hover:text-white"
            }`}
          >
            {marker}
          </button>
        );
      })}
    </p>
  );
}
