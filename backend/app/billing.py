"""Plans: what each account may do, what it has used this month, and its subscription.

    starter     free: STARTER_REPORTS_TOTAL new reports for the life of the account (not a
                month), the target and 2 rivals of each report (app/free_tier.py), PDFs
    pro         paid (Stripe, app/stripe_billing.py): PRO_REPORTS a month, the public API,
                monthly watches with "what changed" emails (app/watches.py)
    team        set by the admin for a deal: TEAM_REPORTS a month, the rest as Pro
    enterprise  set by the admin: no monthly limit

A report counts when a new run is queued for the account (a cached report is free), in the
calendar month (UTC) it was asked for, or, on Starter, against the account's lifetime total; it
is refunded if the run fails. Upgrading switches to the paid plan's monthly allowance; a Starter
account that comes back from a paid plan has what was left of its free reports. The per-client and
daily limits (Store.check_and_count) still apply on top, as a cost backstop.

Keys (under `compete:access:`):
  billing:{account}           Hash: plan, status, source (stripe|admin), customer, subscription,
                              period_end (unix), updated_at; admin_plan: a plan the admin gave
                              the account, which wins over Stripe's (Stripe's events never touch it)
  stripe_customer:{customer}  -> account (the webhook finds the account by its customer id)
  usage:{account}:{YYYY-MM}   Reports counted that month on a paid plan (expires after ~2 months)
  usage:{account}:total       Reports counted on Starter, ever (never expires)
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.access import KEY, AccessStore, account_of
from app.config import Settings

PlanId = Literal["starter", "pro", "team", "enterprise"]
PAID_STATUSES = {"active", "trialing", "past_due"}  # past_due: Stripe is retrying the card
ENDED_STATUSES = {"canceled", "incomplete_expired"}  # a subscription that bills nothing any more
PAID_PLANS = ("pro", "team", "enterprise")
USAGE_TTL_SECONDS = 70 * 86400


TOTAL = "total"  # the period Starter's reports count in: the account's lifetime


@dataclass(frozen=True)
class Limits:
    reports: int | None  # a month (in total on Starter); None = no limit
    api: bool
    watches: int
    lifetime: bool = False  # `reports` is for the life of the account, not a month

    @property
    def period(self) -> str:
        """Where a report counts: TOTAL, or this month ("2026-11")."""
        return TOTAL if self.lifetime else this_month()


def limits_for(plan: PlanId, settings: Settings) -> Limits:
    return {
        "starter": Limits(settings.starter_reports_total, api=False, watches=0, lifetime=True),
        "pro": Limits(settings.pro_reports_per_month, api=True, watches=5),
        "team": Limits(settings.team_reports_per_month, api=True, watches=25),
        "enterprise": Limits(None, api=True, watches=100),
    }[plan]


def this_month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class PlanState(BaseModel):
    plan: PlanId
    status: str | None = None  # Stripe's subscription status, when there is one
    source: Literal["stripe", "admin"] | None = None
    period_end: int | None = None  # unix time the paid period ends (renews or lapses)
    has_customer: bool = False
    subscribed: bool = False  # a live Stripe subscription (billing, even if the admin set the plan)


class BillingStore:
    def __init__(self, access: AccessStore) -> None:
        self.access = access
        self.redis = access.redis
        self.settings = access.settings

    # ------------------------------------------------------------- plans
    async def state(self, account: str) -> PlanState:
        record: dict[str, str] = await self.redis.hgetall(f"{KEY}billing:{account}")  # type: ignore[misc]
        plan = record.get("plan", "starter")
        status = record.get("status")
        source = record.get("source")
        subscribed = source == "stripe" and bool(record.get("subscription")) and status not in (None, *ENDED_STATUSES)
        common = {
            "status": status,
            "period_end": int(record["period_end"]) if record.get("period_end") else None,
            "has_customer": bool(record.get("customer")),
            "subscribed": subscribed,
        }
        admin_plan = record.get("admin_plan")
        if admin_plan in PAID_PLANS:  # the admin's choice wins over Stripe's
            return PlanState(plan=admin_plan, source="admin", **common)
        paid = plan in PAID_PLANS and (source == "admin" or status in PAID_STATUSES)
        return PlanState(
            plan=plan if paid else "starter",
            source=source if source in ("stripe", "admin") else None,
            **common,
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

    async def used(self, account: str, period: str | None = None) -> int:
        """Reports counted in `period` (TOTAL, or a month; default: this month)."""
        return int(await self.redis.get(self._usage_key(account, period or this_month())) or 0)

    async def charge(self, account: str) -> tuple[bool, str, Limits]:
        """Counts one new report against the account's allowance. Returns (allowed, the period
        it was counted in: a month or TOTAL, the limits); refused requests aren't counted."""
        limits = await self.limits(account)
        month = limits.period
        key = self._usage_key(account, month)
        pipe = self.redis.pipeline()
        pipe.incr(key)
        if month != TOTAL:  # Starter's count is kept for good
            pipe.expire(key, USAGE_TTL_SECONDS, nx=True)
        count = (await pipe.execute())[0]
        if limits.reports is not None and int(count) > limits.reports:
            await self.redis.decr(key)
            return False, month, limits
        return True, month, limits

    async def refund(self, account: str, month: str) -> None:
        """A run that failed doesn't count (`month`: the period charge() returned)."""
        key = self._usage_key(account, month)
        if int(await self.redis.get(key) or 0) > 0:
            await self.redis.decr(key)


def billing_of(request: Request) -> BillingStore:
    return BillingStore(request.app.state.access)


def own_account(request: Request) -> str | None:
    """The account a request acts for ("google:<sub>" or "email:<id>"); None if not signed in
    (or in an open app)."""
    return account_of(request)


def quota_message(plan: PlanId, limits: Limits) -> str:
    if plan == "starter":
        return (
            f"You've used your {limits.reports} free reports. Upgrade to Pro for 30 new reports a "
            "month, or open any report that's already been made."
        )
    return f"You've used your {limits.reports} reports this month. They reset on the 1st (UTC)."


# ------------------------------------------------------------------ routes
router = APIRouter()


class AccountUsage(BaseModel):
    month: str
    used: int
    limit: int | None  # None = no limit
    period: Literal["month", "total"] = "month"  # total: Starter's reports, for the life of the account


class AccountInfo(BaseModel):
    account: str | None
    kind: Literal["google", "email", "open"]
    plan: PlanState
    usage: AccountUsage
    api: bool
    watches: int
    billing_enabled: bool


@router.get("/api/account")
async def my_account(request: Request) -> AccountInfo:
    account = own_account(request)
    settings: Settings = request.app.state.settings
    if account is None:  # an open app (no accounts set up): nothing is limited
        return AccountInfo(
            account=None,
            kind="open",
            plan=PlanState(plan="enterprise"),
            usage=AccountUsage(month=this_month(), used=0, limit=None),
            api=True,
            watches=0,
            billing_enabled=False,
        )
    billing = billing_of(request)
    state = await billing.state(account)
    limits = limits_for(state.plan, settings)
    return AccountInfo(
        account=account,
        kind="email" if account.startswith("email:") else "google",
        plan=state,
        usage=AccountUsage(
            month=this_month(),
            used=await billing.used(account, limits.period),
            limit=limits.reports,
            period="total" if limits.lifetime else "month",
        ),
        api=limits.api,
        watches=limits.watches,
        billing_enabled=settings.billing_enabled,
    )


class AdminPlan(BaseModel):
    plan: Literal["starter", "pro", "team", "enterprise"]


@router.put("/api/admin/accounts/{account}/plan", status_code=204, responses={422: {}})
async def set_account_plan(account: str, body: AdminPlan, request: Request) -> None:
    """Admin only (the gate checks): give an account a plan by hand, e.g. for a Team deal, or
    your own account. It wins over a Stripe subscription, which goes on billing as before
    (cancel that in Stripe). Starter removes the hand-set plan: the account is back on what
    Stripe says, or Starter."""
    if not account.startswith(("google:", "email:")):
        raise HTTPException(422, "Plans are for Google and email accounts.")
    billing = billing_of(request)
    if body.plan != "starter":
        await billing.set_plan(account, admin_plan=body.plan)
        return
    await billing.set_plan(account, admin_plan=None)
    record: dict[str, str] = await billing.redis.hgetall(f"{KEY}billing:{account}")  # type: ignore[misc]
    if record.get("source") == "admin":  # a plan set by hand before admin_plan existed
        await billing.set_plan(account, plan="starter", source=None, status=None)
