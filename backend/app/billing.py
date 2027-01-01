"""Plans: what each account may do, the credits it has used, and its subscription.

Plans give credits, which everything that costs something is paid in:

    REPORT_CREDITS (100)   a report: a new run (refunded if it fails), adding a report someone
                           else already made (app/reports.py, app/briefing.py: it's then the
                           account's; not one it or its team has, nor a featured sample), or a
                           watch's run (app/watches.py). Free on a paid plan: a rival's report,
                           for whoever created the report it's a rival in (app/rival_reports.py)
    ARTICLE_CREDITS (10)   reading an AI-written article for the first time (app/articles.py);
                           a featured sample's is free

    starter     free: STARTER_CREDITS_TOTAL for the life of the account (not a month), the
                target and 2 rivals of each report (app/free_tier.py), PDFs
    pro         paid (Stripe, app/stripe_billing.py): PRO_CREDITS a month, the public API,
                monthly watches with "what changed" emails (app/watches.py)
    executive   by request ($249/month; the admin sets it until it has a Stripe price): for one
                executive, EXECUTIVE_CREDITS a month, up to 8 chosen rivals, the Monday brief
                (app/brief.py) and the board deck (app/board_deck.py)
    team        set by the admin for a deal: TEAM_CREDITS a month for the whole team, the
                rest as Pro, and up to TEAM_SEATS people (app/teams.py)
    enterprise  set by the admin: no monthly limit, ENTERPRISE_SEATS people

A team's members are on its owner's plan while the owner's own plan is Team or Enterprise,
and what they spend comes out of the owner's credits (`payer`).

Custom terms (an Enterprise agreement, say): the admin can override any account's monthly
credits, seats, watches and rivals per report (PUT /api/admin/accounts/{account}/terms). They
apply on top of the plan, to the account and, for a team's owner, to the whole team.

Credits are counted in the calendar month (UTC) they're spent, or, on Starter, against the
account's lifetime total; a charge that would go past the allowance is refused and not counted.
Upgrading switches to the paid plan's monthly credits; a Starter account that comes back from a
paid plan has what was left of its free ones. The per-client and daily limits on new reports
(Store.check_and_count) still apply on top, as a cost backstop.

Before credits, usage was counted in reports: `migrate_to_credits` converts what's stored (each
report is REPORT_CREDITS) once, at start.

Keys (under `compete:access:`):
  billing:{account}           Hash: plan, status, source (stripe|admin), customer, subscription,
                              period_end (unix), updated_at; admin_plan: a plan the admin gave
                              the account, which wins over Stripe's (Stripe's events never touch it)
  stripe_customer:{customer}  -> account (the webhook finds the account by its customer id)
  usage:{account}:{YYYY-MM}   Credits spent that month on a paid plan (expires after ~2 months)
  usage:{account}:total       Credits spent on Starter, ever (never expires)
  credits:migrated            set once usage and custom terms are in credits (migrate_to_credits)
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from redis.exceptions import WatchError

from app.access import ADMIN_ONLY, KEY, AccessStore, account_of
from app.config import Settings, get_settings

PlanId = Literal["starter", "pro", "executive", "team", "enterprise"]
PAID_STATUSES = {"active", "trialing", "past_due"}  # past_due: Stripe is retrying the card
ENDED_STATUSES = {"canceled", "incomplete_expired"}  # a subscription that bills nothing any more
PAID_PLANS = ("pro", "executive", "team", "enterprise")
# What's made for an executive (app/brief.py, app/board_deck.py): the Monday brief and the board deck
EXECUTIVE_PLANS = ("executive", "team", "enterprise")
USAGE_TTL_SECONDS = 70 * 86400


TOTAL = "total"  # the period Starter's credits count in: the account's lifetime
REPORT_CREDITS = 100  # a report: a new run, adding one already made, or a watch's run
ARTICLE_CREDITS = 10  # reading an AI-written article (app/articles.py) for the first time
MAX_CHOSEN_RIVALS = 8  # the most competitors any report compares (Enterprise, or custom terms)
UNLIMITED = "unlimited"  # custom terms: no monthly credit limit


@dataclass(frozen=True)
class Limits:
    credits: int | None  # a month (in total on Starter); None = no limit
    api: bool
    watches: int
    lifetime: bool = False  # `credits` are for the life of the account, not a month
    seats: int = 1  # people on the account (a team's, the owner included)
    rivals: int = 4  # competitors a person may choose for one report
    team_admins: bool = False  # a team's owner may make members admins (app/teams.py)
    tracked: int = 0  # companies tracked for signals (app/signals/api.py), the team's together
    per_hour: int | None = None  # new reports one client may start an hour; None: REPORTS_PER_IP_PER_HOUR

    @property
    def period(self) -> str:
        """Where credits count: TOTAL, or this month ("2026-11")."""
        return TOTAL if self.lifetime else this_month()


def limits_for(plan: PlanId, settings: Settings) -> Limits:
    return {
        "starter": Limits(settings.starter_credits_total, api=False, watches=0, lifetime=True, rivals=2),
        "pro": Limits(settings.pro_credits_per_month, api=True, watches=5, tracked=settings.pro_tracked),
        "executive": Limits(
            settings.executive_credits_per_month,
            api=True,
            watches=25,
            rivals=MAX_CHOSEN_RIVALS,
            tracked=settings.team_tracked,
            per_hour=settings.team_reports_per_hour,
        ),
        "team": Limits(
            settings.team_credits_per_month,
            api=True,
            watches=25,
            seats=settings.team_seats,
            tracked=settings.team_tracked,
            per_hour=settings.team_reports_per_hour,
        ),
        "enterprise": Limits(
            None,
            api=True,
            watches=100,
            seats=settings.enterprise_seats,
            rivals=MAX_CHOSEN_RIVALS,
            team_admins=True,
            tracked=settings.enterprise_tracked,
            per_hour=settings.team_reports_per_hour,
        ),
    }[plan]


def this_month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class PlanState(BaseModel):
    plan: PlanId
    status: str | None = None  # Stripe's subscription status, when there is one
    source: Literal["stripe", "admin", "team"] | None = None  # team: the plan of the team they're in
    period_end: int | None = None  # unix time the paid period ends (renews or lapses)
    has_customer: bool = False
    subscribed: bool = False  # a live Stripe subscription (billing, even if the admin set the plan)


class BillingStore:
    def __init__(self, access: AccessStore) -> None:
        self.access = access
        self.redis = access.redis
        self.settings = access.settings

    # ------------------------------------------------------------- plans
    async def team_owner(self, account: str) -> str | None:
        """The owner of the team this account is a member of, while that team is on Team or
        Enterprise (app/teams.py); None otherwise, and for an owner themselves."""
        owner: str | None = await self.redis.get(f"{KEY}account:{account}:team")
        if owner and (await self.own_state(owner)).plan in ("team", "enterprise"):
            return owner
        return None

    async def payer(self, account: str) -> str:
        """Whose credits an account spends: its team owner's, or its own."""
        return await self.team_owner(account) or account

    async def state(self, account: str) -> PlanState:
        """The plan an account is on: its team's (as a member), or its own."""
        owner = await self.team_owner(account)
        mine = await self.own_state(account)
        if owner is None:
            return mine
        team = await self.own_state(owner)
        return mine.model_copy(update={"plan": team.plan, "source": "team"})

    async def limits_of_owner(self, owner: str) -> Limits:
        """The owner's own limits: their plan's, with their custom terms (a team's limits)."""
        base = limits_for((await self.own_state(owner)).plan, self.settings)
        return await self._with_terms(owner, base)

    async def terms(self, account: str) -> "Terms":
        record: dict[str, str] = await self.redis.hgetall(f"{KEY}billing:{account}")  # type: ignore[misc]

        def number(field: str) -> int | None:
            return int(record[field]) if record.get(field, "").isdigit() else None

        return Terms(
            credits=UNLIMITED if record.get("terms_credits") == UNLIMITED else number("terms_credits"),
            seats=number("terms_seats"),
            watches=number("terms_watches"),
            rivals=number("terms_rivals"),
        )

    async def _with_terms(self, account: str, base: Limits) -> Limits:
        terms = await self.terms(account)
        changes: dict[str, Any] = {}
        if terms.credits == UNLIMITED:
            changes["credits"] = None
        elif terms.credits is not None:
            changes["credits"] = terms.credits
        for field in ("seats", "watches", "rivals"):
            if getattr(terms, field) is not None:
                changes[field] = getattr(terms, field)
        return replace(base, **changes) if changes else base

    async def own_state(self, account: str) -> PlanState:
        """The account's own plan: Stripe's, or one the admin set; not a team's."""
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
        """What the account may do: its plan's limits, with the custom terms of whoever pays
        (its team's owner, or itself)."""
        base = limits_for((await self.state(account)).plan, self.settings)
        return await self._with_terms(await self.payer(account), base)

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
        """Credits spent in `period` (TOTAL, or a month; default: this month)."""
        payer = await self.payer(account)
        return int(await self.redis.get(self._usage_key(payer, period or this_month())) or 0)

    async def charge(
        self,
        account: str,
        credits: int = REPORT_CREDITS,
        *,
        job: str | None = None,
        article: str | None = None,
        report: str | None = None,
    ) -> tuple[bool, str, Limits]:
        """Return allowed, period (empty on repeat access), limits. Commit the receipt with the debit."""
        redis: Any = self.redis
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(f"{KEY}account:{account}:team", f"{KEY}billing:{account}")
                    payer = await self.payer(account)
                    await pipe.watch(f"{KEY}billing:{payer}")
                    if payer != await self.payer(account):
                        continue
                    limits = await self.limits(account)
                    month = limits.period
                    key = self._usage_key(payer, month)
                    await pipe.watch(key)
                    read = f"{KEY}account:{account}:articles"
                    if article:
                        await pipe.watch(read)
                        if await pipe.sismember(read, article):
                            return True, "", limits
                    if report:
                        await pipe.watch(f"{KEY}team:{payer}:members")
                        libraries = [f"{KEY}account:{who}:library" for who in await self.access.circle(account)]
                        await pipe.watch(*libraries)
                        if any([await pipe.zscore(lib, report) is not None for lib in libraries]):
                            return True, "", limits
                    if job:
                        await pipe.watch(job)
                        if await pipe.hget(job, "status") != "queued":
                            raise RuntimeError("Job is no longer queued")
                        if await pipe.hget(job, "charged"):
                            return True, str(await pipe.hget(job, "charged")), limits
                    used = int(await pipe.get(key) or 0)
                    if limits.credits is not None and used + credits > limits.credits:
                        return False, month, limits
                    pipe.multi()
                    pipe.incrby(key, credits)
                    if month != TOTAL:
                        pipe.persist(key)
                    if job:
                        pipe.hset(job, mapping={"charged": month, "payer": payer, "debit": credits})
                    if article:
                        pipe.sadd(read, article)
                    if report:
                        pipe.zadd(f"{KEY}account:{account}:library", {report: datetime.now(UTC).timestamp()})
                    await pipe.execute()
                    return True, month, limits
            except WatchError:
                continue

    async def charge_to_join(self, account: str, credits: int = REPORT_CREDITS) -> tuple[bool, str | None, Limits]:
        """Joining a run already going costs what opening the finished report would (a report's
        credits). Returns (allowed, the receipt to keep with the job, limits): the receipt,
        "<usage key>|<credits>", refunds it if the run fails (Store.finish_job) or if the run
        ended before the join was recorded (refund_receipt)."""
        allowed, period, limits = await self.charge(account, credits)
        if not allowed or not period:
            return allowed, None, limits
        return True, f"{self._usage_key(await self.payer(account), period)}|{credits}", limits

    async def refund_receipt(self, receipt: str) -> None:
        usage, _, credits = receipt.rpartition("|")
        have = int(await self.redis.get(usage) or 0)
        if back := min(int(credits or 0), have):
            await self.redis.decrby(usage, back)


def billing_of(request: Request) -> BillingStore:
    return BillingStore(request.app.state.access)


def own_account(request: Request) -> str | None:
    """The account a request acts for ("google:<sub>" or "email:<id>"); None if not signed in
    (or in an open app)."""
    return account_of(request)


async def maintain_usage(ctx: dict[str, Any]) -> None:
    """Keep recent usage outside Redis volatile-LRU and prune complete old months."""
    redis = ctx["redis"]
    cutoff = this_month(datetime.now(UTC) - timedelta(seconds=USAGE_TTL_SECONDS))
    async for key in redis.scan_iter(match=f"{KEY}usage:*", count=500):
        period = key.rsplit(":", 1)[-1]
        if len(period) == 7 and period[4] == "-" and period < cutoff:
            await redis.delete(key)
        else:
            await redis.persist(key)


async def migrate_to_credits(redis: Any) -> int:
    """Once: usage and custom terms counted in reports become credits (each report is
    REPORT_CREDITS). Returns how many keys it converted (0 when it ran before)."""
    done = f"{KEY}credits:migrated"
    progress = f"{done}:keys"
    if await redis.exists(done):
        return 0
    converted = 0
    async for key in redis.scan_iter(match=f"{KEY}usage:*", count=500):
        rest = key[len(f"{KEY}usage:") :]
        if not rest.startswith(("google:", "email:")):
            continue
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(done, progress, key)
                    if await pipe.exists(done) or await pipe.sismember(progress, key):
                        break
                    value = await pipe.get(key)
                    if value is not None and str(value).isdigit():
                        pipe.multi()
                        pipe.set(key, int(value) * REPORT_CREDITS, keepttl=True)
                        pipe.sadd(progress, key)
                        await pipe.execute()
                        converted += 1
                    break
            except WatchError:
                continue
    async for key in redis.scan_iter(match=f"{KEY}billing:*", count=500):
        if await redis.type(key) != "hash":
            continue
        old = await redis.hget(key, "terms_reports")
        if old is None:
            continue
        new = old if old == UNLIMITED else str(int(old) * REPORT_CREDITS) if str(old).isdigit() else None
        pipe = redis.pipeline()
        if new is not None:
            pipe.hset(key, "terms_credits", new)
        pipe.hdel(key, "terms_reports")
        await pipe.execute()
        converted += 1
    pipe = redis.pipeline()
    pipe.set(done, datetime.now(UTC).isoformat())
    pipe.delete(progress)
    await pipe.execute()
    return converted


def quota_message(plan: PlanId, limits: Limits, needed: int = REPORT_CREDITS, settings: Settings | None = None) -> str:
    """Why a charge of `needed` credits was refused. Pro's allowance is the configured one
    (PRO_CREDITS_PER_MONTH) when the settings are given."""
    what = "a report" if needed == REPORT_CREDITS else "this article" if needed == ARTICLE_CREDITS else "this"
    if plan == "starter":
        pro = (settings or get_settings()).pro_credits_per_month
        return (
            f"{what.capitalize()} needs {needed:,} credits, and your {limits.credits or 0:,} free credits are "
            f"used up. Upgrade to Pro for {pro:,} credits a month (a report is {REPORT_CREDITS})."
        )
    return (
        f"{what.capitalize()} needs {needed:,} credits, and this month's {limits.credits or 0:,} are used up. "
        "They reset on the 1st (UTC)."
    )


# ------------------------------------------------------------------ routes
router = APIRouter()


class AccountUsage(BaseModel):
    """Credits: spent and the allowance, and what things cost."""

    month: str
    used: int  # credits spent this period
    limit: int | None  # credits for the period; None = no limit
    period: Literal["month", "total"] = "month"  # total: Starter's credits, for the life of the account
    report_cost: int = REPORT_CREDITS
    article_cost: int = ARTICLE_CREDITS


class AccountInfo(BaseModel):
    account: str | None
    kind: Literal["google", "email", "open"]
    plan: PlanState
    usage: AccountUsage
    api: bool
    watches: int
    rivals: int = 4  # competitors this account may choose for one report
    tracked: int = 0  # companies this account (with its team) may track for signals
    billing_enabled: bool
    executive_checkout: bool = False  # Executive is paid by card (its Stripe prices exist), not by request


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
    limits = await billing.limits(account)
    return AccountInfo(
        account=account,
        kind="email" if account.startswith("email:") else "google",
        plan=state,
        usage=AccountUsage(
            month=this_month(),
            used=await billing.used(account, limits.period),
            limit=limits.credits,
            period="total" if limits.lifetime else "month",
        ),
        api=limits.api,
        watches=limits.watches,
        rivals=limits.rivals,
        tracked=limits.tracked if settings.signals_db else 0,
        billing_enabled=settings.billing_enabled,
        executive_checkout=settings.billing_enabled and settings.stripe_executive,
    )


class Terms(BaseModel):
    """Custom terms on top of an account's plan; null keeps the plan's own limit."""

    credits: int | Literal["unlimited"] | None = Field(None, description="Credits a month, or unlimited.")
    seats: int | None = Field(None, ge=1, le=10_000, description="People on the team, the owner included.")
    watches: int | None = Field(None, ge=0, le=10_000)
    rivals: int | None = Field(None, ge=1, le=MAX_CHOSEN_RIVALS, description="Competitors chosen per report.")

    @field_validator("credits")
    @classmethod
    def _credits(cls, value: int | str | None) -> int | str | None:
        if isinstance(value, int) and not 0 <= value <= 100_000_000:
            raise ValueError("Credits a month must be between 0 and 100,000,000.")
        return value


@router.get("/api/admin/accounts/{account}/terms", dependencies=ADMIN_ONLY)
async def get_terms(account: str, request: Request) -> Terms:
    """Admin only (the gate checks): an account's custom terms."""
    return await billing_of(request).terms(account)


@router.put("/api/admin/accounts/{account}/terms", dependencies=ADMIN_ONLY, responses={422: {}})
async def set_terms(account: str, body: Terms, request: Request) -> Terms:
    """Admin only (the gate checks): set an account's custom terms (an Enterprise agreement,
    say). Each null field goes back to the plan's own limit."""
    if not account.startswith(("google:", "email:")):
        raise HTTPException(422, "Terms are for Google and email accounts.")
    billing = billing_of(request)
    await billing.set_plan(
        account,
        terms_credits=str(body.credits) if body.credits is not None else None,
        terms_seats=body.seats,
        terms_watches=body.watches,
        terms_rivals=body.rivals,
    )
    return await billing.terms(account)


class AdminPlan(BaseModel):
    plan: Literal["starter", "pro", "executive", "team", "enterprise"]


@router.put("/api/admin/accounts/{account}/plan", dependencies=ADMIN_ONLY, status_code=204, responses={422: {}})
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
