"""Title Case for headings and titles, the site's style (frontend/src/lib/titleCase.ts is the
same rule): every word capitalised except short articles, conjunctions and prepositions ("a",
"and", "of", "vs" ...) that aren't first or last, or first after a colon. A word that already
has a capital letter (API, NVIDIA, iPhone, SWOT) or looks like an address (nvidia.com) is
left as it is, so names and acronyms survive. Hyphenated words are capitalised in each part
("Fact-Check", "AI-Generated")."""

import re

MINOR = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "but",
        "or",
        "nor",
        "for",
        "so",
        "yet",
        "as",
        "at",
        "by",
        "in",
        "of",
        "on",
        "per",
        "to",
        "via",
        "vs",
        "vs.",
        "v.",
        "en",
    ]
)
_WORD = re.compile(r"\S+")
# What ends a clause: the next word starts a new one ("Key Findings: The Market").
BREAKS = (":", ".", "?", "!", "\u00b7", "\u2014", "\u2013")  # and a middle dot, em and en dash


def _cap(word: str) -> str:
    """Capitalises the first letter of a lower-case word; leaves anything else alone."""
    if any(c.isupper() for c in word) or re.search(r"\w[./@]\w", word):
        return word
    return re.sub(r"[^\W\d_]", lambda m: m.group(0).upper(), word, count=1)


def title_case(text: str) -> str:
    words = list(_WORD.finditer(text))
    out, last = [], 0
    after_break = True  # the first word, or the first after ":" / "." / "?" / "!"
    for n, m in enumerate(words):
        word = m.group(0)
        core = re.sub(r"^\W+|\W+$", "", word).lower()
        is_last = n == len(words) - 1
        if core in MINOR and not after_break and not is_last:
            new = word
        else:
            new = "-".join(
                _cap(part) if part.lower() not in MINOR or i == 0 else part for i, part in enumerate(word.split("-"))
            )
        out.append(text[last : m.start()] + new)
        last = m.end()
        after_break = word.endswith(BREAKS)
    out.append(text[last:])
    return "".join(out)
