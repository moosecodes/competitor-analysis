"""Structured sources a researcher can look up besides the web (pipeline v2, app/pipeline/agents.py).

Each one turns a free public API into results shaped like a web search's (title, URL, text),
so they join the report's numbered sources and the fact-check like any page:

  filings   SEC EDGAR: annual and latest-quarter figures from a US-listed company's 10-K and
            10-Q (XBRL company facts), and its latest filings (8-K items named)
  pricing   The Internet Archive: a pricing page as it was over the last few years, its price
            mentions per snapshot
  jobs      Public job boards (Greenhouse, Lever, Ashby): open roles by team and location
  news      Tavily's news search: dated articles from the last three months (headline, outlet,
            summary), one source each
  apps      Apple's App Store: rating, number of ratings and the most recent reviews
  research  OpenAlex: papers a company has published, per year, and the latest titles
  github    GitHub: an organisation's top repositories, stars and recent activity

Safety: each source calls only its own API's fixed host. What the model passes in is checked
before it's used (a board or organisation name must look like one), and a page address only
ever goes to the Internet Archive as a parameter, so a page the model read can't point the
server at anything else. Responses are capped in size.

Every source but news is free and needs no key; news uses the Tavily key the web search uses
(about one credit a lookup). SEC asks automated clients for a descriptive User-Agent
(SEC_USER_AGENT); GitHub allows 60 requests an hour without a token (GITHUB_TOKEN raises it).
GDELT was the news source until it refused the server's requests outright (a 429 on every one).
"""

import html
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.config import Settings
from app.pipeline.services import SearchHit

log = logging.getLogger(__name__)

ALL = ("filings", "profile", "pricing", "jobs", "news", "apps", "research", "github")
WIKIDATA = "https://www.wikidata.org/w/api.php"
# Wikidata asks for a User-Agent naming the client: the site's, never SEC_USER_AGENT's contact
WIKIDATA_HEADERS = {"User-Agent": "Compete/1.0 (+https://compete.moosecodes.net)"}
TAVILY_URL = "https://api.tavily.com/search"
MAX_BYTES = 20_000_000  # per response (a big company's job board, with descriptions, is ~15 MB)
TEXT_CHARS = 2_500  # of one result's text
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
NEWS_PROVIDER = "News"  # data.provider of a news article (the report shows them in "In the News")
NEWS_ARTICLES = 5  # per lookup

# Words that don't tell companies apart ("NVIDIA Corporation" is "NVIDIA CORP" at the SEC).
_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp",
    "holdings", "holding", "group", "the", "sa", "ag", "nv", "se", "spa", "ab", "asa", "oyj", "kk", "pbc",
}  # fmt: skip
_TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")  # a job board's name
_GITHUB_ORG = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_MONEY = re.compile(r"(?:[$€£¥]\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP))", re.I)


class SourceUnavailable(Exception):
    """A source couldn't answer (down, rate-limited, or nothing to look up). `passing`: an outage
    or rate limit that may be gone next time, not an answer (the evals don't save those)."""

    def __init__(self, message: str, *, passing: bool = False) -> None:
        super().__init__(message)
        self.passing = passing


def normalize_name(name: str) -> str:
    """'NVIDIA Corporation' and 'NVIDIA CORP' -> 'nvidia'; 'Alphabet Inc. Class A' keeps its words."""
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("&", " and ")).split()
    kept = [w for w in words if w not in _SUFFIXES]
    return " ".join(kept or words)


def page_text(raw: str) -> str:
    """Readable text from HTML: scripts, styles and tags out, entities decoded, spaces collapsed."""
    text = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")  # not the point in "$9.50"
PRICE_BEFORE = 160  # characters a price's phrase may reach back for the start of its sentence
PRICE_AFTER = 120  # and forward for its end
# A pricing page's passages (what the writer, the fact-check and questions read) hold its price
# phrases, as many as fit in this many characters each: every price kept, and no passage longer
# than a question reads (app/ask.py PASSAGE_CHARS).
PRICE_PASSAGE_CHARS = 1_400


def pack(phrases: list[str], limit: int = PRICE_PASSAGE_CHARS) -> list[list[str]]:
    """The phrases in order, in as few groups as fit `limit` characters joined by " | " each."""
    groups: list[list[str]] = []
    for phrase in phrases:
        if groups and len(" | ".join([*groups[-1], phrase])) <= limit:
            groups[-1].append(phrase)
        else:
            groups.append([phrase])
    return groups


def price_mentions(text: str, limit: int = 12) -> list[str]:
    """The sentence around each price on a page, once each: what a pricing page charges.

    Each phrase runs from the start of the price's sentence to its end. Where the page has no
    sentence there (a table, a list of plans), it stops at a word within PRICE_BEFORE characters
    before and PRICE_AFTER after, and "…" marks the cut, so a fragment never reads as whole."""
    found: list[str] = []
    for m in _MONEY.finditer(text):
        floor = max(0, m.start() - PRICE_BEFORE)
        ends = [e.end() for e in _SENTENCE_END.finditer(text, floor, m.start())]
        if ends:
            start, cut_start = ends[-1], False
        elif floor == 0:
            start, cut_start = 0, False
        else:  # whole words: from the first space
            start, cut_start = (text.find(" ", floor, m.start()) + 1 or floor), True
        ceiling = m.end() + PRICE_AFTER
        stop = _SENTENCE_END.search(text, m.end(), min(len(text), ceiling))
        if stop:
            end, cut_end = stop.end(), False
        elif ceiling >= len(text):
            end, cut_end = len(text), False
        else:  # whole words: to the last space
            space = text.rfind(" ", m.end(), ceiling)
            end, cut_end = (space if space > 0 else ceiling), True
        phrase = ("…" if cut_start else "") + text[start:end].strip() + ("…" if cut_end else "")
        if not any(m.group(0) in f for f in found[-2:]):  # neighbours repeat the same price
            found.append(phrase)
        if len(found) >= limit:
            break
    return found


def _money(value: float) -> str:
    sign = "-" if value < 0 else ""
    value = abs(value)
    for size, unit in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if value >= size:
            return f"{sign}${value / size:,.2f} {unit}"
    return f"{sign}${value:,.0f}"


def _short_money(value: float) -> str:
    """$60.92B, $1.20T, $350.4M: for the report's tables."""
    sign = "-" if value < 0 else ""
    value = abs(value)
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if value >= size:
            return f"{sign}${value / size:,.2f}{unit}"
    return f"{sign}${value:,.0f}"


def _days(start: str, end: str) -> int:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days


# 8-K items worth naming (the rest are listed by number).
EIGHT_K_ITEMS = {
    "1.01": "a material agreement",
    "1.02": "an agreement ended",
    "2.01": "an acquisition or disposal completed",
    "2.02": "results of operations",
    "2.05": "restructuring costs",
    "2.06": "an impairment",
    "5.02": "directors or officers changed",
    "5.07": "a shareholder vote",
    "7.01": "Regulation FD disclosure",
    "8.01": "other events",
}

FINANCIALS = (
    ("Revenue", ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet")),
    ("Gross profit", ("GrossProfit",)),
    ("Operating income", ("OperatingIncomeLoss",)),
    ("Net income", ("NetIncomeLoss",)),
    ("R&D expense", ("ResearchAndDevelopmentExpense",)),
)


class DataSources:
    """The structured sources, each callable by a researcher. Tests pass an httpx client with
    a mock transport; production makes its own."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        wanted = {s.strip() for s in settings.data_sources.split(",") if s.strip()}
        self.enabled = [s for s in ALL if s in wanted]
        self._settings = settings
        self._client = client
        self._agent = settings.sec_user_agent or "Compete/1.0 (+https://compete.moosecodes.net)"
        self._sec_tickers: tuple[float, list[dict[str, Any]]] | None = None
        self._tavily_key = settings.tavily_api_key.get_secret_value()

    # ------------------------------------------------------------------ HTTP
    async def _get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout = TIMEOUT,
    ) -> httpx.Response:
        """GET, following redirects only within the same host (the Internet Archive redirects to
        the nearest snapshot; nothing may send us elsewhere)."""
        merged = {"User-Agent": self._agent, "Accept-Encoding": "gzip, deflate", **(headers or {})}
        host = urlsplit(url).hostname
        try:
            if self._client is not None:
                response = await self._follow(self._client, url, params, merged, host, timeout)
            else:
                async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                    response = await self._follow(client, url, params, merged, host, timeout)
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"{host} didn't answer ({type(exc).__name__})", passing=True) from exc
        if len(response.content) > MAX_BYTES:
            raise SourceUnavailable(f"{host} answered with too much data")
        return response

    @staticmethod
    async def _follow(
        client: httpx.AsyncClient,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        host: str | None,
        timeout: httpx.Timeout,
    ) -> httpx.Response:
        response = await client.get(url, params=params, headers=headers, timeout=timeout)
        for _ in range(3):
            if not response.is_redirect:
                break
            target = response.next_request.url if response.next_request else None
            if target is None or target.host != host or target.scheme != "https":
                raise httpx.HTTPError("a redirect away from the source's own host")
            response = await client.get(target, headers=headers, timeout=timeout)
        return response

    async def _json(self, url: str, **kw: Any) -> Any:
        response = await self._get(url, **kw)
        if response.status_code == 404:
            return None
        if response.status_code == 429:
            raise SourceUnavailable(f"{urlsplit(url).netloc} is rate-limiting requests right now", passing=True)
        if response.status_code >= 400:
            raise SourceUnavailable(
                f"{urlsplit(url).netloc} answered {response.status_code}", passing=response.status_code >= 500
            )
        try:
            return response.json()
        except ValueError as exc:
            raise SourceUnavailable(f"{urlsplit(url).netloc} didn't answer with JSON", passing=True) from exc

    # ------------------------------------------------------------------ SEC EDGAR
    async def _sec_companies(self) -> list[dict[str, Any]]:
        if self._sec_tickers and time.monotonic() - self._sec_tickers[0] < 86_400:
            return self._sec_tickers[1]
        data = await self._json("https://www.sec.gov/files/company_tickers.json") or {}
        rows = list(data.values()) if isinstance(data, dict) else []
        self._sec_tickers = (time.monotonic(), rows)
        return rows

    async def sec_company(self, company: str) -> dict[str, Any] | None:
        """The SEC filer for a name or ticker ('NVIDIA', 'NVDA'), or None."""
        rows = await self._sec_companies()
        ticker = company.strip().upper()
        for row in rows:
            if row.get("ticker", "").upper() == ticker:
                return row
        wanted = normalize_name(company)
        for row in rows:
            if normalize_name(str(row.get("title", ""))) == wanted:
                return row
        return None

    async def filings(self, company: str) -> list[SearchHit]:
        filer = await self.sec_company(company)
        if filer is None:
            raise SourceUnavailable(
                f"No SEC filer called {company!r}. Only companies listed in the US file with the SEC; "
                "try its ticker, or WebSearch for its annual report."
            )
        cik = f"{int(filer['cik_str']):010d}"
        name = str(filer.get("title") or company)
        submissions = await self._json(f"https://data.sec.gov/submissions/CIK{cik}.json") or {}
        facts = await self._json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json") or {}
        hits = []
        recent = (submissions.get("filings") or {}).get("recent") or {}
        documents = self._filing_documents(recent, int(cik))
        annual = next((d for d in documents if d["form"] in ("10-K", "20-F", "40-F")), None)
        summary, figures = self._financials(name, facts)
        if summary:
            url = annual["url"] if annual else f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"
            hits.append(
                SearchHit(
                    title=f"{name}: financials from SEC filings",
                    url=url,
                    content=summary,
                    provider="SEC EDGAR",
                    rows=tuple(figures),
                )
            )
        if documents:
            lines = [f"{name}'s most recent SEC filings (EDGAR, CIK {int(cik)}):"]
            for d in documents[:10]:
                lines.append(f"- {d['date']}: {d['form']}{d['what']}")
            hits.append(
                SearchHit(
                    title=f"{name}: recent SEC filings",
                    url=f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=&dateb=&owner=include&count=40",
                    content="\n".join(lines),
                    provider="SEC EDGAR",
                    rows=tuple((f"Filed {d['date']}", f"{d['form']}{d['what']}") for d in documents[:5]),
                )
            )
        if not hits:
            raise SourceUnavailable(f"The SEC has no financial filings for {name}.")
        return hits

    @staticmethod
    def _filing_documents(recent: dict[str, list[Any]], cik: int) -> list[dict[str, str]]:
        wanted = {"10-K", "10-Q", "8-K", "20-F", "40-F", "6-K", "S-1", "DEF 14A"}
        out = []
        for i, form in enumerate(recent.get("form") or []):
            if form not in wanted:
                continue
            accession = str(recent["accessionNumber"][i]).replace("-", "")
            document = str((recent.get("primaryDocument") or [""] * (i + 1))[i])
            items = str((recent.get("items") or [""] * (i + 1))[i] or "")
            what = ""
            if form == "8-K" and items:
                named = [EIGHT_K_ITEMS.get(x.strip(), f"item {x.strip()}") for x in items.split(",") if x.strip()]
                named = [n for n in named if n != "item 9.01"]  # exhibits: every 8-K has them
                what = f" ({'; '.join(named)})" if named else ""
            elif form in ("10-K", "20-F", "40-F"):
                what = " (annual report)"
            elif form == "10-Q":
                what = " (quarterly report)"
            out.append(
                {
                    "form": form,
                    "date": str(recent["filingDate"][i]),
                    "what": what,
                    "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}",
                }
            )
        return out

    @staticmethod
    def _financials(name: str, facts: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
        """The text for the researcher, and the same figures as rows for the report."""
        gaap = (facts.get("facts") or {}).get("us-gaap") or {}
        lines = []
        rows: list[tuple[str, str]] = []
        for label, concepts in FINANCIALS:
            entries: list[dict[str, Any]] = []
            for concept in concepts:  # a company may switch concepts over the years: the latest wins per period
                entries += ((gaap.get(concept) or {}).get("units") or {}).get("USD") or []
            yearly: dict[str, dict[str, Any]] = {}
            quarterly: dict[str, dict[str, Any]] = {}
            for e in entries:
                if not e.get("start") or not e.get("end"):
                    continue
                days = _days(e["start"], e["end"])
                bucket = yearly if 350 <= days <= 380 and e.get("form") in ("10-K", "20-F", "40-F") else None
                bucket = quarterly if bucket is None and 80 <= days <= 100 and e.get("form") == "10-Q" else bucket
                if bucket is None:
                    continue
                kept = bucket.get(e["end"])
                if kept is None or str(e.get("filed", "")) > str(kept.get("filed", "")):
                    bucket[e["end"]] = e
            years = [yearly[k] for k in sorted(yearly)[-3:]]
            if not years:
                continue
            parts = [f"fiscal year ended {y['end']}: {_money(float(y['val']))}" for y in years]
            line = f"- {label}: " + "; ".join(parts)
            value = " · ".join(f"FY{str(y['end'])[:4]} {_short_money(float(y['val']))}" for y in years)
            if quarterly:
                q = quarterly[max(quarterly)]
                if q["end"] > years[-1]["end"]:
                    line += f"; latest quarter (ended {q['end']}): {_money(float(q['val']))}"
                    value += f" · quarter to {q['end']} {_short_money(float(q['val']))}"
            lines.append(line)
            rows.append((label, value))
        if not lines:
            return "", []
        return (
            f"{name}, from its annual (10-K) and quarterly (10-Q) reports to the SEC (XBRL financial data):\n"
            + "\n".join(lines)
        ), rows

    # ------------------------------------------------------------------ Internet Archive
    async def pricing_history(self, url: str) -> list[SearchHit]:
        address = url.strip()
        if not re.match(r"^https?://", address, re.I):
            address = "https://" + address
        parts = urlsplit(address)
        if not parts.hostname or "." not in parts.hostname or parts.username or parts.password:
            raise SourceUnavailable("That isn't a web address. Give a page, e.g. notion.so/pricing.")
        target = f"{parts.hostname}{parts.path or '/'}"
        since = (datetime.now(UTC) - timedelta(days=3 * 365)).strftime("%Y%m%d")
        rows = await self._json(
            "https://web.archive.org/cdx/search/cdx",
            params={
                "url": target,
                "output": "json",
                "fl": "timestamp,original",
                "filter": "statuscode:200",
                "collapse": "timestamp:6",  # one a month
                "from": since,
            },
        )
        snapshots = [(r[0], r[1]) for r in (rows or [])[1:] if len(r) >= 2]
        if not snapshots:
            raise SourceUnavailable(f"The Internet Archive has no snapshots of {target} from the last 3 years.")
        chosen = self._spread(snapshots)
        hits = []
        for stamp, original in chosen:
            response = await self._get(f"https://web.archive.org/web/{stamp}id_/{original}")
            if response.status_code >= 400 or urlsplit(str(response.url)).hostname != "web.archive.org":
                continue
            text = page_text(response.text)
            when = datetime.strptime(stamp[:8], "%Y%m%d").date().isoformat()
            prices = price_mentions(text)
            bodies = (
                ["Prices on the page: " + " | ".join(group) for group in pack(prices)]
                if prices
                else ["No prices in the page's text (they may be loaded by script). The page began: " + text[:600]]
            )
            # One passage per group of prices, all one source (the same address); the first
            # carries the table's row.
            for i, body in enumerate(bodies):
                hits.append(
                    SearchHit(
                        title=f"{target} on {when} (Internet Archive)",
                        url=f"https://web.archive.org/web/{stamp}/{original}",
                        content=f"{target} as archived on {when}. {body}"[:TEXT_CHARS],
                        provider="Internet Archive",
                        rows=((f"Pricing page, {when}", " | ".join(prices[:4])),) if prices and i == 0 else (),
                    )
                )
        if not hits:
            raise SourceUnavailable(f"The Internet Archive's snapshots of {target} couldn't be read.")
        return hits

    @staticmethod
    def _spread(
        snapshots: list[tuple[str, str]], ages_days: tuple[int, ...] = (0, 180, 365, 730)
    ) -> list[tuple[str, str]]:
        """The snapshots nearest to now, 6 months, a year and two years ago, oldest first, once each."""
        now = datetime.now(UTC)

        def age(s: tuple[str, str]) -> int:
            return (now - datetime.strptime(s[0][:8], "%Y%m%d").replace(tzinfo=UTC)).days

        picked: list[tuple[str, str]] = []
        for target in ages_days:
            best = min(snapshots, key=lambda s: abs(age(s) - target))
            if best not in picked and abs(age(best) - target) <= max(60, target // 3):
                picked.append(best)
        return sorted(picked)

    # ------------------------------------------------------------------ job boards
    @staticmethod
    def board_names(company: str, website: str | None) -> list[str]:
        names = []
        if website:
            host = urlsplit(website if "://" in website else f"https://{website}").hostname or ""
            labels = host.removeprefix("www.").split(".")
            if labels and labels[0]:
                names.append(labels[0])
        words = normalize_name(company).split()
        if words:
            names += [words[0], "".join(words), "-".join(words)]
        return [n for n in dict.fromkeys(names) if _TOKEN.match(n)][:3]

    async def jobs(self, company: str, website: str | None = None) -> list[SearchHit]:
        for name in self.board_names(company, website):
            for board in (self._greenhouse, self._lever, self._ashby):
                found = await board(name)
                if found is not None:
                    roles, page, host = found
                    if roles:
                        return [self._jobs_hit(company, roles, page, host)]
        raise SourceUnavailable(
            f"No public job board (Greenhouse, Lever or Ashby) found for {company}. "
            "WebSearch for its careers page instead."
        )

    async def _greenhouse(self, name: str) -> tuple[list[tuple[str, str, str]], str, str] | None:
        data = await self._json(f"https://boards-api.greenhouse.io/v1/boards/{name}/departments")
        if not data or "departments" not in data:
            return None
        roles = [
            (str(j.get("title", "")), str(d.get("name") or "Other"), str((j.get("location") or {}).get("name") or ""))
            for d in data["departments"]
            for j in d.get("jobs") or []
        ]
        return roles, f"https://boards.greenhouse.io/{name}", "Greenhouse"

    async def _lever(self, name: str) -> tuple[list[tuple[str, str, str]], str, str] | None:
        data = await self._json(f"https://api.lever.co/v0/postings/{name}", params={"mode": "json", "limit": 1000})
        if not isinstance(data, list):
            return None
        roles = [
            (str(p.get("text", "")), str((p.get("categories") or {}).get("team") or "Other"),
             str((p.get("categories") or {}).get("location") or ""))
            for p in data
        ]  # fmt: skip
        return roles, f"https://jobs.lever.co/{name}", "Lever"

    async def _ashby(self, name: str) -> tuple[list[tuple[str, str, str]], str, str] | None:
        data = await self._json(f"https://api.ashbyhq.com/posting-api/job-board/{name}")
        if not data or "jobs" not in data:
            return None
        roles = [
            (
                str(j.get("title", "")),
                str(j.get("department") or j.get("team") or "Other"),
                str(j.get("location") or ""),
            )
            for j in data["jobs"]
            if j.get("isListed", True)
        ]
        return roles, f"https://jobs.ashbyhq.com/{name}", "Ashby"

    @staticmethod
    def _jobs_hit(company: str, roles: list[tuple[str, str, str]], page: str, host: str) -> SearchHit:
        teams = Counter(team for _, team, _ in roles).most_common(10)
        places = Counter(place for _, _, place in roles if place).most_common(6)
        today = datetime.now(UTC).date().isoformat()
        lines = [
            f"{company}'s public job board ({host}) listed {len(roles)} open roles on {today}.",
            "By team: " + "; ".join(f"{team} {n}" for team, n in teams) + ".",
        ]
        if places:
            lines.append("Main locations: " + "; ".join(f"{p} {n}" for p, n in places) + ".")
        lines.append("Examples: " + "; ".join(dict.fromkeys(t for t, _, _ in roles if t))[:900] + ".")
        return SearchHit(
            title=f"{company}: open roles ({host})",
            url=page,
            content="\n".join(lines)[:TEXT_CHARS],
            provider=f"Job board ({host})",
            rows=((f"Open roles ({today})", f"{len(roles):,}"), *((f"Roles in {t}", str(n)) for t, n in teams[:5])),
        )

    # ------------------------------------------------------------------ news (Tavily)
    async def news(self, company: str) -> list[SearchHit]:
        name = re.sub(r"[\"()]", " ", company).strip()
        if len(name) < 2:
            raise SourceUnavailable("Say which company's news to look up.")
        # as the press writes it: "Nvidia", not "Nvidia Corporation"
        short = " ".join(w for w in name.split() if w.lower().strip(".,") not in _SUFFIXES) or name
        body = {
            "query": f'"{short}" news',
            "topic": "news",
            "days": 90,
            "max_results": 10,
            "search_depth": "basic",
            "include_answer": False,
        }
        try:
            if self._client is not None:
                response = await self._client.post(
                    TAVILY_URL, json=body, headers=self._tavily_headers(), timeout=TIMEOUT
                )
            else:
                async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
                    response = await client.post(TAVILY_URL, json=body, headers=self._tavily_headers())
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"The news search didn't answer ({type(exc).__name__})", passing=True) from exc
        if response.status_code != 200:  # 429 rate limit, 432/433 plan limits, 5xx: all passing
            raise SourceUnavailable(f"The news search answered {response.status_code}", passing=True)
        try:
            results = response.json().get("results") or []
        except ValueError as exc:
            raise SourceUnavailable("The news search answered with something that isn't JSON", passing=True) from exc

        wanted = [w for w in normalize_name(name).split() if len(w) > 1] or [name.lower()]
        # Tavily's "days" isn't a hard limit (it returns older pages too, and undated ones that
        # aren't articles): only articles dated in the last three months are kept.
        since = (datetime.now(UTC) - timedelta(days=92)).date().isoformat()
        articles: list[tuple[str, SearchHit]] = []
        seen: set[str] = set()
        for r in results:
            title, url = str(r.get("title") or "").strip(), str(r.get("url") or "")
            summary = " ".join(str(r.get("content") or "").split())
            if not title or not url.startswith(("http://", "https://")) or title.lower() in seen:
                continue
            if not all(w in f"{title} {summary}".lower() for w in wanted):
                continue  # about something else that shares a word
            day = news_date(r.get("published_date"))
            if day is None or day < since:
                continue
            seen.add(title.lower())
            outlet = (urlsplit(url).hostname or "").removeprefix("www.")
            hit = SearchHit(
                title=title,
                url=url,
                content=f"News article, {day}, {outlet}: {title}. {summary}"[:TEXT_CHARS],
                provider=NEWS_PROVIDER,
                rows=((day, outlet),),
            )
            articles.append((day, hit))
        if not articles:
            raise SourceUnavailable(f"No news about {company} in the last three months.")
        articles.sort(key=lambda a: a[0], reverse=True)  # newest first
        return [hit for _, hit in articles[:NEWS_ARTICLES]]

    def _tavily_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._tavily_key}", "User-Agent": self._agent}

    # ------------------------------------------------------------------ App Store
    async def app_reviews(self, app: str) -> list[SearchHit]:
        data = await self._json(
            "https://itunes.apple.com/search", params={"term": app, "entity": "software", "limit": 5, "country": "us"}
        )
        results = (data or {}).get("results") or []
        if not results:
            raise SourceUnavailable(f"No app called {app!r} on the US App Store.")
        wanted = normalize_name(app)
        best = next(
            (
                r
                for r in results
                if wanted and wanted in normalize_name(f"{r.get('trackName', '')} {r.get('sellerName', '')}")
            ),
            results[0],
        )
        track = int(best["trackId"])
        page = str(best.get("trackViewUrl") or f"https://apps.apple.com/us/app/id{track}").split("?")[0]
        rating, count = float(best.get("averageUserRating") or 0), int(best.get("userRatingCount") or 0)
        rows = [("App Store rating", f"{rating:.1f} of 5 ({count:,} ratings)")]
        lines = [
            f"{best.get('trackName')} by {best.get('sellerName')} on the US App Store: rated "
            f"{float(best.get('averageUserRating') or 0):.1f} out of 5 from {int(best.get('userRatingCount') or 0):,} "
            f"ratings; price {best.get('formattedPrice') or 'n/a'}; version {best.get('version')} released "
            f"{str(best.get('currentVersionReleaseDate') or '')[:10]}."
        ]
        feed = await self._json(f"https://itunes.apple.com/us/rss/customerreviews/id={track}/sortby=mostrecent/json")
        entries = ((feed or {}).get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        reviews = [e for e in entries if isinstance(e, dict) and "im:rating" in e]
        if reviews:
            stars = [int(e["im:rating"]["label"]) for e in reviews]
            spread = Counter(stars)
            rows.append(("Recent reviews", f"{sum(stars) / len(stars):.1f} of 5 (latest {len(reviews)})"))
            lines.append(
                f"Its {len(reviews)} most recent reviews average {sum(stars) / len(stars):.1f} stars "
                f"(" + ", ".join(f"{s}★ {spread.get(s, 0)}" for s in (5, 4, 3, 2, 1)) + ")."
            )
            quoted = []
            for e in reviews[:8]:
                title = str((e.get("title") or {}).get("label") or "").strip()
                if title:
                    quoted.append(f'"{title}" ({e["im:rating"]["label"]}★)')
            if quoted:
                lines.append("Recent review titles: " + "; ".join(quoted) + ".")
        return [
            SearchHit(
                title=f"{best.get('trackName')}: App Store ratings and reviews",
                url=page,
                content="\n".join(lines)[:TEXT_CHARS],
                provider="App Store",
                rows=(*rows, ("Price", str(best.get("formattedPrice") or "n/a"))),
            )
        ]

    # ------------------------------------------------------------------ OpenAlex
    async def research_output(self, company: str) -> list[SearchHit]:
        data = await self._json("https://api.openalex.org/institutions", params={"search": company, "per_page": 5})
        results = (data or {}).get("results") or []
        companies = [r for r in results if r.get("type") == "company"] or results
        if not companies:
            raise SourceUnavailable(f"OpenAlex has no research institution called {company!r}.")
        inst = companies[0]
        page = str(inst.get("id") or "")
        years = sorted(inst.get("counts_by_year") or [], key=lambda y: y.get("year", 0), reverse=True)[:4]
        lines = [
            f"{inst.get('display_name')} in OpenAlex (the open index of research papers): "
            f"{int(inst.get('works_count') or 0):,} works, cited {int(inst.get('cited_by_count') or 0):,} times in all."
        ]
        if years:
            lines.append(
                "Works per year: "
                + "; ".join(
                    f"{y['year']}: {y.get('works_count', 0)} (cited {y.get('cited_by_count', 0):,} times)"
                    for y in years
                )
                + "."
            )
        short = page.rsplit("/", 1)[-1]
        if re.match(r"^I\d+$", short):
            works = await self._json(
                "https://api.openalex.org/works",
                params={
                    # papers and preprints out by today (OpenAlex also lists datasets, and some
                    # works carry a future publication date)
                    "filter": f"authorships.institutions.id:{short},type:article|preprint,"
                    f"to_publication_date:{datetime.now(UTC).date().isoformat()}",
                    "sort": "publication_date:desc",
                    "per_page": 6,
                    "select": "title,publication_date,cited_by_count",
                },
            )
            titles = [
                f'"{w.get("title")}" ({w.get("publication_date")})'
                for w in (works or {}).get("results") or []
                if w.get("title")
            ]
            if titles:
                lines.append("Latest papers: " + "; ".join(titles) + ".")
        return [
            SearchHit(
                title=f"{inst.get('display_name')}: research output (OpenAlex)",
                url=page,
                content="\n".join(lines)[:TEXT_CHARS],
                provider="OpenAlex",
                rows=(
                    ("Research works", f"{int(inst.get('works_count') or 0):,}"),
                    ("Citations", f"{int(inst.get('cited_by_count') or 0):,}"),
                    *((f"Works in {y['year']}", f"{y.get('works_count', 0):,}") for y in years[:3]),
                ),
            )
        ]

    # ------------------------------------------------------------------ GitHub
    async def github(self, org: str) -> list[SearchHit]:
        name = org.strip().removeprefix("https://github.com/").strip("/").split("/")[0]
        if not _GITHUB_ORG.match(name):
            raise SourceUnavailable("That isn't a GitHub organisation name (e.g. 'anthropics').")
        headers = {"Accept": "application/vnd.github+json"}
        if self._settings.github_token:
            headers["Authorization"] = f"Bearer {self._settings.github_token.get_secret_value()}"
        profile = await self._json(f"https://api.github.com/orgs/{name}", headers=headers)
        if profile is None:
            profile = await self._json(f"https://api.github.com/users/{name}", headers=headers)
        if profile is None:
            raise SourceUnavailable(f"No GitHub organisation called {name!r}.")
        repos = await self._json(
            "https://api.github.com/search/repositories",
            params={
                "q": f"org:{name}" if profile.get("type") == "Organization" else f"user:{name}",
                "sort": "stars",
                "per_page": 8,
            },
            headers=headers,
        )
        items = (repos or {}).get("items") or []
        total_stars = sum(int(r.get("stargazers_count") or 0) for r in items)
        public, followers = int(profile.get("public_repos") or 0), int(profile.get("followers") or 0)
        lines = [
            f"{profile.get('name') or name} on GitHub (github.com/{name}): {public} public repositories, "
            f"{followers:,} followers; its top {len(items)} repositories have {total_stars:,} stars between them."
        ]
        for r in items:
            lines.append(
                f"- {r.get('full_name')}: {int(r.get('stargazers_count') or 0):,} stars, "
                f"{r.get('language') or 'no main language'}, last pushed {str(r.get('pushed_at') or '')[:10]}"
                + (f": {str(r.get('description'))[:140]}" if r.get("description") else "")
            )
        return [
            SearchHit(
                title=f"{name} on GitHub",
                url=f"https://github.com/{quote(name)}",
                content="\n".join(lines)[:TEXT_CHARS],
                provider="GitHub",
                rows=(
                    ("Public repositories", f"{public:,}"),
                    ("GitHub followers", f"{followers:,}"),
                    *((str(r.get("full_name")), f"{int(r.get('stargazers_count') or 0):,} stars") for r in items[:3]),
                ),
            )
        ]

    # ------------------------------------------------------------------ Wikidata
    async def company_profile(self, company: str, website: str | None = None) -> list[SearchHit]:
        """A company's facts from Wikidata, free and open: founded, headquarters, employees,
        revenue, founders, chief executive, parent or owner, and stock exchange. What a private
        company has no SEC filing for. The entity must be a company, and the one whose official
        website is `website` when it's given (a name alone can match another company)."""
        name = " ".join(company.split())[:100]
        if not name:
            raise SourceUnavailable("Give the company's name.")
        found = await self._json(
            WIKIDATA,
            headers=WIKIDATA_HEADERS,
            params={
                "action": "wbsearchentities",
                "search": name,
                "language": "en",
                "type": "item",
                "limit": 7,
                "format": "json",
            },
        )
        ids = [e["id"] for e in (found or {}).get("search", []) if isinstance(e, dict) and e.get("id")]
        if not ids:
            raise SourceUnavailable(f"Wikidata has no entry for {name!r}.")
        got = await self._json(
            WIKIDATA,
            headers=WIKIDATA_HEADERS,
            params={
                "action": "wbgetentities",
                "ids": "|".join(ids),
                "props": "claims|labels|descriptions",
                "languages": "en",
                "format": "json",
            },
        )
        entities = (got or {}).get("entities") or {}
        host = (website or "").lower().removeprefix("www.")

        def sites(e: dict[str, Any]) -> list[str]:
            out = []
            for v in _values(e, "P856"):
                h = urlsplit(str(v)).hostname or ""
                out.append(h.lower().removeprefix("www."))
            return out

        def companyish(e: dict[str, Any]) -> bool:
            return any(p in (e.get("claims") or {}) for p in ("P1128", "P2139", "P112", "P169", "P414", "P452"))

        candidates = [entities[i] for i in ids if i in entities]
        entity = next((e for e in candidates if host and host in sites(e)), None)
        if entity is None and not host:
            entity = next((e for e in candidates if companyish(e)), None)
        if entity is None:
            raise SourceUnavailable(f"Wikidata has no company entry for {name!r}" + (f" at {host}." if host else "."))

        refs = sorted(
            {str(v) for p in ("P159", "P112", "P169", "P749", "P127", "P414", "P452") for v in _values(entity, p)}
        )
        labels: dict[str, str] = {}
        if refs:
            named = await self._json(
                WIKIDATA,
                headers=WIKIDATA_HEADERS,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(refs[:45]),
                    "props": "labels",
                    "languages": "en",
                    "format": "json",
                },
            )
            for qid, e in ((named or {}).get("entities") or {}).items():
                label = ((e.get("labels") or {}).get("en") or {}).get("value")
                if label:
                    labels[qid] = label

        def names(prop: str, most: int = 4) -> str:
            return ", ".join(labels[v] for v in [str(x) for x in _values(entity, prop)][:most] if v in labels)

        title = ((entity.get("labels") or {}).get("en") or {}).get("value") or name
        rows: list[tuple[str, str]] = []
        inception = _latest_time(entity, "P571")
        if inception:
            rows.append(("Founded", inception[:4]))
        for label, prop in (
            ("Headquarters", "P159"),
            ("Founders", "P112"),
            ("Chief executive", "P169"),
            ("Parent", "P749"),
            ("Owned by", "P127"),
            ("Stock exchange", "P414"),
            ("Industry", "P452"),
        ):
            if value := names(prop):
                rows.append((label, value))
        employees = _latest_quantity(entity, "P1128")
        if employees:
            rows.append(("Employees", f"{employees[0]:,.0f}" + (f" ({employees[1][:4]})" if employees[1] else "")))
        revenue = _latest_quantity(entity, "P2139")
        if revenue:
            amount = _short_money(revenue[0]) if revenue[2] == " USD" else f"{revenue[0]:,.0f}{revenue[2]}"
            rows.append(("Revenue", amount + (f" ({revenue[1][:4]})" if revenue[1] else "")))
        if not rows:
            raise SourceUnavailable(f"Wikidata's entry for {title} has no company facts.")
        description = ((entity.get("descriptions") or {}).get("en") or {}).get("value") or ""
        listed = (
            "listed" if "Stock exchange" in dict(rows) else "not listed on a stock exchange, as far as Wikidata says"
        )
        lines = [f"{title} on Wikidata ({description}); {listed}."] + [f"- {k}: {v}" for k, v in rows]
        qid = entity.get("id", "")
        return [
            SearchHit(
                title=f"{title} on Wikidata",
                url=f"https://www.wikidata.org/wiki/{quote(qid)}",
                content="\n".join(lines)[:TEXT_CHARS],
                provider="Wikidata",
                rows=tuple(rows),
            )
        ]


CURRENT_ONLY = {"P169", "P749", "P127", "P159"}  # roles and ties that end: only those still current


def _values(entity: dict[str, Any], prop: str) -> list[Any]:
    """A property's values, each once: entity ids for items, the value itself otherwise. For a
    role that ends (chief executive, parent, owner, headquarters), only claims without an end
    time (P582), deprecated ones never."""
    out: list[Any] = []
    for claim in (entity.get("claims") or {}).get(prop) or []:
        if claim.get("rank") == "deprecated":
            continue
        if prop in CURRENT_ONLY and (claim.get("qualifiers") or {}).get("P582"):
            continue
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        item = value["id"] if isinstance(value, dict) and "id" in value else value
        if item is not None and item not in out:
            out.append(item)
    return out


def _when(claim: dict[str, Any]) -> str:
    """A claim's "point in time" qualifier (P585), as "+2024-00-00T…" or ""."""
    for q in (claim.get("qualifiers") or {}).get("P585") or []:
        value = (q.get("datavalue") or {}).get("value") or {}
        if isinstance(value, dict) and value.get("time"):
            return str(value["time"]).lstrip("+")
    return ""


def _latest_time(entity: dict[str, Any], prop: str) -> str | None:
    times = [str(v.get("time", "")).lstrip("+") for v in _values(entity, prop) if isinstance(v, dict)]
    return min(times) if times else None  # founding: the earliest


def _latest_quantity(entity: dict[str, Any], prop: str) -> tuple[float, str, str] | None:
    """The newest (amount, when, " USD"-style unit note) of a quantity property."""
    best: tuple[float, str, str] | None = None
    for claim in (entity.get("claims") or {}).get(prop) or []:
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if not isinstance(value, dict) or "amount" not in value:
            continue
        try:
            amount = float(str(value["amount"]).lstrip("+"))
        except ValueError:
            continue
        unit = str(value.get("unit", ""))
        note = " USD" if unit.endswith("/Q4917") else " EUR" if unit.endswith("/Q4916") else ""
        when = _when(claim)
        if best is None or when > best[1]:
            best = (amount, when, note)
    return best


def news_date(value: Any) -> str | None:
    """Tavily's published_date ("Wed, 20 Nov 2026 10:15:00 GMT", or ISO) as 2026-11-20."""
    if not value:
        return None
    text = str(value).strip()
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None
