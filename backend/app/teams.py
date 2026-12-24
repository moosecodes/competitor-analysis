"""Teams: the Team and Enterprise plans are for several people.

An account on Team or Enterprise (its own plan: Stripe or set by the admin) can make a team
and invite people by email, up to the plan's seats (TEAM_SEATS, ENTERPRISE_SEATS; the owner
counts). Someone invited signs in with that address (Google or email) and accepts on their
account page. While the owner's plan lasts, every member:

- is on the owner's plan (app/billing.py: no free-plan trimming, the API, watches);
- shares one allowance: the team's reports and watches are counted on the owner's account;
- can open every report and every version any member has (app/access.py, `circle`).

If the owner's plan lapses, the team stays but shares nothing: everyone is back on their own
plan until it's renewed. The owner can remove members and cancel invites; a member can
leave. Deleting the owner's account deletes the team; deleting a member's removes them.
Someone who owns a team with members can't join another one.

  GET    /api/team                    your team, or the invitation waiting for you
  POST   /api/team                    make a team {name} (Team or Enterprise plan)
  DELETE /api/team                    delete your team (the owner)
  POST   /api/team/invites            invite {email} (the owner)
  DELETE /api/team/invites/{email}    cancel an invitation (the owner)
  POST   /api/team/accept             join the team that invited you
  POST   /api/team/decline            turn the invitation down
  DELETE /api/team/members/{account}  remove a member (the owner)
  POST   /api/team/leave              leave your team (a member)
  PUT    /api/team/members/{account}/role   make a member an admin or not {role} (the owner,
                                      on a plan with team admins: Enterprise)
  GET    /api/team/usage[.csv]        this month's reports, by person (?month=YYYY-MM); the
                                      CSV lists each report (the owner and admins)

Admins (Enterprise) manage people like the owner: invite, cancel invitations, and remove
members who aren't admins. Only the owner makes admins, and the owner can't be removed.

Keys (under `compete:access:`):
  team:{owner}              Hash: name, created_at
  team:{owner}:members      Set: member accounts (not the owner)
  team:{owner}:invites      Hash: lowercased email -> invited_at (ISO)
  team:{owner}:admins       Set: members who are admins
  account:{account}:team    -> the owner of the team the account belongs to
  team_invite:{email}       -> the owner whose team invited that (lowercased) address
"""

import csv
import io
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from redis.exceptions import WatchError

from app.access import KEY, AccessStore, account_of
from app.billing import BillingStore, this_month
from app.mailer import Mailer, MailError

log = logging.getLogger("compete.teams")

TEAM_PLANS = ("team", "enterprise")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

router = APIRouter(prefix="/api/team")


# ------------------------------------------------------------------ storage
def _team(owner: str) -> str:
    return f"{KEY}team:{owner}"


def _members(owner: str) -> str:
    return f"{KEY}team:{owner}:members"


def _invites(owner: str) -> str:
    return f"{KEY}team:{owner}:invites"


def _admins(owner: str) -> str:
    return f"{KEY}team:{owner}:admins"


def _membership(account: str) -> str:
    return f"{KEY}account:{account}:team"


def _invite_for(email: str) -> str:
    return f"{KEY}team_invite:{email.lower()}"


async def owner_of(access: AccessStore, account: str) -> str | None:
    """The owner of the team the account is in (itself, if it owns one); None if none."""
    if await access.redis.exists(_team(account)):
        return account
    owner: str | None = await access.redis.get(_membership(account))
    return owner


async def team_active(access: AccessStore, owner: str) -> bool:
    """A team shares its plan, allowance and reports only while its owner's own plan is Team or Enterprise."""
    return (await BillingStore(access).own_state(owner)).plan in TEAM_PLANS


async def members_of(access: AccessStore, owner: str) -> list[str]:
    """The owner first, then the members."""
    members: set[str] = await access.redis.smembers(_members(owner))  # type: ignore[misc]
    return [owner, *sorted(members)]


async def disband(access: AccessStore, owner: str) -> None:
    redis: Any = access.redis
    while True:
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(_team(owner), _members(owner), _invites(owner))
                pointers = [_membership(m) for m in await pipe.smembers(_members(owner))]
                pointers.extend(_invite_for(e) for e in await pipe.hkeys(_invites(owner)))
                if pointers:
                    await pipe.watch(*pointers)
                owned = [p for p in pointers if await pipe.get(p) == owner]
                pipe.multi()
                pipe.delete(_team(owner), _members(owner), _invites(owner), _admins(owner), *owned)
                await pipe.execute()
                return
        except WatchError:
            continue


async def remove_member(access: AccessStore, owner: str, member: str) -> bool:
    redis: Any = access.redis
    while True:
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(_membership(member), _members(owner))
                if await pipe.get(_membership(member)) != owner or not await pipe.sismember(_members(owner), member):
                    return False
                pipe.multi()
                pipe.srem(_members(owner), member)
                pipe.delete(_membership(member))
                pipe.srem(_admins(owner), member)
                await pipe.execute()
                return True
        except WatchError:
            continue


async def forget_account(access: AccessStore, account: str) -> None:
    """When an account is deleted: its team goes, or it leaves the one it's in."""
    if await access.redis.exists(_team(account)):
        await disband(access, account)
    owner: str | None = await access.redis.get(_membership(account))
    if owner:
        await remove_member(access, owner, account)


# ------------------------------------------------------------------ the API
class Member(BaseModel):
    account: str
    name: str
    email: str
    owner: bool
    admin: bool = False


class TeamView(BaseModel):
    name: str
    role: Literal["owner", "member"]
    active: bool = Field(description="False while the owner's plan isn't Team or Enterprise: nothing is shared.")
    seats: int = Field(description="People the plan allows, the owner included.")
    members: list[Member]
    invites: list[str] = Field(default_factory=list, description="Addresses invited, not joined yet (managers only).")
    can_manage: bool = Field(False, description="This account may invite and remove people (the owner or an admin).")
    admins_allowed: bool = Field(False, description="The plan lets the owner make admins (Enterprise).")


class Invitation(BaseModel):
    team: str
    owner_name: str


class TeamState(BaseModel):
    team: TeamView | None = None
    invitation: Invitation | None = None  # a team waiting for this account to accept
    can_create: bool = False  # on Team or Enterprise, without a team yet


class NewTeam(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _tidy(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Give the team a name.")
        return value


class NewInvite(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL.match(value):
            raise ValueError("Enter a valid email address.")
        return value


def _me(request: Request) -> tuple[AccessStore, str]:
    account = account_of(request)
    if account is None or not account.startswith(("google:", "email:")):
        raise HTTPException(403, "Teams need an account: sign in with Google or email.")
    return request.app.state.access, account


async def _email_of(access: AccessStore, account: str) -> str | None:
    found = await access.address_of(account)
    return found[0].lower() if found else None


async def _is_admin(access: AccessStore, owner: str, account: str) -> bool:
    return bool(await access.redis.sismember(_admins(owner), account))  # type: ignore[misc]


async def _view(access: AccessStore, owner: str, me: str) -> TeamView:
    record: dict[str, str] = await access.redis.hgetall(_team(owner))  # type: ignore[misc]
    limits = await BillingStore(access).limits_of_owner(owner)
    admins: set[str] = await access.redis.smembers(_admins(owner)) if limits.team_admins else set()  # type: ignore[misc]
    manages = me == owner or me in admins
    people = []
    for account in await members_of(access, owner):
        found = await access.address_of(account)
        people.append(
            Member(
                account=account,
                name=found[1] if found else account,
                email=found[0] if found else "",
                owner=account == owner,
                admin=account in admins,
            )
        )
    invites: list[str] = sorted(await access.redis.hkeys(_invites(owner))) if manages else []  # type: ignore[misc]
    return TeamView(
        name=record.get("name", "Team"),
        role="owner" if me == owner else "member",
        active=await team_active(access, owner),
        seats=limits.seats,
        members=people,
        invites=invites,
        can_manage=manages,
        admins_allowed=limits.team_admins,
    )


async def team_state(access: AccessStore, account: str) -> TeamState:
    owner = await owner_of(access, account)
    if owner is not None:
        return TeamState(team=await _view(access, owner, account))
    state = TeamState(can_create=(await BillingStore(access).own_state(account)).plan in TEAM_PLANS)
    email = await _email_of(access, account)
    inviter: str | None = await access.redis.get(_invite_for(email)) if email else None
    if inviter and await access.redis.hexists(_invites(inviter), email):  # type: ignore[misc,arg-type]
        name = (await access.redis.hget(_team(inviter), "name")) or "a team"  # type: ignore[misc]
        found = await access.address_of(inviter)
        state.invitation = Invitation(team=name, owner_name=found[1] if found else "The owner")
    return state


@router.get("")
async def my_team(request: Request) -> TeamState:
    access, account = _me(request)
    return await team_state(access, account)


@router.post("", status_code=201, responses={403: {}, 409: {}})
async def create_team(body: NewTeam, request: Request) -> TeamState:
    access, account = _me(request)
    if await owner_of(access, account) is not None:
        raise HTTPException(409, "You're already in a team.")
    if (await BillingStore(access).own_state(account)).plan not in TEAM_PLANS:
        raise HTTPException(403, "Teams are part of the Team and Enterprise plans.")
    await access.redis.hset(  # type: ignore[misc]
        _team(account), mapping={"name": body.name, "created_at": datetime.now(UTC).isoformat()}
    )
    return await team_state(access, account)


@router.delete("", status_code=204, responses={404: {}})
async def delete_team(request: Request) -> Response:
    access, account = _me(request)
    if not await access.redis.exists(_team(account)):
        raise HTTPException(404, "You don't have a team.")
    await disband(access, account)
    return Response(status_code=204)


async def _own_team(access: AccessStore, account: str) -> str:
    if not await access.redis.exists(_team(account)):
        raise HTTPException(404, "Only the team's owner can do that.")
    return account


async def _managed_team(access: AccessStore, account: str) -> str:
    """The team this account may manage: its own, or one it's an admin of (on a plan with admins)."""
    if await access.redis.exists(_team(account)):
        return account
    owner: str | None = await access.redis.get(_membership(account))
    if (
        owner
        and await _is_admin(access, owner, account)
        and (await BillingStore(access).limits_of_owner(owner)).team_admins
    ):
        return owner
    raise HTTPException(404, "Only the team's owner or an admin can do that.")


@router.post("/invites", status_code=201, responses={403: {}, 404: {}, 409: {}})
async def invite(body: NewInvite, request: Request) -> TeamState:
    access, account = _me(request)
    owner = await _managed_team(access, account)
    if not await team_active(access, owner):
        raise HTTPException(403, "Your plan doesn't include a team right now.")
    if body.email == await _email_of(access, owner):
        raise HTTPException(409, "That's you: you're already on the team.")
    for member in await members_of(access, owner):
        if await _email_of(access, member) == body.email:
            raise HTTPException(409, "They're already on the team.")
    seats = (await BillingStore(access).limits_of_owner(owner)).seats
    redis: Any = access.redis
    # The seat check and the invitation in one transaction: two invitations at once can't both
    # take the last place. An address holds one invitation: a newer team's replaces an older
    # one, and the older team's place is released with it.
    while True:
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(_invites(owner), _members(owner), _invite_for(body.email))
                taken = 1 + await pipe.scard(_members(owner)) + await pipe.hlen(_invites(owner))  # 1: the owner
                if not await pipe.hexists(_invites(owner), body.email) and taken >= seats:
                    raise HTTPException(409, f"Your plan allows {seats} people, and every place is taken or invited.")
                previous: str | None = await pipe.get(_invite_for(body.email))
                pipe.multi()
                pipe.hset(_invites(owner), body.email, datetime.now(UTC).isoformat())
                pipe.set(_invite_for(body.email), owner)  # the latest invitation to an address is the one that counts
                if previous and previous != owner:
                    pipe.hdel(_invites(previous), body.email)  # the earlier team's place is free again
                await pipe.execute()
                break
        except WatchError:
            continue  # another invitation or member changed it: count again
    await _send_invite(request, access, owner, body.email)
    return await team_state(access, account)


async def _send_invite(request: Request, access: AccessStore, owner: str, email: str) -> None:
    mailer: Mailer | None = getattr(request.app.state, "mailer", None)
    settings = request.app.state.settings
    if mailer is None or not settings.email_enabled:
        return
    name = (await access.redis.hget(_team(owner), "name")) or "their team"  # type: ignore[misc]
    found = await access.address_of(owner)
    who = found[1] if found else "Someone"
    site = (settings.public_url or "").rstrip("/")
    link = f"{site}/account" if site else "/account"
    subject = f"{who} invited you to {name} on Compete"
    text = (
        f"{who} invited you to join {name} on Compete, the AI competitor analysis tool.\n\n"
        f"Sign in (or sign up) with this email address, then accept on your account page: {link}\n\n"
        "If you weren't expecting this, you can ignore it."
    )
    from html import escape

    html = (
        '<div style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#1a1a1a">'
        f"<p>{escape(who)} invited you to join <strong>{escape(name)}</strong> on Compete.</p>"
        "<p>Sign in (or sign up) with this email address, then accept on your "
        f'<a href="{escape(link)}">account page</a>.</p>'
        '<p style="font-size:13px;color:#6f6f6b">If you weren\'t expecting this, you can ignore it.</p></div>'
    )
    try:
        await mailer.send(email, subject, text, html)
    except MailError as exc:
        log.warning("Couldn't email a team invitation: %s", exc)


@router.delete("/invites/{email}", status_code=204, responses={404: {}})
async def cancel_invite(email: str, request: Request) -> Response:
    access, account = _me(request)
    owner = await _managed_team(access, account)
    email = email.strip().lower()
    if not await access.redis.hdel(_invites(owner), email):  # type: ignore[misc]
        raise HTTPException(404, "There's no invitation to that address.")
    if await access.redis.get(_invite_for(email)) == owner:
        await access.redis.delete(_invite_for(email))
    return Response(status_code=204)


@router.post("/accept", responses={404: {}, 409: {}})
async def accept(request: Request) -> TeamState:
    access, account = _me(request)
    email = await _email_of(access, account)
    owner: str | None = await access.redis.get(_invite_for(email)) if email else None
    if not owner or not email or not await access.redis.hexists(_invites(owner), email):  # type: ignore[misc]
        raise HTTPException(404, "There's no invitation for this account's email address.")
    if owner == account:
        raise HTTPException(409, "That's your own team.")
    redis: Any = access.redis
    try:
        async with redis.pipeline() as pipe:
            await pipe.watch(
                _invite_for(email),
                _invites(owner),
                _members(owner),
                _team(owner),
                f"{KEY}billing:{owner}",
                _membership(account),
                _team(account),
                _members(account),
                _invites(account),
            )
            if (
                await pipe.get(_invite_for(email)) != owner
                or not await pipe.hexists(_invites(owner), email)
                or not await pipe.exists(_team(owner))
            ):
                raise HTTPException(404, "This invitation is no longer available.")
            seats = (await BillingStore(access).limits_of_owner(owner)).seats
            if not await team_active(access, owner) or 1 + await pipe.scard(_members(owner)) >= seats:
                raise HTTPException(409, "That team is full. Ask its owner to make room.")
            current = await owner_of(access, account)
            if current == account and await pipe.scard(_members(account)):
                raise HTTPException(
                    409, "You own a team with members. Remove them, or delete it, before joining another."
                )
            obsolete = []
            if current == account:
                for address in await pipe.hkeys(_invites(account)):
                    idx = _invite_for(address)
                    await pipe.watch(idx)
                    if await pipe.get(idx) == account:
                        obsolete.append(idx)
            pipe.multi()
            if current == account:
                pipe.delete(_team(account), _admins(account), _members(account), _invites(account), *obsolete)
            elif current:
                pipe.srem(_members(current), account)
                pipe.srem(_admins(current), account)
            pipe.sadd(_members(owner), account)
            pipe.set(_membership(account), owner)
            pipe.hdel(_invites(owner), email)
            pipe.delete(_invite_for(email))
            await pipe.execute()
    except WatchError:
        raise HTTPException(409, "The team changed. Check your invitation and try again.") from None
    return await team_state(access, account)


@router.post("/decline", status_code=204, responses={404: {}})
async def decline(request: Request) -> Response:
    access, account = _me(request)
    email = await _email_of(access, account)
    owner: str | None = await access.redis.get(_invite_for(email)) if email else None
    if not owner or not email:
        raise HTTPException(404, "There's no invitation for this account's email address.")
    pipe = access.redis.pipeline()
    pipe.hdel(_invites(owner), email)
    pipe.delete(_invite_for(email))
    await pipe.execute()
    return Response(status_code=204)


@router.delete("/members/{member}", status_code=204, responses={404: {}})
async def remove(member: str, request: Request) -> Response:
    access, account = _me(request)
    owner = await _managed_team(access, account)
    if account != owner and await _is_admin(access, owner, member):
        raise HTTPException(403, "Only the team's owner can remove an admin.")
    if member == owner or not await remove_member(access, owner, member):
        raise HTTPException(404, "They're not a member of your team.")
    return Response(status_code=204)


class Role(BaseModel):
    role: Literal["admin", "member"]


@router.put("/members/{member}/role", responses={403: {}, 404: {}})
async def set_role(member: str, body: Role, request: Request) -> TeamState:
    access, account = _me(request)
    owner = await _own_team(access, account)
    if not (await BillingStore(access).limits_of_owner(owner)).team_admins:
        raise HTTPException(403, "Team admins are part of the Enterprise plan.")
    if not await access.redis.sismember(_members(owner), member):  # type: ignore[misc]
        raise HTTPException(404, "They're not a member of your team.")
    if body.role == "admin":
        await access.redis.sadd(_admins(owner), member)  # type: ignore[misc]
    else:
        await access.redis.srem(_admins(owner), member)  # type: ignore[misc]
    return await team_state(access, account)


# ------------------------------------------------------------------ usage
class PersonUsage(BaseModel):
    account: str
    name: str
    email: str
    reports: int


class TeamUsage(BaseModel):
    month: str
    used: int = Field(description="The credits the team spent this month (its allowance).")
    limit: int | None
    people: list[PersonUsage] = Field(description="Reports each person ran this month, most first.")


def _month_window(month: str) -> tuple[float, float]:
    try:
        start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    except ValueError:
        raise HTTPException(422, "Give the month as YYYY-MM.") from None
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start.timestamp(), end.timestamp()


async def _runs(access: AccessStore, owner: str, month: str) -> list[tuple[str, str, float]]:
    """(account, slug, when) for each report the team's people ran in `month`, on the team's
    credits: from the run log the worker keeps (one event a version made, with who ran it and
    who paid), so a refresh next month or someone leaving never changes this month's figures.
    A month from before the log falls back to the people's report lists, as it used to."""
    _month_window(month)  # validates it
    logged: list[tuple[str, float]] = await access.redis.zrange(f"{KEY}runs:{owner}:{month}", 0, -1, withscores=True)
    if logged:
        out = []
        for raw, at in logged:
            event = json.loads(raw)
            out.append((str(event["actor"]), str(event["slug"]), float(at)))
        return sorted(out, key=lambda r: r[2])
    start, end = _month_window(month)
    runs = []
    for account in await members_of(access, owner):
        entries: list[tuple[str, float]] = await access.redis.zrangebyscore(
            f"{KEY}account:{account}:reports", start, end - 0.001, withscores=True
        )
        runs += [(account, slug, at) for slug, at in entries]
    return sorted(runs, key=lambda r: r[2])


@router.get("/usage", responses={404: {}, 422: {}})
async def team_usage(request: Request, month: str | None = None) -> TeamUsage:
    access, account = _me(request)
    owner = await _managed_team(access, account)
    month = month or this_month()
    runs = await _runs(access, owner, month)
    billing = BillingStore(access)
    people = []
    # Everyone who ran a report that month, members since gone included, and today's members.
    everyone = list(dict.fromkeys([*await members_of(access, owner), *(who for who, _, _ in runs)]))
    for member in everyone:
        found = await access.address_of(member)
        people.append(
            PersonUsage(
                account=member,
                name=found[1] if found else member,
                email=found[0] if found else "",
                reports=sum(1 for who, _, _ in runs if who == member),
            )
        )
    people.sort(key=lambda p: -p.reports)
    return TeamUsage(
        month=month,
        used=await billing.used(owner, month),
        limit=(await billing.limits_of_owner(owner)).credits,
        people=people,
    )


@router.get("/usage.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}, 404: {}})
async def team_usage_csv(request: Request, month: str | None = None) -> Response:
    """Each report the team ran in the month: when, who, the company and its link."""
    access, account = _me(request)
    owner = await _managed_team(access, account)
    month = month or this_month()
    store = request.app.state.store
    site = (request.app.state.settings.public_url or "").rstrip("/")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date (UTC)", "name", "email", "company", "report"])
    people: dict[str, tuple[str, str]] = {}
    for who, slug, at in await _runs(access, owner, month):
        if who not in people:
            found = await access.address_of(who)
            people[who] = (found[1], found[0]) if found else (who, "")
        report = await store.get_report(await store.resolve(slug) or slug)
        company = report.company if report else slug
        when = datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%d %H:%M")
        writer.writerow([when, *people[who], _cell(company), f"{site}/r/{slug}"])
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="compete-usage-{month}.csv"'},
    )


def _cell(value: str) -> str:
    """No spreadsheet formulas from a company's name: a leading =, +, - or @ is quoted."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@") else value


@router.post("/leave", status_code=204, responses={404: {}})
async def leave(request: Request) -> Response:
    access, account = _me(request)
    owner: str | None = await access.redis.get(_membership(account))
    if not owner:
        raise HTTPException(404, "You're not a member of a team.")
    await remove_member(access, owner, account)
    return Response(status_code=204)


__all__: list[Any] = ["forget_account", "members_of", "owner_of", "router", "team_active", "team_state"]
