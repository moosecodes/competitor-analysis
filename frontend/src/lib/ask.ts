/** The context an Ask question resends: earlier turns, within what the API and proxy accept. */
/** Of each earlier answer, what's resent as context (backend/app/ask.py's HISTORY_ANSWER_CHARS). */
export const HISTORY_ANSWER_CHARS = 2000;
/** The request's budget in bytes: the proxy refuses any /api body over 16 KB (deploy/Caddyfile). */
export const ASK_BODY_BYTES = 14 * 1024;

const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length;

/** The last four turns as context, each answer cut to HISTORY_ANSWER_CHARS at a word, and the
 * oldest dropped until the whole request, as sent (UTF-8 JSON), fits the proxy's limit. */
export function historyFor(
  question: string,
  turns: { question: string; answer: string }[],
): { question: string; answer: string }[] {
  const cut = (text: string) => {
    if (text.length <= HISTORY_ANSWER_CHARS) return text;
    const head = text.slice(0, HISTORY_ANSWER_CHARS);
    return head.includes(" ") ? head.slice(0, head.lastIndexOf(" ")) : head;
  };
  let history = turns.slice(-4).map((t) => ({ question: t.question.slice(0, 500), answer: cut(t.answer) }));
  while (history.length && bytes({ question, history }) > ASK_BODY_BYTES) history = history.slice(1);
  return history;
}
