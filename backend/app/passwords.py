"""Passwords: hashing, and the rules a new password must meet.

Hashing is Argon2id with OWASP's recommended minimum (19 MiB, 2 passes, 1 lane), which
takes ~20 ms and fits the api container's memory: at most HASH_CONCURRENCY hashes run at
once, in worker threads so the event loop keeps serving. Passwords are NFKC-normalized
first, so the same password typed on different keyboards matches (NIST SP 800-63B).

New passwords (NIST SP 800-63B, 3.1.1.2): at least MIN_LENGTH characters, at most
MAX_LENGTH, not the email address, at least one special character (not a letter, digit or
space), and not one known from a data breach. The breach
check uses Have I Been Pwned's k-anonymity range API: only the first 5 characters of the
password's SHA-1 leave the server, with padding so the answer's size reveals nothing.
If that service is down the check is skipped rather than blocking sign-ups.
"""

import hashlib
import unicodedata
from typing import Protocol

import anyio
import httpx
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 8
MAX_LENGTH = 128
SPECIAL_NEEDED = "Include at least 1 special character, like ! # or ?."
HASH_CONCURRENCY = 2
HIBP_URL = "https://api.pwnedpasswords.com/range/"

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
_limiter = anyio.CapacityLimiter(HASH_CONCURRENCY)


def normalize(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


async def hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(_hasher.hash, normalize(password), limiter=_limiter)


def _verify(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, normalize(password))
    except (VerificationError, InvalidHashError):
        return False


# Checked against when there's no account, so a wrong address takes as long as a wrong
# password and timing doesn't reveal who has an account.
_DUMMY_HASH = _hasher.hash("not a real password: equalizes timing")


async def verify_password(stored: str | None, password: str) -> bool:
    ok = await anyio.to_thread.run_sync(_verify, stored or _DUMMY_HASH, password, limiter=_limiter)
    return ok and stored is not None


def needs_rehash(stored: str) -> bool:
    """True when the hash was made with older settings and should be redone at sign-in."""
    try:
        return _hasher.check_needs_rehash(stored)
    except InvalidHashError:
        return True


def problem_with(password: str, email: str) -> str | None:
    """Why a new password isn't allowed (the quick, local checks), or None."""
    value = normalize(password)
    if len(value) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(value) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if not value.strip():
        return "The password can't be only spaces."
    lowered = value.strip().lower()
    if lowered in (email.lower(), email.lower().partition("@")[0]):
        return "Don't use your email address as your password."
    if len(set(value)) < 3:
        return "That password is too easy to guess. Try a few unrelated words."
    if not any(is_special(ch) for ch in value):
        return SPECIAL_NEEDED
    return None


def is_special(ch: str) -> bool:
    """A character that isn't a letter, a digit or a space: punctuation or a symbol, e.g. ! # ? _."""
    return not ch.isalnum() and not ch.isspace()


class BreachChecker(Protocol):
    async def times_seen(self, password: str) -> int | None:
        """How often the password appears in known breaches; None if that can't be checked now."""
        ...


class HibpChecker:
    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        self._http = http

    async def times_seen(self, password: str) -> int | None:
        digest = hashlib.sha1(normalize(password).encode(), usedforsecurity=False).hexdigest().upper()
        prefix, suffix = digest[:5], digest[5:]
        headers = {"Add-Padding": "true", "User-Agent": "compete-password-check"}
        try:
            if self._http is not None:
                response = await self._http.get(HIBP_URL + prefix, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=3) as http:
                    response = await http.get(HIBP_URL + prefix, headers=headers)
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        for line in response.text.splitlines():
            candidate, _, count = line.strip().partition(":")
            if candidate == suffix:
                try:
                    return int(count)
                except ValueError:
                    return None
        return 0
