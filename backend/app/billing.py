"""Plans: what each account may do, what it has used this month, and its subscription.

    starter     free: STARTER_REPORTS a month, the report history, PDFs
    pro         paid (Stripe, app/stripe_billing.py): PRO_REPORTS a month, the public API,
                monthly watches with "what changed" emails (app/watches.py)
    team        set by the admin for a deal: TEAM_REPORTS a month, the rest as Pro
    enterprise  set by the admin: no monthly limit
    guest       everyone who continued as a guest shares one account, and one allowance
                (GUEST_REPORTS_PER_MONTH); no API, no watches
    admin       no limits

A report counts when a new run is queued for the account (a cached report is free), in the
calendar month (UTC) it was asked for, and is refunded if the run fails. The per-client and
daily limits (Store.check_and_count) still apply on top, as a cost backstop.

Keys (under `compete:access:`):
  billing:{account}           Hash: plan, status, source (stripe|admin), customer, subscription,
                              period_end (unix), updated_at
  stripe_customer:{customer}  -> account (the webhook finds the account by its customer id)
  usage:{account}:{YYYY-MM}   Reports counted that month (expires after ~2 months)
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.access import KEY, AccessStore, account_key, identity_of, session_of
from app.config import Settings

PlanId = Literal["starter", "pro", "team", "enterprise", "guest", "admin"]
PAID_STATUSES = {"active", "trialing", "past_due"}  # past_due: Stripe is retrying the card
USAGE_TTL_SECONDS = 70 * 86400


@dataclass(frozen=True)
class Limits:
    reports: int | None  # a month; None = no limit
    api: bool
    watches: int


def limits_for(plan: PlanId, settings: Settings) -> Limits:
    return {
        "starter": Limits(settings.starter_reports_per_month, api=False, watches=0),
        "pro": Limits(settings.pro_reports_per_month, api=True, watches=5),
        "team": Limits(settings.team_reports_per_month, api=True, watches=25),
        "enterprise": Limits(None, api=True, watches=100),
        "guest": Limits(settings.guest_reports_per_month, api=False, watches=0),
        "admin": Limits(None, api=True, watches=100),
    }[plan]


def this_month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class PlanState(BaseModel):
    plan: PlanId
    status: str | None = None  # Stripe's subscription status, when there is one
    source: Literal["stripe", "admin"] | None = None
    period_end: int | None = None  # unix time the paid period ends (renews or lapses)
    has_customer: bool = False


class BillingStore:
    def __init__(self, access: AccessStore) -> None:
        self.access = access
        self.redis = access.redis
        self.settings = access.settings

    # ------------------------------------------------------------- plans
    async def state(self, account: str) -> PlanState:
        if account == "admin":
            return PlanState(plan="admin")
        if account == "guest":
            return PlanState(plan="guest")
        record: dict[str, str] = await self.redis.hgetall(f"{KEY}billing:{account}")  # type: ignore[misc]
        plan = record.get("plan", "starter")
        status = record.get("status")
        source = record.get("source")
        paid = plan in ("pro", "team", "enterprise") and (source == "admin" or status in PAID_STATUSES)
        return PlanState(
            plan=plan if paid else "starter",
            status=status,
            source=source if source in ("stripe", "admin") else None,
            period_end=int(record["period_end"]) if record.get("period_end") else None,
            has_customer=bool(record.get("customer")),
        )

    async def limits(self, account: str) -> Limits:
        return limits_for((await self.state(account)).plan, self.settings)

    async def set_plan(self, account: str, **fields: str | int | None) -> None:
        values = {k: str(v) for k, v in fields.items() if v is not None}
        values["updated_at"] = datetime.now(UTC).isoformat()
        pipe = self.redis.pipeline()
        pipe.hset(f"{KEY}billing:{account}", mapping=values)
        for k in [k for k, v in fields.items() if v is None]:
            pipe.hdel(f"{KEY}billing:{account}", k)
        await pipe.execute()

    async def link_customer(self, account: str, customer: str) -> None:
        await self.redis.set(f"{KEY}stripe_customer:{customer}", account)
        await self.set_plan(account, customer=customer)

    async def account_of_customer(self, customer: str) -> str | None:
        account: str | None = await self.redis.get(f"{KEY}stripe_customer:{customer}")
        return account

    async def customer_of(self, account: str) -> str | None:
        customer: str | None = await self.redis.hget(f"{KEY}billing:{account}", "customer")  # type: ignore[misc]
        return customer

    async def subscription_of(self, account: str) -> str | None:
        sub: str | None = await self.redis.hget(f"{KEY}billing:{account}", "subscription")  # type: ignore[misc]
        return sub

    # ------------------------------------------------------------- usage
    def _usage_key(self, account: str, month: str) -> str:
        return f"{KEY}usage:{account}:{month}"

    async def used(self, account: str, month: str | None = None) -> int:
        return int(await self.redis.get(self._usage_key(account, month or this_month())) or 0)

    async def charge(self, account: str) -> tuple[bool, str, Limits]:
        """Counts one new report against the account's monthly allowance. Returns (allowed,
        the month it was counted in, the limits); refused requests aren't counted."""
        limits, month = await self.limits(account), this_month()
        key = self._usage_key(account, month)
        pipe = self.redis.pipeline()
        pipe.incr(key)
        pipe.expire(key, USAGE_TTL_SECONDS, nx=True)
        count, _ = await pipe.execute()
        if limits.reports is not None and int(count) > limits.reports:
            await self.redis.decr(key)
            return False, month, limits
        return True, month, limits

    async def refund(self, account: str, month: str) -> None:
        """A run that failed doesn't count."""
        key = self._usage_key(account, month)
        if int(await self.redis.get(key) or 0) > 0:
            await self.redis.decr(key)


def billing_of(request: Request) -> BillingStore:
    return BillingStore(request.app.state.access)


def own_account(request: Request) -> str | None:
    """The account a request acts for: Google, email, guest or admin; None in an open app."""
    session = session_of(request)
    if session is not None and session.role == "admin":
        return "admin"
    return account_key(session, identity_of(request))


def quota_message(plan: PlanId, limits: Limits) -> str:
    if plan == "guest":
        return (
            f"Guests share {limits.reports} new reports a month, and they're used up. Sign in with Google or "
            "email for your own, or open any report that's already been made."
        )
    if plan == "starter":
        return (
            f"You've used your {limits.reports} free reports this month. Upgrade to Pro for "
            "more, or open any report that's already been made."
        )
    return f"You've used your {limits.reports} reports this month. They reset on the 1st (UTC)."


# ------------------------------------------------------------------ routes
router = APIRouter()


class AccountUsage(BaseModel):
    month: str
    used: int
    limit: int | None  # None = no limit


class AccountInfo(BaseModel):
    account: str | None
    kind: Literal["google", "email", "guest", "admin", "open"]
    plan: PlanState
    usage: AccountUsage
    api: bool
    watches: int
    billing_enabled: bool


@router.get("/api/account")
async def my_account(request: Request) -> AccountInfo:
    account = own_account(request)
    settings: Settings = request.app.state.settings
    if account is None:  # an app without access codes: nothing is limited
        return AccountInfo(
            account=None,
            kind="open",
            plan=PlanState(plan="admin"),
            usage=AccountUsage(month=this_month(), used=0, limit=None),
            api=True,
            watches=0,
            billing_enabled=False,
        )
    billing = billing_of(request)
    state = await billing.state(account)
    limits = limits_for(state.plan, settings)
    kind = account.partition(":")[0] if ":" in account else account
    return AccountInfo(
        account=account,
        kind=kind,
        plan=state,
        usage=AccountUsage(month=this_month(), used=await billing.used(account), limit=limits.reports),
        api=limits.api,
        watches=limits.watches,
        billing_enabled=settings.billing_enabled,
    )


class AdminPlan(BaseModel):
    plan: Literal["starter", "pro", "team", "enterprise"]


@router.put("/api/admin/accounts/{account}/plan", status_code=204, responses={422: {}})
async def set_account_plan(account: str, body: AdminPlan, request: Request) -> None:
    """Admin only (the gate checks): give an account a plan by hand, e.g. for a Team deal.
    Starter removes a hand-set plan; a Stripe subscription isn't touched."""
    if not account.startswith(("google:", "email:")):
        raise HTTPException(422, "Plans are for Google and email accounts.")
    billing = billing_of(request)
    if body.plan == "starter":
        current = await billing.state(account)
        if current.source == "admin":
            await billing.set_plan(account, plan="starter", source=None, status=None)
        return
    await billing.set_plan(account, plan=body.plan, source="admin", status="active")
