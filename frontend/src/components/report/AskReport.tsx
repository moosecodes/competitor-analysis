import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../../api/client";
import type { AskAnswer, Report } from "../../api/types";
import { useAccess } from "../../hooks/useAccess";
import { Cite } from "../Citations";
import { Chat, Close } from "../icons";
import { historyFor } from "../../lib/ask";

interface Turn {
  question: string;
  answer: AskAnswer | null; // null while it's being answered
  error?: string;
}

/** Questions a reader might start with, from the report itself. */
function suggestions(report: Report): string[] {
  const rivals = report.companies
    .filter((c) => !c.is_target)
    .map((c) => c.name);
  const out = [
    `What gives ${report.company} its lead, according to the sources?`,
  ];
  if (rivals[0])
    out.push(
      `How does ${report.company} compare with ${rivals[0]} on pricing?`,
    );
  if (rivals[1])
    out.push(
      `Which rival is gaining ground fastest, ${rivals[0]} or ${rivals[1]}?`,
    );
  out.push(`What could go wrong for ${report.company}?`);
  return out.slice(0, 3);
}

/**
 * Ask the report (backend/app/ask.py): questions answered only from the passages the report
 * was written from, each sentence citing them and fact-checked. A button that opens a panel at
 * the side; answers cite the report's own numbered sources.
 */
export function AskReport({
  report,
  className,
  open,
  setOpen,
}: {
  report: Report;
  className: string;
  /** Held by the report page, so its other Ask button (in the sidebar) opens this same panel. */
  open: boolean;
  setOpen: (open: boolean) => void;
}) {
  const { preview } = useAccess();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [remaining, setRemaining] = useState<number | null>(null);
  const busy = turns.some((t) => t.answer === null && !t.error);
  const end = useRef<HTMLDivElement>(null);

  // Braces: an effect may only return a cleanup function, and newer browsers return a Promise
  // from scrollIntoView, which React would then call as one ("l is not a function").
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [turns]);
  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open, setOpen]);

  async function ask(text: string) {
    const q = text.trim();
    if (!q || busy) return;
    setQuestion("");
    const history = historyFor(
      q,
      turns
        .filter((t) => t.answer && !t.error)
        .map((t) => ({ question: t.question, answer: t.answer!.sentences.map((s) => s.text).join(" ") })),
    );
    setTurns((all) => [...all, { question: q, answer: null }]);
    try {
      const answer = await api.askReport(report.slug, q, history);
      setTurns((all) =>
        all.map((t, i) => (i === all.length - 1 ? { ...t, answer } : t)),
      );
      setRemaining(answer.remaining);
    } catch (err) {
      const message =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Couldn't answer. Try again.";
      setTurns((all) =>
        all.map((t, i) =>
          i === all.length - 1 ? { ...t, error: message } : t,
        ),
      );
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void ask(question);
  }

  return (
    <>
      <button
        type="button"
        className={className}
        onClick={() => setOpen(true)}
        aria-expanded={open}
      >
        <Chat /> Ask about this report
      </button>
      {open && (
        <aside
          role="dialog"
          aria-label="Ask about this report"
          className="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-line bg-plane shadow-2xl"
        >
          <header className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
            <div>
              <h2 className="font-semibold text-ink">
                Ask About {report.company}
              </h2>
              <p className="mt-0.5 text-xs text-ink-2 text-pretty">
                Answers draw on the sources cited in this report.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close"
              className="rounded-full p-1.5 text-ink-2 hover:bg-surface-2 hover:text-ink"
            >
              <Close />
            </button>
          </header>

          <div
            className="flex-1 space-y-5 overflow-y-auto px-5 py-4"
            aria-live="polite"
          >
            {preview ? (
              <p className="text-sm text-ink-2">
                <Link
                  to="/signup"
                  className="font-medium text-accent-ink hover:underline"
                >
                  Make a free account
                </Link>{" "}
                to ask questions about this report.
              </p>
            ) : turns.length === 0 ? (
              <div>
                <p className="text-xs font-medium uppercase tracking-wider text-ink-3">
                  Try asking
                </p>
                <ul className="mt-2 space-y-2">
                  {suggestions(report).map((s) => (
                    <li key={s}>
                      <button
                        type="button"
                        onClick={() => void ask(s)}
                        className="w-full rounded-xl border border-line bg-surface px-3 py-2 text-left text-sm text-ink hover:border-line-strong"
                      >
                        {s}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              turns.map((t, i) => (
                <div key={i}>
                  <p className="ml-auto w-fit max-w-[85%] rounded-2xl bg-surface-2 px-3.5 py-2 text-sm text-ink">
                    {t.question}
                  </p>
                  <div className="mt-2 text-sm leading-relaxed text-ink">
                    {t.error ? (
                      <p role="alert" className="text-critical-ink">
                        {t.error}
                      </p>
                    ) : t.answer === null ? (
                      <p className="animate-pulse text-ink-2">
                        Reading the sources…
                      </p>
                    ) : (
                      <>
                        <p
                          className={t.answer.unanswerable ? "text-ink-2" : ""}
                        >
                          {t.answer.sentences.map((s, j) => (
                            <span key={j}>
                              {s.text}
                              <Cite ids={s.source_ids} />{" "}
                            </span>
                          ))}
                          {t.answer.sentences.length === 0 &&
                            "I couldn't verify an answer from these sources."}
                        </p>
                        {!t.answer.unanswerable && t.answer.sentences.length > 0 && (
                          <p className="text-xs text-ink-2">
                            {t.answer.verified ? "Fact-checked against the cited sources." : "This answer has not been fact-checked."}
                          </p>
                        )}
                        {t.answer.removed > 0 && (
                          <p className="mt-1 text-xs text-ink-3">
                            {t.answer.removed === 1
                              ? "1 sentence was left out because it could not be verified."
                              : `${t.answer.removed} sentences were left out because they could not be verified.`}
                          </p>
                        )}
                      </>
                    )}
                  </div>
                </div>
              ))
            )}
            <div ref={end} />
          </div>

          {!preview && (
            <form onSubmit={submit} className="border-t border-line px-5 py-4">
              <div className="flex gap-2">
                <label htmlFor="ask-question" className="sr-only">
                  Your question
                </label>
                <input
                  id="ask-question"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  maxLength={500}
                  placeholder="Ask a question about this report"
                  className="min-w-0 flex-1 rounded-xl border border-line-strong/70 bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-accent"
                  autoFocus
                />
                <button
                  type="submit"
                  disabled={!question.trim() || busy}
                  className="rounded-xl bg-ink px-4 py-2 text-sm font-medium text-plane hover:opacity-90 disabled:opacity-40"
                >
                  Ask
                </button>
              </div>
              {remaining !== null && (
                <p className="mt-2 text-xs text-ink-3">
                  {remaining} question{remaining === 1 ? "" : "s"} left this
                  month.
                </p>
              )}
            </form>
          )}
        </aside>
      )}
    </>
  );
}

