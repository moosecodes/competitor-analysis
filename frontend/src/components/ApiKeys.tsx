import { useState } from "react";
import type { ApiKey, NewApiKey } from "../api/types";
import { formatAge } from "../lib/format";
import { Check, Copy, Trash } from "./icons";

/** A key that was just made: its secret, shown this once, with a copy button. */
export function NewSecret({ apiKey, onDone }: { apiKey: NewApiKey; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(apiKey.secret);
      setCopied(true);
    } catch {
      // clipboard blocked: the key is selectable on screen
    }
  }
  return (
    <div role="status" className="mt-5 rounded-2xl border border-accent/50 bg-accent-soft/40 p-5">
      <p className="font-semibold text-ink">Copy “{apiKey.name}” now</p>
      <p className="mt-1 text-sm text-ink-2">
        This is the only time it's shown. Only a fingerprint is stored, so a lost key can't be recovered: revoke it
        and make another.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <code className="min-w-0 flex-1 select-all break-all rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink">
          {apiKey.secret}
        </code>
        <button
          type="button"
          onClick={() => void copy()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-ink px-3 py-2 text-sm font-medium text-plane hover:opacity-90"
        >
          {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy key"}
        </button>
        <button type="button" onClick={onDone} className="rounded-lg px-3 py-2 text-sm text-ink-2 hover:text-ink">
          Done
        </button>
      </div>
    </div>
  );
}

/** Keys with when they were made and last used, how much, and a revoke button.
 * `owner` names each key's account (the admin's list shows everyone's). */
export function KeyTable({
  keys,
  now,
  onRevoke,
  owner,
}: {
  keys: ApiKey[];
  now: Date;
  onRevoke: (key: ApiKey) => void;
  owner?: (key: ApiKey) => string;
}) {
  const th = "px-4 py-2.5 font-medium";
  const td = "px-4 py-3";
  return (
    <div className="mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
      <table className="w-full min-w-[42rem] text-left text-sm">
        <thead className="border-b border-line text-xs text-ink-2">
          <tr>
            <th className={th}>Key</th>
            {owner && <th className={th}>Account</th>}
            <th className={th}>Created</th>
            <th className={th}>Last used</th>
            <th className={`${th} text-right`}>Requests</th>
            <th className={`${th} text-right`}>Reports started</th>
            <th className={th}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {keys.map((k) => (
            <tr key={k.id}>
              <td className={td}>
                <div className="font-medium text-ink">{k.name}</div>
                <code className="font-mono text-xs text-ink-3">{k.hint}</code>
              </td>
              {owner && (
                <td className={td}>
                  <div className="text-ink">{owner(k)}</div>
                  <div className="text-xs text-ink-3">{k.created_by === "admin" ? "Issued by admin" : "Self-serve"}</div>
                </td>
              )}
              <td className={`${td} whitespace-nowrap text-ink-2`}>{formatAge(k.created_at, now)}</td>
              <td className={`${td} whitespace-nowrap text-ink-2`}>
                {k.last_used_at ? formatAge(k.last_used_at, now) : "Never"}
                {k.last_ip && <div className="text-xs text-ink-3">{k.last_ip}</div>}
              </td>
              <td className={`${td} tabular text-right text-ink`}>{k.requests}</td>
              <td className={`${td} tabular text-right text-ink`}>{k.reports_started}</td>
              <td className={`${td} text-right`}>
                <button
                  type="button"
                  onClick={() => onRevoke(k)}
                  aria-label={`Revoke ${k.name}`}
                  className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs text-critical-ink hover:bg-surface-2"
                >
                  <Trash width={13} height={13} /> Revoke
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
