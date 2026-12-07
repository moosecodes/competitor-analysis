"""Pro and Team subscriptions through Stripe: Checkout to subscribe, the customer portal to
manage or cancel, and webhooks that turn the plan on and off (app/billing.py holds the plan).
Enterprise is still set up by hand (the admin sets the plan and its terms).

  POST /api/billing/checkout   {plan: pro|team, billing: monthly|annual} -> {url}: Stripe Checkout
  POST /api/billing/portal     -> {url}: Stripe's customer portal (card, invoices, cancel)
  POST /api/billing/webhook    Stripe's events (no sign-in: Stripe calls it; signed)

Any signed-in account can subscribe. The account rides along as the session's client_reference_id and the
subscription's metadata, so the webhook knows whose plan to change.

Security:
- The webhook trusts nothing it can't verify: the Stripe-Signature header's HMAC-SHA256
  over "{timestamp}.{body}" with the endpoint's signing secret, within WEBHOOK_TOLERANCE
  seconds, compared in constant time. Anything else is a 400.
- Each event is handled once (its id is remembered for a week): Stripe retries deliveries.
- The plan follows the subscription's own status (active, trialing, past_due count as paid),
  so a lapsed or cancelled subscription returns the account to Starter by itself. Events
  can arrive out of order, so an older subscription update never overwrites a newer one.
- Prices come from Stripe, by the lookup keys in settings (STRIPE_LOOKUP_PRO_MONTHLY and
  _ANNUAL, STRIPE_LOOKUP_TEAM_MONTHLY and _ANNUAL), never from the browser, so nobody picks
  their own price: the browser only says which plan. To change a price, add a new price in
  Stripe with the same lookup key ("transfer the lookup key"): checkouts use it within
  PRICE_CACHE_SECONDS. Which plan a subscription gives follows its price's lookup key: Team's
  keys give Team, Pro's give Pro, anything else nothing.

Stripe's API is called directly with httpx (form-encoded, as Stripe expects).
"""

import contextlib
import hashlib
import hmac
import json
import logging
import time
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.access import KEY
from app.billing import PAID_PLANS, BillingStore, billing_of, own_account
from app.config import Settings

log = logging.getLogger("compete.stripe")

API = "https://api.stripe.com/v1"
WEBHOOK_TOLERANCE = 300
EVENT_MEMORY_SECONDS = 7 * 86400
PRICE_CACHE_SECONDS = 300

router = APIRouter(prefix="/api/billing")


class StripeError(Exception):
    pass


class StripeClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        assert settings.stripe_secret_key
        self._key = settings.stripe_secret_key.get_secret_value()
        self._http = http
        self._prices: dict[str, tuple[str, float]] = {}  # lookup key -> (price id, fetched at)

    async def _call(
        self,
        method: str,
        path: str,
        data: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._key}", "Stripe-Version": "2024-06-20"}
        try:
            if self._http is not None:
                response = await self._http.request(method, API + path, data=data, params=params, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=20) as http:
                    response = await http.request(method, API + path, data=data, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise StripeError(type(exc).__name__) from exc
        if response.status_code >= 300:
            message = ""
            with contextlib.suppress(ValueError):
                message = response.json().get("error", {}).get("message", "")
            raise StripeError(f"Stripe answered {response.status_code}: {message[:200]}")
        result: dict[str, Any] = response.json()
        return result

    async def price_for(self, lookup_key: str) -> str:
        """The id of the active price with this lookup key (cached for a few minutes)."""
        cached = self._prices.get(lookup_key)
        if cached and time.monotonic() - cached[1] < PRICE_CACHE_SECONDS:
            return cached[0]
        found = await self._call("GET", "/prices", params={"lookup_keys[]": lookup_key, "active": "true"})
        prices = found.get("data") or []
        if not prices:
            raise StripeError(f"No active price in Stripe has the lookup key {lookup_key!r}")
        price = str(prices[0]["id"])
        self._prices[lookup_key] = (price, time.monotonic())
        return price

    async def checkout(
        self,
        *,
        account: str,
        email: str,
        price: str,
        success_url: str,
        cancel_url: str,
        customer: str | None,
        plan: str = "pro",
    ) -> str:
        data = {
            "mode": "subscription",
            "line_items[0][price]": price,
            "line_items[0][quantity]": "1",
            "client_reference_id": account,
            "metadata[account]": account,
            "metadata[plan]": plan,  # set here, by the server, from the price it chose
            "subscription_data[metadata][account]": account,
            "allow_promotion_codes": "true",
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if customer:
            data["customer"] = customer
        elif email:
            data["customer_email"] = email
        session = await self._call("POST", "/checkout/sessions", data)
        return str(session["url"])

    async def portal(self, *, customer: str, return_url: str) -> str:
        session = await self._call("POST", "/billing_portal/sessions", {"customer": customer, "return_url": return_url})
        return str(session["url"])

    async def cancel(self, subscription: str) -> None:
        await self._call("DELETE", f"/subscriptions/{subscription}")


def verify_signature(payload: bytes, header: str, secret: str, now: float | None = None) -> bool:
    """Stripe's webhook signature scheme (v1): HMAC-SHA256 of "{t}.{payload}"."""
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        timestamp = int(parts.get("t", ""))
    except ValueError:
        return False
    if abs((now or time.time()) - timestamp) > WEBHOOK_TOLERANCE:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    signatures = [v for k, v in (p.split("=", 1) for p in header.split(",") if "=" in p) if k == "v1"]
    return any(hmac.compare_digest(expected, s) for s in signatures)


def _stripe(request: Request) -> tuple[StripeClient, Settings]:
    settings: Settings = request.app.state.settings
    client: StripeClient | None = getattr(request.app.state, "stripe", None)
    if not settings.billing_enabled or client is None:
        raise HTTPException(404, "Paid plans aren't available yet. Ask for one on the pricing page.")
    return client, settings


def _site(settings: Settings, request: Request) -> str:
    return (settings.public_url or str(request.base_url)).rstrip("/")


def _subscriber(request: Request) -> str:
    account = own_account(request)
    if account is None:  # only in an open app, which has no accounts
        raise HTTPException(403, "Sign in with Google or an email account to subscribe.")
    return account


class CheckoutRequest(BaseModel):
    plan: Literal["pro", "executive", "team"] = "pro"
    billing: Literal["monthly", "annual"] = "monthly"


def _lookup(settings: Settings, plan: str, billing: str) -> str:
    return {
        ("pro", "monthly"): settings.stripe_lookup_pro_monthly,
        ("pro", "annual"): settings.stripe_lookup_pro_annual,
        ("team", "monthly"): settings.stripe_lookup_team_monthly,
        ("team", "annual"): settings.stripe_lookup_team_annual,
        ("executive", "monthly"): settings.stripe_lookup_executive_monthly,
        ("executive", "annual"): settings.stripe_lookup_executive_annual,
    }[(plan, billing)]


class Redirect(BaseModel):
    url: str


@router.post("/checkout", responses={403: {}, 404: {}, 409: {}, 502: {}})
async def checkout(body: CheckoutRequest, request: Request) -> Redirect:
    client, settings = _stripe(request)
    account = _subscriber(request)
    billing = billing_of(request)
    state = await billing.state(account)
    if state.plan in PAID_PLANS:
        # A second subscription would bill twice: a change of plan goes through the portal.
        raise HTTPException(409, "You're already on a paid plan. Change or manage it from your account page.")
    if body.plan == "executive" and not settings.stripe_executive:
        raise HTTPException(409, "Executive is by request for now: send the request from the pricing page.")
    address = await request.app.state.access.address_of(account)
    lookup = _lookup(settings, body.plan, body.billing)
    site = _site(settings, request)
    try:
        price = await client.price_for(lookup)
        url = await client.checkout(
            account=account,
            email=address[0] if address else "",
            price=price,
            plan=body.plan,
            success_url=f"{site}/account?checkout=success",
            cancel_url=f"{site}/pricing?plan={body.plan}&billing={body.billing}",
            customer=await billing.customer_of(account),
        )
    except StripeError as exc:
        log.warning("Checkout failed for an account: %s", exc)
        raise HTTPException(502, "Couldn't open checkout. Try again in a minute.") from None
    return Redirect(url=url)


@router.post("/portal", responses={403: {}, 404: {}, 409: {}, 502: {}})
async def portal(request: Request) -> Redirect:
    client, settings = _stripe(request)
    account = _subscriber(request)
    customer = await billing_of(request).customer_of(account)
    if not customer:
        raise HTTPException(409, "There's no subscription to manage yet.")
    try:
        url = await client.portal(customer=customer, return_url=f"{_site(settings, request)}/account")
    except StripeError as exc:
        log.warning("Billing portal failed for an account: %s", exc)
        raise HTTPException(502, "Couldn't open billing. Try again in a minute.") from None
    return Redirect(url=url)


def _period_end(subscription: dict[str, Any]) -> int | None:
    # Newer API versions keep it on the subscription items.
    if subscription.get("current_period_end"):
        return int(subscription["current_period_end"])
    items = (subscription.get("items") or {}).get("data") or []
    ends = [int(i["current_period_end"]) for i in items if i.get("current_period_end")]
    return max(ends) if ends else None


def _plan_of(subscription: dict[str, Any], settings: Settings) -> str:
    """Team or Pro when the subscription's price has one of that plan's lookup keys (Team first:
    the bigger plan wins if both are somehow on it). A price that lost its key (replaced by a
    new price) no longer counts. No items at all (an event without them): Pro, as before."""
    team = {settings.stripe_lookup_team_monthly, settings.stripe_lookup_team_annual}
    executive = {settings.stripe_lookup_executive_monthly, settings.stripe_lookup_executive_annual}
    pro = {settings.stripe_lookup_pro_monthly, settings.stripe_lookup_pro_annual}
    items = (subscription.get("items") or {}).get("data") or []
    keys = {(i.get("price") or {}).get("lookup_key") for i in items}
    if keys & team:
        return "team"
    if keys & executive:
        return "executive"
    return "pro" if keys & pro or not items else "starter"


async def apply_event(event: dict[str, Any], billing: BillingStore, settings: Settings) -> str:
    """Updates plans from one Stripe event; returns what it did (for logs and tests)."""
    kind, obj = event.get("type", ""), (event.get("data") or {}).get("object") or {}
    if kind == "checkout.session.completed" and obj.get("mode") == "subscription":
        account = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("account")
        customer, subscription = obj.get("customer"), obj.get("subscription")
        if not account or not str(account).startswith(("google:", "email:")) or not customer:
            return "ignored: no account"
        await billing.link_customer(account, customer)
        # The plan the server put on the session (the subscription's own events confirm it by price).
        plan = "team" if (obj.get("metadata") or {}).get("plan") == "team" else "pro"
        await billing.set_plan(account, plan=plan, source="stripe", status="active", subscription=subscription)
        return f"subscribed {account} to {plan}"
    if kind in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        customer = obj.get("customer")
        account = (obj.get("metadata") or {}).get("account") or (
            await billing.account_of_customer(customer) if customer else None
        )
        if not account or not str(account).startswith(("google:", "email:")):
            return "ignored: unknown customer"
        if customer:
            await billing.link_customer(account, customer)
        current = await billing.subscription_of(account)
        updated_at = int(event.get("created") or 0)
        last_key = f"{KEY}billing:{account}"
        last = int(await billing.redis.hget(last_key, "event_created") or 0)  # type: ignore[misc]
        if current and current != obj.get("id") and kind == "customer.subscription.deleted":
            return "ignored: an older subscription"  # a newer subscription replaced it
        if updated_at and updated_at < last:
            return "ignored: older than what we have"
        status = "canceled" if kind == "customer.subscription.deleted" else str(obj.get("status", ""))
        await billing.set_plan(
            account,
            plan=_plan_of(obj, settings),
            source="stripe",
            status=status,
            subscription=obj.get("id"),
            period_end=_period_end(obj),
            event_created=updated_at or None,
        )
        return f"{status} {account}"
    return "ignored"


@router.post("/webhook", responses={400: {}, 404: {}})
async def webhook(request: Request) -> dict[str, str]:
    settings: Settings = request.app.state.settings
    if not settings.billing_enabled or not settings.stripe_webhook_secret:
        raise HTTPException(404, "Billing isn't set up.")
    payload = await request.body()
    header = request.headers.get("stripe-signature", "")
    if not verify_signature(payload, header, settings.stripe_webhook_secret.get_secret_value()):
        raise HTTPException(400, "Bad signature.")
    try:
        event = json.loads(payload)
    except ValueError:
        raise HTTPException(400, "Not JSON.") from None
    billing = billing_of(request)
    event_id = str(event.get("id", ""))
    if event_id and not await billing.redis.set(f"{KEY}stripe_event:{event_id}", "1", ex=EVENT_MEMORY_SECONDS, nx=True):
        return {"result": "already handled"}
    try:
        result = await apply_event(event, billing, settings)
    except Exception:
        await billing.redis.delete(f"{KEY}stripe_event:{event_id}")  # let Stripe's retry try again
        raise
    log.info("Stripe %s %s: %s", event.get("type"), event_id, result)
    return {"result": result}
