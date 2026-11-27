import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Meta } from "../api/types";
import { parseVersion } from "../lib/format";

/** Release and model, from the API. Renders nothing until (or unless) /api/meta answers. */
export function VersionChip() {
  const [meta, setMeta] = useState<Meta | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.getMeta().then(
      (m) => !cancelled && setMeta(m),
      () => {}, // the chip is informational; hide it if the API is unavailable
    );
    return () => {
      cancelled = true;
    };
  }, []);

  if (!meta) return null;
  const { short, commit } = parseVersion(meta.version);

  return (
    <span
      className="inline-flex items-center overflow-hidden rounded-full border border-line bg-surface text-[0.7rem] font-medium leading-none text-ink-2"
      title={`Release ${meta.version} · reports written by ${meta.model}`}
      aria-label={`Release ${short}${commit ? `, commit ${commit}` : ""}. Reports written by ${meta.model}`}
    >
      <span className="tabular px-2 py-1">{short}</span>
      <span aria-hidden className="h-3 w-px bg-line" />
      <span className="inline-flex items-center gap-1.5 px-2 py-1">
        <span aria-hidden className="size-1.5 rounded-full bg-accent" />
        {meta.model}
      </span>
    </span>
  );
}
