"""Error tracking with Sentry. SENTRY_DSN set: the API, the report worker and the signals worker
send their errors to it, each tagged with its component and the release (APP_VERSION). Empty: off,
and nothing here does anything.

Errors only: SENTRY_TRACES_SAMPLE_RATE (0 to 1) adds performance traces. Unhandled exceptions are
sent, and so is everything logged at ERROR (`log.exception`), which is how most of the app reports
a failure it recovers from (a judge that couldn't run, an email that couldn't be queued).

What leaves the server is kept to the error itself: no user identity, cookies, request headers,
bodies or query strings (sign-in and reset links carry codes there), no stack-frame variables
(settings objects hold API keys; reports and prompts are customers' work), no model inputs or
outputs, no job arguments. Email addresses are masked in messages and breadcrumbs too.

The site's own errors (frontend/src/lib/errorTracking.ts) come through POST /api/errors, a tunnel
to Sentry: the Content-Security-Policy allows the browser to talk to this site only, and ad
blockers don't drop it. It forwards envelopes for the browser DSN (SENTRY_BROWSER_DSN, default
SENTRY_DSN) and nothing else.
"""

import json
import logging
import re
from typing import TYPE_CHECKING, Any, Literal

import httpx
from fastapi import APIRouter, Request, Response

from app.config import Settings

if TYPE_CHECKING:
    from sentry_sdk._types import Event, Hint

log = logging.getLogger("compete.errors")

Component = Literal["api", "worker", "signals-worker"]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# bytes: an error with its breadcrumbs is a few KB. The proxy (deploy/Caddyfile) refuses any
# /api/* body over 16KB before it reaches here, so this matches it rather than promising more.
ENVELOPE_LIMIT = 16 * 1024
PER_CLIENT_PER_HOUR = 60  # a broken page reports once a load; this is a loop, or abuse


def mask_emails(text: str) -> str:
    return EMAIL.sub("[email]", text)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return mask_emails(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def before_send(event: "Event", hint: "Hint") -> "Event | None":
    """The last look at an event before it goes: no request details beyond the method and path,
    no addresses anywhere in it."""
    request = event.get("request")
    if isinstance(request, dict):
        url = str(request.get("url", "")).split("?", 1)[0]
        event["request"] = {"method": request.get("method"), "url": url}
    event.pop("user", None)
    return _scrub(event)  # type: ignore[no-any-return]


def before_breadcrumb(crumb: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    return _scrub(crumb)  # type: ignore[no-any-return]


def init_error_tracking(settings: Settings, component: Component) -> bool:
    """Starts Sentry for this process when SENTRY_DSN is set. Returns whether it did."""
    if not settings.sentry_dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    off: dict[str, Any] = {"mode": "off"}
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        release=settings.app_version,
        environment=settings.sentry_environment,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        max_request_body_size="never",
        data_collection={  # type: ignore[arg-type]
            "user_info": False,
            "cookies": off,
            "http_headers": {"request": off},
            "http_bodies": [],
            "url_query_params": off,
            "gen_ai": {"inputs": False, "outputs": False},
            "queues": False,
            "database_query_data": False,
            "stack_frame_variables": False,
        },
        # ERROR logs become events (SDK 3 sends none by default); INFO and up are breadcrumbs.
        # Not Sentry's log product (level=None): the server's logs stay on the server.
        integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        before_send=before_send,
        before_breadcrumb=before_breadcrumb,
    )
    # Global: startup runs in its own context, which requests and jobs never inherit
    sentry_sdk.get_global_scope().set_tag("component", component)
    log.info("Error tracking on (%s, %s)", component, settings.sentry_environment)
    return True


def browser_config(settings: Settings) -> dict[str, str | float] | None:
    """For /api/meta: what the site needs to start its own error tracking, or None (off). A DSN
    is meant to be public: it can send events, not read them."""
    dsn = settings.sentry_browser_dsn or settings.sentry_dsn
    if not dsn:
        return None
    return {
        "dsn": dsn,
        "environment": settings.sentry_environment,
        "release": settings.app_version,
        "traces_sample_rate": settings.sentry_traces_sample_rate,
    }


def ingest_url(dsn: str) -> str | None:
    """https://{key}@{host}/{project} -> Sentry's envelope endpoint for that project."""
    from sentry_sdk.utils import Dsn

    try:
        parsed = Dsn(dsn)
    except Exception:
        return None
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}api/{parsed.project_id}/envelope/"


router = APIRouter()


@router.post("/api/errors", include_in_schema=False)
async def tunnel(request: Request) -> Response:
    """Forwards the site's error envelope to Sentry, if it's for our browser DSN."""
    settings: Settings = request.app.state.settings
    allowed = settings.sentry_browser_dsn or settings.sentry_dsn
    if not allowed:
        return Response(status_code=404)
    from app.access import KEY, AccessStore, client_of

    access: AccessStore = request.app.state.access
    ip, _ = client_of(request)
    counter = f"{KEY}errors:ip:{ip}"
    count = await access.redis.incr(counter)
    if count == 1:
        await access.redis.expire(counter, 3600)
    if count > PER_CLIENT_PER_HOUR:
        return Response(status_code=429)
    body = await request.body()
    if len(body) > ENVELOPE_LIMIT:
        return Response(status_code=413)
    try:
        header = json.loads(body.split(b"\n", 1)[0])
    except ValueError:
        return Response(status_code=400)
    if not isinstance(header, dict) or header.get("dsn") != allowed or not (url := ingest_url(allowed)):
        return Response(status_code=400)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            sent = await client.post(url, content=body, headers={"Content-Type": "application/x-sentry-envelope"})
    except httpx.HTTPError:
        return Response(status_code=502)
    return Response(status_code=sent.status_code if sent.status_code < 500 else 502)
