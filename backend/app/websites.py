"""A company's official website, as the way to name the company a report is about.

A name is ambiguous ("Delta": the airline or the faucets?); a website isn't. People paste
all sorts ("https://www.NVIDIA.com/en-us/", "nvidia.com", "nvidia.com."), so this reduces
it to the host, lowercased, without "www.": "nvidia.com". The pipeline then reads the site
through the search service (app/pipeline/graph.py) to see whose it is; the server itself
never fetches it.
"""

import ipaddress
import re
from urllib.parse import urlsplit

MAX_LENGTH = 253
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_TLD = re.compile(r"^([a-z]{2,63}|xn--[a-z0-9-]{1,59})$")

INVALID = "Enter the company's website, like nvidia.com."


def normalize_website(value: str) -> str:
    """The website's host ("nvidia.com"), or ValueError with a message for the person."""
    text = value.strip()
    if not text or any(c.isspace() for c in text) or len(text) > 2000:
        raise ValueError(INVALID)
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError as exc:
        raise ValueError(INVALID) from exc
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        raise ValueError(INVALID)
    host = host.rstrip(".").removeprefix("www.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("Enter the company's website address, not an IP address.")
    try:
        host = host.encode("idna").decode("ascii")  # "münchen.de" -> "xn--mnchen-3ya.de"
    except UnicodeError as exc:
        raise ValueError(INVALID) from exc
    labels = host.split(".")
    if (
        len(host) > MAX_LENGTH
        or len(labels) < 2
        or not all(_LABEL.match(label) for label in labels)
        or not _TLD.match(labels[-1])
    ):
        raise ValueError(INVALID)
    return host
