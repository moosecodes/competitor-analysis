/**
 * Title Case for headings and titles, the site's style (backend/app/titles.py is the same
 * rule): every word capitalised except short articles, conjunctions and prepositions ("a",
 * "and", "of", "vs" ...) that aren't first or last, or first after a colon. A word that
 * already has a capital letter (API, NVIDIA, iPhone, SWOT) or looks like an address
 * (nvidia.com) is left as it is. Hyphenated words are capitalised in each part.
 */
const MINOR = new Set("a an the and but or nor for so yet as at by in of on per to via vs vs. v. en".split(" "));
const BREAK = /[:.?!·—–]$/;

function cap(word: string): string {
  if (/\p{Lu}/u.test(word) || /\w[./@]\w/.test(word)) return word;
  return word.replace(/\p{L}/u, (c) => c.toUpperCase());
}

export function titleCase(text: string): string {
  const words = [...text.matchAll(/\S+/g)];
  let out = "";
  let last = 0;
  let afterBreak = true;
  words.forEach((m, n) => {
    const word = m[0];
    const core = word.replace(/^\W+|\W+$/g, "").toLowerCase();
    const isLast = n === words.length - 1;
    const next =
      MINOR.has(core) && !afterBreak && !isLast
        ? word
        : word
            .split("-")
            .map((part, i) => (i > 0 && MINOR.has(part.toLowerCase()) ? part : cap(part)))
            .join("-");
    out += text.slice(last, m.index) + next;
    last = (m.index ?? 0) + word.length;
    afterBreak = BREAK.test(word);
  });
  return out + text.slice(last);
}
