import { useState, type FormEvent } from "react";
import { api } from "../../api/client";
import type { Terms } from "../../api/types";

const field =
  "w-24 rounded-lg border border-line-strong/70 bg-surface px-2 py-1 text-sm text-ink outline-none focus:border-accent";

/** Text in a box -> a number, "unlimited" (credits only), or null (the plan's own limit). */
function parse(
  value: string,
  allowUnlimited = false,
): number | "unlimited" | null {
  const text = value.trim().toLowerCase();
  if (!text) return null;
  if (allowUnlimited && (text === "unlimited" || text === "∞"))
    return "unlimited";
  const n = Number(text);
  return Number.isInteger(n) && n >= 0 ? n : Number.NaN;
}

/**
 * An account's custom terms (backend/app/billing.py): its own limits on top of its plan, for an
 * Enterprise agreement or a special deal. A team's owner's terms apply to the whole team.
 * Empty boxes keep the plan's limits.
 */
export function TermsEditor({
  account,
  email,
}: {
  account: string;
  email: string;
}) {
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState({
    credits: "",
    seats: "",
    watches: "",
    rivals: "",
  });
  const [status, setStatus] = useState<string | null>(null);

  async function show() {
    setOpen(true);
    setStatus(null);
    try {
      const t = await api.getTerms(account);
      const text = (v: number | string | null) => (v === null ? "" : String(v));
      setValues({
        credits: text(t.credits),
        seats: text(t.seats),
        watches: text(t.watches),
        rivals: text(t.rivals),
      });
    } catch (err) {
      setStatus(
        err instanceof Error ? err.message : "Couldn't load the terms.",
      );
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    const terms: Terms = {
      credits: parse(values.credits, true),
      seats: parse(values.seats) as number | null,
      watches: parse(values.watches) as number | null,
      rivals: parse(values.rivals) as number | null,
    };
    if (
      Object.values(terms).some((v) => typeof v === "number" && Number.isNaN(v))
    ) {
      setStatus(
        "Use whole numbers (or “unlimited” for credits), or leave a box empty for the plan's limit.",
      );
      return;
    }
    try {
      await api.setTerms(account, terms);
      setStatus("Saved.");
    } catch (err) {
      setStatus(
        err instanceof Error ? err.message : "Couldn't save the terms.",
      );
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => void show()}
        className="mt-1 block text-xs text-accent-ink hover:underline"
      >
        Custom terms
      </button>
    );
  }
  const box = (
    key: keyof typeof values,
    label: string,
    placeholder: string,
  ) => (
    <label className="flex items-center justify-between gap-2 text-xs text-ink-2">
      {label}
      <input
        value={values[key]}
        onChange={(e) => setValues({ ...values, [key]: e.target.value })}
        placeholder={placeholder}
        aria-label={`${label} for ${email}`}
        className={field}
      />
    </label>
  );
  return (
    <form
      onSubmit={(e) => void save(e)}
      className="mt-2 w-56 space-y-1.5 rounded-lg border border-line bg-surface-2/50 p-2.5"
    >
      {box("credits", "Credits a month", "plan's")}
      {box("seats", "People", "plan's")}
      {box("watches", "Watches", "plan's")}
      {box("rivals", "Rivals per report", "plan's")}
      <p className="text-[0.7rem] text-ink-3">
        Empty: the plan's limit. Credits (a report is 100) can be “unlimited”. Rivals: 1–8.
      </p>
      <div className="flex items-center gap-2 pt-1">
        <button
          type="submit"
          className="rounded-full bg-ink px-3 py-1 text-xs font-medium text-plane hover:opacity-90"
        >
          Save terms
        </button>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="text-xs text-ink-2 hover:text-ink"
        >
          Close
        </button>
      </div>
      {status && (
        <p role="status" className="text-xs text-ink-2">
          {status}
        </p>
      )}
    </form>
  );
}
