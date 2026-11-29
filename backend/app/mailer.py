"""Sending email: account confirmation and password-reset codes (app/accounts.py), and
finished reports as PDFs (app/report_email.py).

Goes through Resend's HTTPS API (https://resend.com/docs/api-reference/emails/send-email)
when RESEND_API_KEY and EMAIL_FROM are set. The recipient travels as JSON, never in a
header line, so an address can't inject headers.
"""

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import Settings

RESEND_URL = "https://api.resend.com/emails"


class MailError(Exception):
    pass


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes


class Mailer(Protocol):
    async def send(
        self, to: str, subject: str, text: str, html: str, attachments: Sequence[Attachment] = ()
    ) -> None: ...


class ResendMailer:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        assert settings.resend_api_key and settings.email_from
        self._key = settings.resend_api_key.get_secret_value()
        self._sender = settings.email_from
        self._http = http

    async def send(self, to: str, subject: str, text: str, html: str, attachments: Sequence[Attachment] = ()) -> None:
        body: dict[str, object] = {"from": self._sender, "to": [to], "subject": subject, "text": text, "html": html}
        if attachments:
            body["attachments"] = [
                {"filename": a.filename, "content": base64.b64encode(a.content).decode()} for a in attachments
            ]
        headers = {"Authorization": f"Bearer {self._key}"}
        try:
            if self._http is not None:
                response = await self._http.post(RESEND_URL, json=body, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=30) as http:
                    response = await http.post(RESEND_URL, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise MailError(type(exc).__name__) from exc
        if response.status_code >= 300:
            raise MailError(f"Resend answered {response.status_code}")
