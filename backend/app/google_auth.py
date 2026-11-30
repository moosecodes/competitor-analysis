"""Sign in with Google, offered after the access code (see app/access.py).

Without a code session, only a Google account that has signed in before (with a code) may
log in: it gets a "member" session. Anyone else lands on /login?google=unknown.

OpenID Connect authorization-code flow with PKCE:

  GET /api/access/google?next=/r/nvidia
      -> 302 to Google, after storing state, nonce and the PKCE verifier in Redis for
         10 minutes and the state in a cookie (so the callback must come from this browser)
  GET /api/access/google/callback?code=…&state=…
      -> swaps the code for an ID token, checks it, saves the person and sets the visitor
         cookie, then 302 back to `next`. Errors land on /?google=cancelled|error.

The ID token comes straight from Google's token endpoint over TLS, authenticated with the
client secret, so its signature needn't be checked (OpenID Connect Core 3.1.3.7); its
issuer, audience, expiry and nonce still are. Only the name and email address are kept.
"""

import base64
import hashlib
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.access import COOKIE, KEY, VISITOR_COOKIE, AccessStore, session_of, set_cookie
from app.config import Settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
STATE_COOKIE = "compete_oauth"
CALLBACK_PATH = "/api/access/google/callback"
STATE_SECONDS = 600

router = APIRouter()


class GoogleError(Exception):
    pass


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _safe_next(value: str | None) -> str:
    """Only paths on this site: no "//evil.example" or "/\\evil.example"."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")) or len(value) > 500:
        return "/"
    return value


def _redirect_uri(request: Request, settings: Settings) -> str:
    base = settings.public_url or str(request.base_url)
    return base.rstrip("/") + CALLBACK_PATH


async def exchange_code(settings: Settings, code: str, verifier: str, redirect_uri: str) -> dict[str, Any]:
    """Swaps an authorization code for the ID token's claims. Replaced in tests."""
    assert settings.google_client_id and settings.google_client_secret
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
    if response.status_code != 200:
        raise GoogleError(f"token endpoint answered {response.status_code}")
    id_token = response.json().get("id_token", "")
    try:
        payload = id_token.split(".")[1]
        claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as exc:
        raise GoogleError("unreadable ID token") from exc
    return claims


def check_claims(claims: dict[str, Any], settings: Settings, nonce: str) -> tuple[str, str, str]:
    """(sub, email, name) from valid claims; raises GoogleError otherwise."""
    if claims.get("iss") not in ISSUERS:
        raise GoogleError("wrong issuer")
    if claims.get("aud") != settings.google_client_id:
        raise GoogleError("wrong audience")
    if not isinstance(claims.get("exp"), int | float) or claims["exp"] < time.time():
        raise GoogleError("expired")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise GoogleError("wrong nonce")
    if not claims.get("sub") or not claims.get("email") or claims.get("email_verified") is not True:
        raise GoogleError("no verified email")
    return str(claims["sub"]), str(claims["email"])[:200], str(claims.get("name") or "")[:200]


def _back(path: str) -> RedirectResponse:
    response = RedirectResponse(path, status_code=302)
    response.delete_cookie(STATE_COOKIE, path="/api/access/google", secure=True, httponly=True, samesite="lax")
    return response


@router.get("/api/access/google")
async def google_start(request: Request, next: str | None = None) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    access: AccessStore = request.app.state.access
    if not settings.google_enabled:
        return _back("/?google=error")
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    pending = {"nonce": nonce, "verifier": verifier, "next": _safe_next(next)}
    await access.redis.set(f"{KEY}oauth:{state}", json.dumps(pending), ex=STATE_SECONDS)
    query = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": _redirect_uri(request, settings),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    response = RedirectResponse(f"{AUTHORIZE_URL}?{query}", status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/api/access/google",
    )
    return response


@router.get(CALLBACK_PATH)
async def google_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    access: AccessStore = request.app.state.access
    session = session_of(request)
    if not settings.google_enabled:
        return _back("/?google=error")
    expected = request.cookies.get(STATE_COOKIE, "")
    if not state or not expected or not secrets.compare_digest(state, expected):
        return _back("/?google=error")
    raw = await access.redis.getdel(f"{KEY}oauth:{state}")
    if raw is None:
        return _back("/?google=error")
    pending = json.loads(raw)
    if error or not code:
        return _back("/?google=cancelled" if error == "access_denied" else "/?google=error")
    try:
        claims = await exchange_code(settings, code, pending["verifier"], _redirect_uri(request, settings))
        sub, email, name = check_claims(claims, settings, pending["nonce"])
    except (GoogleError, httpx.HTTPError):
        return _back("/?google=error")
    member = session is None and access.required
    if member and not await access.has_person(sub):
        return _back("/login?google=unknown")  # signing up needs an access code
    identity = await access.save_person(sub, email, name)
    response = _back(pending["next"])
    if member:
        session = access.member_session(identity)
        set_cookie(response, request, COOKIE, await access.cookie_for(session))
    await access.track("google", request, session, identity=identity)
    set_cookie(response, request, VISITOR_COOKIE, await access.identity_cookie(identity))
    return response
