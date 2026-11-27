import { createContext, useContext, type ReactNode } from "react";
import type { Source } from "../api/types";

const SourcesContext = createContext<Map<number, Source>>(new Map());

export function SourcesProvider({ sources, children }: { sources: Source[]; children: ReactNode }) {
  return <SourcesContext.Provider value={new Map(sources.map((s) => [s.id, s]))}>{children}</SourcesContext.Provider>;
}

/** Numbered citation chips that jump to the source list; unknown ids are dropped. */
export function Cite({ ids }: { ids: number[] }) {
  const sources = useContext(SourcesContext);
  const known = ids.filter((id) => sources.has(id));
  if (known.length === 0) return null;
  return (
    <span className="ml-1 inline-flex flex-wrap gap-0.5 align-[0.1em]">
      {known.map((id) => {
        const source = sources.get(id)!;
        return (
          <span key={id} className="group/cite relative inline-block">
            <a
              href={`#source-${id}`}
              className="tabular inline-flex h-[1.15rem] min-w-[1.15rem] items-center justify-center rounded-[0.3rem] bg-surface-2 px-1 text-[0.68rem] font-semibold leading-none text-ink-2 no-underline ring-1 ring-line transition hover:bg-accent-soft hover:text-accent-ink hover:ring-accent/40"
              aria-label={`Source ${id}: ${source.title} (${source.domain})`}
            >
              {id}
            </a>
            <span
              role="tooltip"
              className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1.5 hidden w-64 -translate-x-1/2 rounded-lg border border-line bg-surface p-2.5 text-left text-xs leading-snug text-ink shadow-lg group-focus-within/cite:block group-hover/cite:block"
            >
              <span className="line-clamp-2 font-medium">{source.title}</span>
              <span className="mt-0.5 block text-ink-2">{source.domain}</span>
            </span>
          </span>
        );
      })}
    </span>
  );
}

export function CitedText({ text, ids }: { text: ReactNode; ids: number[] }) {
  return (
    <>
      {text}
      <Cite ids={ids} />
    </>
  );
}
