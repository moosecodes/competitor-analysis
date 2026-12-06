"""Thumbnails for "In the News": GET /api/news-image?url=<article url>.

Each article's own preview image (its `og:image`, the picture a link shows when it's shared)
is fetched once by the worker, right after a report is saved (app/worker.py), shrunk to a
small thumbnail and kept in Redis. Readers' browsers only ever talk to this site, so no
publisher learns who reads which report, and a publisher that blocks hotlinking or deletes
the picture doesn't leave a hole in the page.

The endpoint only reads what's stored: viewing a report never makes the server fetch
anything. The worker's fetches go to addresses that came from the web (the article, and
whatever image it names), so every hop is checked: http(s) on the standard ports only, the
host's every address public (no loopback, private, link-local or cloud-metadata addresses),
the connection pinned to the address that was checked (a second DNS answer can't swap in
another), at most a few redirects, each checked the same way, and size and time limits.
Images are decoded and re-encoded as a new JPEG, so the bytes served are never the
publisher's own.

Only thumbnails are kept (THUMB pixels, shown at half that), never the full image.

Keys (under `compete:`):
  newsimg:{sha256 of the article URL, 32 hex}   "image/jpeg|base64", or "" when it has none
"""

import asyncio
import base64
import hashlib
import html
import io
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.pipeline.datasources import NEWS_PROVIDER
from app.schemas import Report
from app.store import PREFIX

log = logging.getLogger("compete.news_images")

KEY = f"{PREFIX}newsimg:"
FOUND_TTL = 90 * 86400  # the articles are from the last three months
MISSING_TTL = 7 * 86400
THUMB = (192, 128)  # 3:2, drawn at 96 x 64 CSS pixels
MIN_WIDTH = 120  # smaller pictures are icons or tracking pixels, not a photo
MAX_PIXELS = 40_000_000
PAGE_BYTES = 600_000  # the preview tags are in the page's <head>
IMAGE_BYTES = 6_000_000
TIMEOUT = httpx.Timeout(5.0, connect=3.0)
# No reused connections: they're keyed by address, so one opened (and its certificate checked)
# for one host could otherwise carry a request for another host on the same address.
LIMITS = httpx.Limits(max_keepalive_connections=0)
REDIRECTS = 4
PARALLEL = 6
AGENT = "Mozilla/5.0 (compatible; CompeteBot/1.0; +https://compete.moosecodes.net)"
PAGE_TYPES = {"text/html", "application/xhtml+xml"}
# Not SVG (markup) or anything Pillow can't safely re-encode.
IMAGE_TYPES = {"image/jpeg", "image/jpg", "image/pjpeg", "image/png", "image/webp", "image/gif"}


class Blocked(Exception):
    """An address this server won't fetch, or a response it won't use."""


def image_key(article_url: str) -> str:
    return KEY + hashlib.sha256(article_url.encode()).hexdigest()[:32]


# ------------------------------------------------------------------ fetching, guarded
async def _public_address(host: str, port: int) -> str:
    """The address to connect to, if every address the host has is public; else Blocked."""
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise Blocked(f"{host} doesn't resolve") from exc
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses:
        raise Blocked(f"{host} has no address")
    for address in addresses:
        plain = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped else address
        if not plain.is_global or plain.is_multicast:
            raise Blocked(f"{host} isn't a public address")
    return str(addresses[0])


async def safe_get(client: httpx.AsyncClient, url: str, types: set[str], max_bytes: int) -> tuple[str, bytes, str]:
    """GET a public URL: (content type, body, final URL). Blocked for anything not allowed."""
    for _ in range(REDIRECTS + 1):
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
            raise Blocked("not a plain web address")
        try:
            port = parts.port
        except ValueError as exc:
            raise Blocked("a malformed port") from exc
        if port not in (None, 80, 443):
            raise Blocked("not a standard port")
        address = await _public_address(host, port or (443 if parts.scheme == "https" else 80))
        netloc = f"[{address}]" if ":" in address else address
        if port:
            netloc += f":{port}"
        headers = {"Host": parts.netloc.rsplit("@", 1)[-1], "User-Agent": AGENT, "Accept": ", ".join(sorted(types))}
        extensions = {"sni_hostname": host} if parts.scheme == "https" else {}
        async with client.stream(
            "GET", parts._replace(netloc=netloc).geturl(), headers=headers, extensions=extensions
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("location"):
                url = urljoin(url, response.headers["location"])
                continue
            if response.status_code != 200:
                raise Blocked(f"answered {response.status_code}")
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if kind not in types:
                raise Blocked(f"is {kind or 'untyped'}")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    if kind in PAGE_TYPES:  # the head is all that's needed
                        break
                    raise Blocked("too large")
            return kind, bytes(body[:max_bytes]), url
    raise Blocked("too many redirects")


# ------------------------------------------------------------------ the preview image
_META = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ATTR = re.compile(r"""([a-zA-Z_:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_PREFERRED = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")


def _attrs(tag: str) -> dict[str, str]:
    return {m[1].lower(): html.unescape(m[2] or m[3] or m[4] or "").strip() for m in _ATTR.finditer(tag)}


def preview_image(page: str, base: str) -> str | None:
    """The page's preview image as an absolute http(s) URL (og:image, then twitter:image,
    then <link rel="image_src">), or None."""
    found: dict[str, str] = {}
    for tag in _META.findall(page):
        a = _attrs(tag)
        name = (a.get("property") or a.get("name") or "").lower()
        if name in _PREFERRED and a.get("content") and name not in found:
            found[name] = a["content"]
    for tag in _LINK.findall(page):
        a = _attrs(tag)
        if a.get("rel", "").lower() == "image_src" and a.get("href"):
            found.setdefault("image_src", a["href"])
    for name in (*_PREFERRED, "image_src"):
        if name in found:
            url = urljoin(base, found[name])
            if url.startswith(("http://", "https://")):
                return url
    return None


def thumbnail(data: bytes) -> bytes | None:
    """A THUMB-sized JPEG cropped from the picture, or None if it isn't a usable photo.
    CPU-bound: run it in a thread."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if width < MIN_WIDTH or height < MIN_WIDTH * 0.5 or width * height > MAX_PIXELS:
                return None
            img.draft("RGB", (THUMB[0] * 2, THUMB[1] * 2))  # JPEGs: decode at a smaller size
            img.seek(0)  # a GIF's first frame
            picture = ImageOps.exif_transpose(img)
            if picture.mode in ("RGBA", "LA", "P"):
                picture = picture.convert("RGBA")
                flat = Image.new("RGB", picture.size, (255, 255, 255))
                flat.paste(picture, mask=picture.getchannel("A"))
                picture = flat
            picture = ImageOps.fit(picture.convert("RGB"), THUMB, Image.Resampling.LANCZOS, centering=(0.5, 0.4))
            out = io.BytesIO()
            picture.save(out, "JPEG", quality=76, optimize=True, progressive=True)
            return out.getvalue()
    except Exception:  # not an image, truncated, too big to decode: no thumbnail
        return None


async def fetch_thumbnail(article_url: str, client: httpx.AsyncClient | None = None) -> bytes | None:
    """The article's preview image as a thumbnail, or None (no image, blocked, failed)."""
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT, limits=LIMITS, follow_redirects=False)
    try:
        _, page, final = await safe_get(http, article_url, PAGE_TYPES, PAGE_BYTES)
        image = preview_image(page.decode("utf-8", "replace"), final)
        if image is None:
            log.info("No news image for %s: the page names none", article_url)
            return None
        _, data, _ = await safe_get(http, image, IMAGE_TYPES, IMAGE_BYTES)
        thumb = await asyncio.to_thread(thumbnail, data)
        if thumb is None:
            log.info("No news image for %s: its image isn't a usable photo", article_url)
        return thumb
    except (Blocked, httpx.HTTPError) as exc:
        log.info("No news image for %s: %s", article_url, str(exc) or type(exc).__name__)
        return None
    finally:
        if own:
            await http.aclose()


# ------------------------------------------------------------------ for a report
Fetch = Callable[[str], Awaitable[bytes | None]]


def news_urls(report: Report) -> list[str]:
    return list(dict.fromkeys(s.url for s in report.sources if s.data and s.data.provider == NEWS_PROVIDER))


async def fetch_news_images(redis: Any, report: Report, fetch: Fetch | None = None) -> int:
    """Fetches and stores the thumbnails of the report's news articles that aren't stored yet
    (found or known to have none). Returns how many were found."""
    urls = news_urls(report)
    if not urls:
        return 0
    known = await redis.mget([image_key(u) for u in urls])
    wanted = [u for u, k in zip(urls, known, strict=True) if k is None]
    if not wanted:
        return 0
    gate = asyncio.Semaphore(PARALLEL)
    async with httpx.AsyncClient(timeout=TIMEOUT, limits=LIMITS, follow_redirects=False) as client:
        get: Fetch = fetch or (lambda url: fetch_thumbnail(url, client))

        async def one(url: str) -> bool:
            async with gate:
                try:
                    thumb = await get(url)
                except Exception:
                    log.exception("News image for %s failed", url)
                    thumb = None
            value = f"image/jpeg|{base64.b64encode(thumb).decode()}" if thumb else ""
            await redis.set(image_key(url), value, ex=FOUND_TTL if thumb else MISSING_TTL)
            return thumb is not None

        found = sum(await asyncio.gather(*(one(u) for u in wanted)))
    log.info("News images for %s: %d of %d found", report.slug, found, len(wanted))
    return found


async def stored_images(redis: Any, report: Report) -> dict[str, bytes]:
    """The report's stored thumbnails, by article URL (for the PDF)."""
    urls = news_urls(report)
    if not urls:
        return {}
    values = await redis.mget([image_key(u) for u in urls])
    return {u: base64.b64decode(v.split("|", 1)[1]) for u, v in zip(urls, values, strict=True) if v}


# ------------------------------------------------------------------ the endpoint
router = APIRouter()


@router.get(
    "/api/news-image",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}, 404: {}},
)
async def news_image(request: Request, url: str = Query(max_length=2000)) -> Response:
    """An article's thumbnail, if the worker found one. Never fetches anything itself."""
    stored: str | None = await request.app.state.store.redis.get(image_key(url))
    if not stored:
        # Not yet (it may be fetched in a moment) or none: the page shows the outlet's icon.
        raise HTTPException(404, "No image.", headers={"Cache-Control": "public, max-age=300"})
    kind, data = stored.split("|", 1)
    return Response(
        base64.b64decode(data),
        media_type=kind,
        headers={"Cache-Control": "public, max-age=604800", "X-Content-Type-Options": "nosniff"},
    )
