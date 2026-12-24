"""What to check for a company, and each source's snapshot of it.

Discovery: a company's probes come first from its report, whose structured sources already
name them in their addresses (the CIK in sec.gov's, the board in Greenhouse's, the org in
GitHub's, the app id in the App Store's, the page in the Internet Archive's, the institution
in OpenAlex's). No guessing and no model call. What the report didn't have, the worker looks
up once (`discover`): the SEC filer by name, a job board from the website, the GitHub org from
the domain, each kept only if it answers. News always (by name).

Snapshots: comparable data, not text. Each reuses its source's calls in
app/pipeline/datasources.py (same hosts, same limits), so what reports see doesn't change.
A source with nothing to say raises SourceUnavailable, like the reports' lookups.
"""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from app.pipeline.datasources import (
    EIGHT_K_ITEMS,
    TIMEOUT,
    DataSources,
    SourceUnavailable,
    normalize_name,
    page_text,
    price_mentions,
)
from app.schemas import Report
from app.signals.store import Probe

DAY = timedelta(days=1)
CADENCE = {  # how often each source is checked
    "filings": DAY,
    "jobs": DAY,
    "apps": DAY,
    "github": DAY,
    "news": DAY,
    "pricing": 7 * DAY,  # the Internet Archive takes days to weeks to catch a page
    "research": 7 * DAY,
}
RETRY = timedelta(hours=6)  # after a source fails

_BOARDS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}
_BOARD_LABEL = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workday": "Workday"}
# A Workday career site: https://{tenant}.wd{N}.myworkdayjobs.com/[{locale}/]{site}. Most large
# companies use one; only a site a report cited is checked (no guessing at tenants).
_WORKDAY = re.compile(r"^([a-z0-9-]{2,60})\.(wd\d{1,3})\.myworkdayjobs\.com$")
_WORKDAY_SITE = re.compile(r"^[A-Za-z0-9_-]{2,80}$")


def company_key(name: str) -> str:
    """ "Tesla, Inc." and "TESLA INC" are one company: "tesla"."""
    import hashlib

    words = normalize_name(name).split() if name.isascii() else re.findall(r"[^\W_]+", name.casefold())
    key = "-".join(words)
    if key and len(key) <= 80:
        return key
    return (key[:63] or "company") + "-" + hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def probes_from_report(report: Report, company: str) -> list[Probe]:
    """The probes a report's own structured sources name for one of its companies."""
    wanted = company_key(company)
    out: dict[str, Probe] = {}
    first = wanted.split("-")[0]
    for s in report.sources:
        if s.data and company_key(s.data.company) == wanted:
            probe = probe_from_url(s.url, s.title)
            if probe:
                out.setdefault(probe.key, probe)
        elif not s.data and first:
            # a page the researchers read: only a Workday career site, and only the company's own
            # (its tenant starts with the company's name: "tesla" for Tesla)
            probe = probe_from_url(s.url, s.title)
            if probe and probe.arg.startswith(f"workday:{first}"):
                out.setdefault(probe.key, probe)
    news = Probe(source="news", arg=company, label=f"News: {company}")
    out.setdefault(news.key, news)
    return list(out.values())


def probe_from_url(url: str, title: str = "") -> Probe | None:
    parts = urlsplit(url)
    host, path = (parts.hostname or "").lower(), parts.path
    if host.endswith("sec.gov"):
        m = re.search(r"/edgar/data/(\d+)/", path) or re.search(r"CIK=0*(\d+)", parts.query, re.I)
        if m:
            name = title.split(":")[0].strip() or "SEC filer"
            return Probe(source="filings", arg=str(int(m.group(1))), label=f"SEC: {name} (CIK {int(m.group(1))})")
    workday = _WORKDAY.match(host)
    if workday:
        parts_ = [p for p in path.strip("/").split("/") if p]
        if parts_ and re.match(r"^[a-z]{2}-[A-Z]{2}$", parts_[0]):  # a locale first: en-US
            parts_ = parts_[1:]
        if parts_ and _WORKDAY_SITE.match(parts_[0]):
            tenant, shard = workday.groups()
            return Probe(
                source="jobs", arg=f"workday:{tenant}:{shard}:{parts_[0]}", label=f"Workday job board: {tenant}"
            )
    if host in _BOARDS:
        board = path.strip("/").split("/")[0]
        if re.match(r"^[a-z0-9][a-z0-9-]{1,60}$", board):
            kind = _BOARDS[host]
            return Probe(source="jobs", arg=f"{kind}:{board}", label=f"{_BOARD_LABEL[kind]} job board: {board}")
    if host == "apps.apple.com":
        m = re.search(r"/id(\d+)", path)
        if m:
            name = title.split(":")[0].strip() or "app"
            return Probe(source="apps", arg=m.group(1), label=f"App Store: {name}")
    if host == "github.com":
        org = path.strip("/").split("/")[0]
        if re.match(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$", org):
            return Probe(source="github", arg=org, label=f"GitHub: {org}")
    if host == "web.archive.org":
        m = re.match(r"^/web/\d+[a-z_]*/(.+)$", path)
        if m:
            page = re.sub(r"^https?://(www\.)?", "", unquote(m.group(1))).rstrip("/")
            return Probe(source="pricing", arg=page, label=f"Pricing page: {page}")
    if host == "openalex.org":
        m = re.match(r"^/(I\d+)$", path)
        if m:
            name = title.split(":")[0].strip() or "institution"
            return Probe(source="research", arg=m.group(1), label=f"OpenAlex: {name}")
    return None


async def discover(data: DataSources, name: str, website: str | None, probes: list[Probe]) -> list[Probe]:
    """Adds the probes the report didn't name, each only if its source answers for this company."""
    have = {p.source for p in probes}
    found = list(probes)
    if "filings" not in have:
        try:
            filer = await data.sec_company(name)
        except SourceUnavailable:
            filer = None
        if filer:
            cik = int(filer["cik_str"])
            found.append(Probe(source="filings", arg=str(cik), label=f"SEC: {filer.get('title')} (CIK {cik})"))
    if "jobs" not in have:
        for board in data.board_names(name, website):
            hit = None
            for kind, look in (("greenhouse", data._greenhouse), ("lever", data._lever), ("ashby", data._ashby)):
                try:
                    answer = await look(board)
                except SourceUnavailable:
                    answer = None
                if answer and answer[0]:
                    hit = Probe(source="jobs", arg=f"{kind}:{board}", label=f"{_BOARD_LABEL[kind]} job board: {board}")
                    break
            if hit:
                found.append(hit)
                break
    if "apps" not in have:
        app = await _app_by_seller(data, name)
        if app:
            found.append(app)
    if "github" not in have and website:
        label = (urlsplit(website if "://" in website else f"https://{website}").hostname or "").removeprefix("www.")
        org = label.split(".")[0]
        if org and re.match(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$", org):
            try:
                profile = await data._json(f"https://api.github.com/orgs/{org}", headers=_github_headers(data))
            except SourceUnavailable:
                profile = None
            # the org must be this company's: its name or its website matches
            if profile and (
                normalize_name(str(profile.get("name") or "")) == normalize_name(name)
                or label in str(profile.get("blog") or "")
            ):
                found.append(Probe(source="github", arg=org, label=f"GitHub: {org}"))
    return found


async def _app_by_seller(data: DataSources, name: str) -> Probe | None:
    """The company's own app on the App Store: the top result whose seller is the company (never
    an app that only shares a word with it)."""
    try:
        found = await data._json(
            "https://itunes.apple.com/search", params={"term": name, "entity": "software", "limit": 10, "country": "us"}
        )
    except SourceUnavailable:
        return None
    wanted = normalize_name(name)
    for r in (found or {}).get("results") or []:
        seller = normalize_name(str(r.get("sellerName") or ""))
        if wanted and (seller == wanted or seller.split()[: len(wanted.split())] == wanted.split()):
            return Probe(source="apps", arg=str(int(r["trackId"])), label=f"App Store: {r.get('trackName')}")
    return None


def _github_headers(data: DataSources) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    if data._settings.github_token:
        headers["Authorization"] = f"Bearer {data._settings.github_token.get_secret_value()}"
    return headers


class Snapshotter:
    """Each source's snapshot of one probe: plain JSON, so two can be compared."""

    def __init__(self, data: DataSources) -> None:
        self.data = data

    async def take(self, probe: Probe) -> dict[str, Any]:
        take = getattr(self, f"_{probe.source}", None)
        if take is None:
            raise SourceUnavailable(f"No snapshot for {probe.source}")
        result: dict[str, Any] = await take(probe.arg)
        return result

    # ------------------------------------------------------------------ SEC EDGAR
    async def _filings(self, cik: str) -> dict[str, Any]:
        number = int(cik)
        submissions = await self.data._json(f"https://data.sec.gov/submissions/CIK{number:010d}.json")
        if not submissions:
            raise SourceUnavailable(f"The SEC has no filer with CIK {number}.")
        recent = (submissions.get("filings") or {}).get("recent") or {}
        wanted = {"10-K", "10-Q", "8-K", "20-F", "40-F", "6-K", "S-1", "DEF 14A"}
        filings = []
        for i, form in enumerate(recent.get("form") or []):
            if form not in wanted:
                continue
            accession = str(recent["accessionNumber"][i])
            document = str((recent.get("primaryDocument") or [""] * (i + 1))[i])
            items = [x.strip() for x in str((recent.get("items") or [""] * (i + 1))[i] or "").split(",") if x.strip()]
            filings.append(
                {
                    "accession": accession,
                    "form": form,
                    "date": str(recent["filingDate"][i]),
                    "items": [x for x in items if x != "9.01"],  # exhibits: every 8-K has them
                    "url": f"https://www.sec.gov/Archives/edgar/data/{number}/{accession.replace('-', '')}/{document}",
                }
            )
            if len(filings) >= 40:
                break
        return {"name": str(submissions.get("name") or ""), "filings": filings}

    # ------------------------------------------------------------------ job boards
    async def _jobs(self, arg: str) -> dict[str, Any]:
        kind, _, board = arg.partition(":")
        if kind == "workday":
            return await self._workday(board)
        look = {"greenhouse": self.data._greenhouse, "lever": self.data._lever, "ashby": self.data._ashby}.get(kind)
        if look is None:
            raise SourceUnavailable(f"Unknown job board {kind!r}")
        found = await look(board)
        if found is None:
            raise SourceUnavailable(f"The {kind} job board {board!r} doesn't answer any more.")
        roles, page, _ = found
        return {
            "page": page,
            "total": len(roles),
            "teams": dict(Counter(team for _, team, _ in roles).most_common(40)),
            "locations": dict(Counter(place for _, _, place in roles if place).most_common(20)),
        }

    async def _workday(self, arg: str) -> dict[str, Any]:
        """A Workday site's open roles: the total, and by job family when the site lists them."""
        tenant, shard, site = [*arg.split(":"), "", "", ""][:3]
        host = f"{tenant}.{shard}.myworkdayjobs.com"
        if not _WORKDAY.match(host) or not _WORKDAY_SITE.match(site):
            raise SourceUnavailable("That isn't a Workday career site.")
        url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
        headers = {"User-Agent": self.data._agent, "Accept": "application/json", "Content-Type": "application/json"}
        try:
            if self.data._client is not None:
                response = await self.data._client.post(url, json=body, headers=headers, timeout=TIMEOUT)
            else:
                async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
                    response = await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"{host} didn't answer ({type(exc).__name__})", passing=True) from exc
        if response.status_code != 200:
            raise SourceUnavailable(f"{host} answered {response.status_code}", passing=response.status_code >= 500)
        try:
            data = response.json()
        except ValueError as exc:
            raise SourceUnavailable(f"{host} answered with something that isn't JSON", passing=True) from exc
        teams: dict[str, int] = {}
        for facet in data.get("facets") or []:
            if str(facet.get("facetParameter") or "").lower() in ("jobfamilygroup", "jobfamily"):
                for v in facet.get("values") or []:
                    if v.get("descriptor") and v.get("count"):
                        teams[str(v["descriptor"])] = int(v["count"])
                break
        return {"page": f"https://{host}/{site}", "total": int(data.get("total") or 0), "teams": teams, "locations": {}}

    # ------------------------------------------------------------------ App Store
    async def _apps(self, track: str) -> dict[str, Any]:
        data = await self.data._json("https://itunes.apple.com/lookup", params={"id": track, "country": "us"})
        results = (data or {}).get("results") or []
        if not results:
            raise SourceUnavailable(f"No App Store app with id {track}.")
        app = results[0]
        feed = await self.data._json(
            f"https://itunes.apple.com/us/rss/customerreviews/id={track}/sortby=mostrecent/json"
        )
        entries = ((feed or {}).get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        stars = [int(e["im:rating"]["label"]) for e in entries if isinstance(e, dict) and "im:rating" in e]
        return {
            "name": str(app.get("trackName") or ""),
            "url": str(app.get("trackViewUrl") or f"https://apps.apple.com/us/app/id{track}").split("?")[0],
            "version": str(app.get("version") or ""),
            "released": str(app.get("currentVersionReleaseDate") or "")[:10],
            "notes": " ".join(str(app.get("releaseNotes") or "").split())[:600],
            "rating": round(float(app.get("averageUserRating") or 0), 2),
            "ratings": int(app.get("userRatingCount") or 0),
            "recent": round(sum(stars) / len(stars), 2) if stars else None,
            "recent_count": len(stars),
        }

    # ------------------------------------------------------------------ GitHub
    async def _github(self, org: str) -> dict[str, Any]:
        headers = _github_headers(self.data)
        profile = await self.data._json(f"https://api.github.com/orgs/{org}", headers=headers)
        if profile is None:
            profile = await self.data._json(f"https://api.github.com/users/{org}", headers=headers)
        if profile is None:
            raise SourceUnavailable(f"No GitHub organisation called {org!r}.")
        scope = f"org:{org}" if profile.get("type") == "Organization" else f"user:{org}"
        top = await self.data._json(
            "https://api.github.com/search/repositories",
            params={"q": scope, "sort": "stars", "per_page": 10},
            headers=headers,
        )
        since = (datetime.now(UTC) - timedelta(days=30)).date().isoformat()
        new = await self.data._json(
            "https://api.github.com/search/repositories",
            params={"q": f"{scope} created:>={since}", "sort": "updated", "per_page": 10},
            headers=headers,
        )
        return {
            "public_repos": int(profile.get("public_repos") or 0),
            "top": {str(r["full_name"]): int(r.get("stargazers_count") or 0) for r in (top or {}).get("items") or []},
            "new": {
                str(r["full_name"]): {
                    "created": str(r.get("created_at") or "")[:10],
                    "url": str(r.get("html_url") or ""),
                    "description": str(r.get("description") or "")[:200],
                }
                for r in (new or {}).get("items") or []
                if not r.get("fork")
            },
        }

    # ------------------------------------------------------------------ news
    async def _news(self, company: str) -> dict[str, Any]:
        hits = await self.data.news(company)
        return {
            "articles": [
                {
                    "url": h.url,
                    "title": h.title,
                    "date": h.rows[0][0] if h.rows else None,
                    "outlet": h.rows[0][1] if h.rows else "",
                }
                for h in hits
            ]
        }

    # ------------------------------------------------------------------ Internet Archive
    async def _pricing(self, page: str) -> dict[str, Any]:
        rows = await self.data._json(
            "https://web.archive.org/cdx/search/cdx",
            params={"url": page, "output": "json", "fl": "timestamp,original", "filter": "statuscode:200", "limit": -1},
        )
        latest = [(r[0], r[1]) for r in (rows or [])[1:] if len(r) >= 2]
        if not latest:
            raise SourceUnavailable(f"The Internet Archive has no snapshot of {page}.")
        stamp, original = latest[-1]
        response = await self.data._get(f"https://web.archive.org/web/{stamp}id_/{original}")
        if response.status_code >= 400:
            raise SourceUnavailable(f"The Internet Archive's snapshot of {page} couldn't be read.", passing=True)
        return {
            "stamp": stamp,
            "seen": datetime.strptime(stamp[:8], "%Y%m%d").date().isoformat(),
            "url": f"https://web.archive.org/web/{stamp}/{original}",
            "prices": price_mentions(page_text(response.text)),
        }

    # ------------------------------------------------------------------ OpenAlex
    async def _research(self, institution: str) -> dict[str, Any]:
        works = await self.data._json(
            "https://api.openalex.org/works",
            params={
                "filter": f"authorships.institutions.id:{institution},type:article|preprint,"
                f"to_publication_date:{datetime.now(UTC).date().isoformat()}",
                "sort": "publication_date:desc",
                "per_page": 10,
                "select": "id,title,publication_date,cited_by_count",
            },
        )
        results = (works or {}).get("results") or []
        if not results:
            raise SourceUnavailable(f"OpenAlex has no recent papers from {institution}.")
        return {
            "papers": [
                {"id": str(w.get("id") or ""), "title": str(w.get("title") or ""), "date": w.get("publication_date")}
                for w in results
                if w.get("title")
            ]
        }


def eight_k_named(items: list[str]) -> list[str]:
    return [EIGHT_K_ITEMS.get(x, f"item {x}") for x in items]
