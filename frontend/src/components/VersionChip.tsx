import { useMeta } from "../hooks/useMeta";
import { parseVersion } from "../lib/format";

/** Release and model, from the API. Renders nothing until (or unless) /api/meta answers. */
export function VersionChip() {
  const meta = useMeta();

  if (!meta) return null;
  const { short, commit } = parseVersion(meta.version);

  return (
    <span
      className="inline-flex shrink-0 items-center overflow-hidden whitespace-nowrap rounded-full border border-line bg-surface text-[0.7rem] font-medium leading-none text-ink-2"
      title={`Release ${meta.version} · reports written by ${meta.model}`}
      aria-label={`Release ${short}${commit ? `, commit ${commit}` : ""}. Reports written by ${meta.model}`}
    >
      <span className="tabular px-2 py-1">{short}</span>
      <span aria-hidden className="hidden h-3 w-px bg-line sm:block" />
      <span className="hidden items-center gap-1.5 px-2 py-1 sm:inline-flex">
        <span aria-hidden className="size-1.5 rounded-full bg-accent" />
        {meta.model}
      </span>
    </span>
  );
}
