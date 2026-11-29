"""Plan requests from the pricing page.

Billing isn't connected yet, so choosing a plan records a request: who, which plan, monthly
or annual, and a note. The admin panel lists them. Keys (under `compete:access:`):

  plan_requests             List of PlanRequest JSON, newest first, capped at REQUEST_LIMIT
  plan_requests:ip:{ip}     Requests from one client this hour (rate limit)
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.access import KEY, AccessStore, account_key, client_of, identity_of, session_of

PlanId = Literal["starter", "pro", "team", "enterprise"]
Billing = Literal["monthly", "annual"]

REQUEST_LIMIT = 1000
REQUESTS_PER_IP_PER_HOUR = 5
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

router = APIRouter()


class NewPlanRequest(BaseModel):
    plan: PlanId
    billing: Billing = "monthly"
    email: str = Field(max_length=254)
    name: str | None = Field(default=None, max_length=120)
    company: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        value = value.strip()
        if not EMAIL.match(value):
            raise ValueError("Enter a valid email address.")
        return value.lower()

    @field_validator("name", "company", "note")
    @classmethod
    def _tidy(cls, value: str | None) -> str | None:
        value = " ".join(value.split()) if value else None
        return value or None


class PlanRequest(NewPlanRequest):
    id: str
    created_at: datetime
    account: str | None  # "google:<sub>", "email:<id>" or "guest" when they were signed in
    ip: str


@router.post("/api/plan-requests", status_code=201, responses={422: {}, 429: {}})
async def request_plan(body: NewPlanRequest, request: Request) -> PlanRequest:
    """Open to anyone (the pricing page is public), rate-limited per client."""
    access: AccessStore = request.app.state.access
    ip, _ = client_of(request)
    hour = f"{KEY}plan_requests:ip:{ip}"
    count = await access.redis.incr(hour)
    if count == 1:
        await access.redis.expire(hour, 3600)
    if count > REQUESTS_PER_IP_PER_HOUR:
        raise HTTPException(429, "Too many plan requests from this network. Try again in an hour.")

    session = session_of(request)
    saved = PlanRequest(
        **body.model_dump(),
        id=uuid.uuid4().hex[:12],
        created_at=datetime.now(UTC),
        account=account_key(session, identity_of(request)) if session else None,
        ip=ip,
    )
    pipe = access.redis.pipeline()
    pipe.lpush(f"{KEY}plan_requests", saved.model_dump_json())
    pipe.ltrim(f"{KEY}plan_requests", 0, REQUEST_LIMIT - 1)
    await pipe.execute()
    return saved


@router.get("/api/admin/plan-requests")
async def list_plan_requests(request: Request) -> list[PlanRequest]:
    """Admin only (the gate checks): newest first."""
    access: AccessStore = request.app.state.access
    raw: list[str] = await access.redis.lrange(f"{KEY}plan_requests", 0, REQUEST_LIMIT - 1)  # type: ignore[misc]
    return [PlanRequest.model_validate_json(item) for item in raw]
