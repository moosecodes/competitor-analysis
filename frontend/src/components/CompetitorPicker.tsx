import { useId, useState, type KeyboardEvent } from "react";
import { Close } from "./icons";

/** The competitors a report compares against, chosen by name: type one and press Enter (or a
 * comma) to add it; remove one with its × or Backspace. At most `max`. */
export function CompetitorPicker({
  value,
  onChange,
  max,
  label = "Competitors",
}: {
  value: string[];
  onChange: (names: string[]) => void;
  max: number;
  label?: string;
}) {
  const id = useId();
  const [draft, setDraft] = useState("");
  const full = value.length >= max;

  function add(raw: string) {
    const name = raw.replace(/\s+/g, " ").trim().slice(0, 80);
    setDraft("");
    if (!name || full || value.some((v) => v.toLowerCase() === name.toLowerCase())) return;
    onChange([...value, name]);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault(); // Enter here adds a name; it doesn't submit the form
      add(draft);
    } else if (event.key === "Backspace" && !draft && value.length) {
      onChange(value.slice(0, -1));
    }
  }

  return (
    <div>
      <label htmlFor={id} className="text-sm font-medium text-ink">
        {label}
      </label>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 rounded-xl border border-line-strong/70 bg-surface p-1.5 focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15">
        <ul className="contents" aria-label="Chosen competitors">
          {value.map((name) => (
            <li key={name} className="inline-flex items-center gap-1 rounded-full bg-surface-2 py-1 pl-3 pr-1 text-sm text-ink">
              {name}
              <button
                type="button"
                onClick={() => onChange(value.filter((v) => v !== name))}
                aria-label={`Remove ${name}`}
                className="inline-flex size-5 items-center justify-center rounded-full text-ink-2 hover:bg-line hover:text-ink"
              >
                <Close width={12} height={12} />
              </button>
            </li>
          ))}
        </ul>
        <input
          id={id}
          value={draft}
          onChange={(e) => (e.target.value.endsWith(",") ? add(e.target.value.slice(0, -1)) : setDraft(e.target.value))}
          onKeyDown={onKeyDown}
          onBlur={() => draft.trim() && add(draft)}
          disabled={full}
          maxLength={80}
          placeholder={full ? `That's the most (${max})` : value.length ? "Add another" : "e.g. AMD or amd.com, then Enter"}
          aria-describedby={`${id}-help`}
          className="min-w-32 flex-1 bg-transparent px-1.5 py-1 text-sm text-ink outline-none placeholder:text-ink-3 disabled:cursor-not-allowed"
        />
      </div>
      <p id={`${id}-help`} className="mt-1.5 text-xs text-ink-3 text-pretty">
        Up to {max}, by name or website (a website settles which company you mean). The report compares against
        exactly these; leave it empty to let the AI choose.
      </p>
    </div>
  );
}
