"""Company favicons for the report cards: GET /api/favicon/{website}.

The server fetches a website's icon once, from DuckDuckGo's icon service, and caches it in
Redis for a week, so a visitor's browser only ever talks to this site: no third party learns
who looks at which company.
The service is the only host fetched, whatever the website, so this can't be used to make the
server request arbitrary addresses. A website with no icon is remembered for a day, and
answers 404: the page then shows the company's initials.

Open without signing in (the sample reports' cards), so new lookups are limited per client:
FETCHES_PER_IP_PER_HOUR icons not cached yet.

Keys (under `compete:`):
  favicon:{website}       "content-type|base64 bytes", or "" for none
  favicon:ip:{ip}         New lookups from one client this hour
"""

import base64
import logging
from collections.abc import Awaitable, Callable

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from app.store import PREFIX
from app.websites import normalize_website

log = logging.getLogger("compete.favicons")

SERVICE = "https://icons.duckduckgo.com/ip3/{website}.ico"
FOUND_TTL = 7 * 86400
MISSING_TTL = 86400
MAX_BYTES = 100_000
FETCHES_PER_IP_PER_HOUR = 120
# Not SVG: markup from another site is never served from this one.
IMAGE_TYPES = {"image/x-icon", "image/vnd.microsoft.icon", "image/png", "image/gif", "image/jpeg"}

# website -> (content type, bytes), or None for no icon; replaceable in tests.
Fetcher = Callable[[str], Awaitable[tuple[str, bytes] | None]]


async def fetch_icon(website: str) -> tuple[str, bytes] | None:
    async with httpx.AsyncClient(timeout=4, follow_redirects=False) as http:
        response = await http.get(SERVICE.format(website=website))
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if response.status_code != 200 or kind not in IMAGE_TYPES or not 0 < len(response.content) <= MAX_BYTES:
        return None
    return kind, response.content


router = APIRouter()


@router.get(
    "/api/favicon/{website}",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}, 404: {}},
)
async def favicon(website: str, request: Request) -> Response:
    try:
        host = normalize_website(website)
    except ValueError:
        raise HTTPException(404, "No icon.") from None
    redis = request.app.state.store.redis
    key = f"{PREFIX}favicon:{host}"
    cached: str | None = await redis.get(key)
    if cached is None:
        ip = request.client.host if request.client else "unknown"
        hour = f"{PREFIX}favicon:ip:{ip}"
        count = await redis.incr(hour)
        if count == 1:
            await redis.expire(hour, 3600)
        if count > FETCHES_PER_IP_PER_HOUR:
            raise HTTPException(429, "Too many icons. Try again later.")
        fetcher: Fetcher = getattr(request.app.state, "favicon_fetcher", None) or fetch_icon
        try:
            found = await fetcher(host)
        except Exception as exc:  # a slow or failing icon service just means initials
            log.info("No favicon for %s: %s", host, exc)
            found = None
        cached = f"{found[0]}|{base64.b64encode(found[1]).decode()}" if found else ""
        await redis.set(key, cached, ex=FOUND_TTL if found else MISSING_TTL)
    if not cached:
        raise HTTPException(404, "No icon.")
    kind, data = cached.split("|", 1)
    return Response(
        base64.b64decode(data),
        media_type=kind,
        headers={"Cache-Control": "public, max-age=604800", "X-Content-Type-Options": "nosniff"},
    )
