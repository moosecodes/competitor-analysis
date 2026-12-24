"""The admin's Users view (app/admin_users.py) and the IP record behind it (app/access.py)."""

from fastapi import FastAPI

from app.access import IPS_KEPT, KEY
from app.billing import BillingStore
from tests.test_access import app, as_admin, as_jane, client, store  # noqa: F401 (fixtures)

JANE = "google:1001"


async def test_the_admin_sees_each_account_with_its_ips(app: FastAPI) -> None:  # noqa: F811
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app, "203.0.113.7") as home, client(app, "198.51.100.20") as work:
        await as_jane(app, home)
        await as_jane(app, work)
        await home.get("/api/access")  # a visit from each
        await work.get("/api/access")
        assert (await home.get("/api/admin/users")).status_code == 403  # admin only

    async with client(app, "192.0.2.1") as admin:
        await as_admin(app, admin)
        users = (await admin.get("/api/admin/users")).json()
        # filtered and paged on the server, before each account's details are read
        found = (await admin.get("/api/admin/users", params={"q": "JANE@acme"})).json()
        assert [u["key"] for u in found] == [JANE]
        assert len((await admin.get("/api/admin/users", params={"limit": 1})).json()) == 1
        assert (await admin.get("/api/admin/users", params={"limit": 1, "offset": len(users)})).json() == []
        # the page Admin → Users reads: searched by name, email or IP, filtered by plan, with a total
        page = (await admin.get("/api/admin/users/page", params={"q": "198.51.100"})).json()
        assert page["total"] == 1 and [u["key"] for u in page["users"]] == [JANE]
        pro = (await admin.get("/api/admin/users/page", params={"plan": "pro"})).json()
        assert [u["key"] for u in pro["users"]] == [JANE]
        one = (await admin.get("/api/admin/users/page", params={"limit": 1})).json()
        assert len(one["users"]) == 1 and one["total"] == len(users)
    jane = next(u for u in users if u["key"] == JANE)
    assert jane["email"] == "jane@acme.example" and jane["kind"] == "google" and jane["admin"] is False
    assert jane["plan"] == "pro" and jane["period"] == "month" and jane["limit"] == 3000 and jane["used"] == 0
    assert jane["visits"] == 2 and jane["watches"] == 0 and jane["api_keys"] == 0 and jane["team"] is None
    assert [s["ip"] for s in jane["ips"]] == ["198.51.100.20", "203.0.113.7"]  # newest first
    assert all(s["events"] == 1 and s["first_seen"] for s in jane["ips"])
    assert "Chrome" in jane["user_agent"]
    boss = next(u for u in users if u["admin"])
    assert boss["ips"] == []  # the admin's own use isn't tracked


async def test_ips_outlast_the_activity_log(app: FastAPI) -> None:  # noqa: F811
    redis = app.state.access.redis
    async with client(app, "203.0.113.7") as jane:
        await as_jane(app, jane)
        await jane.get("/api/access")
    await redis.delete(f"{KEY}log")  # the log keeps only its newest entries
    async with client(app, "192.0.2.1") as admin:
        await as_admin(app, admin)
        (jane_row,) = [u for u in (await admin.get("/api/admin/users")).json() if u["key"] == JANE]
    assert [(s["ip"], s["events"], s["first_seen"]) for s in jane_row["ips"]] == [("203.0.113.7", 1, None)]

    # only the newest IPS_KEPT are kept
    for n in range(IPS_KEPT + 5):
        await redis.zadd(f"{KEY}account:{JANE}:ips", {f"10.0.{n // 250}.{n % 250}": 1000 + n})
    async with client(app, "203.0.113.8") as jane:
        await as_jane(app, jane)
        await jane.get("/api/access")
    kept = await redis.zrevrange(f"{KEY}account:{JANE}:ips", 0, -1)
    assert len(kept) == IPS_KEPT and kept[0] == "203.0.113.8"  # the newest stays, the oldest go


async def test_deleting_an_account_deletes_its_ips(app: FastAPI) -> None:  # noqa: F811
    redis = app.state.access.redis
    async with client(app, "203.0.113.7") as jane:
        await as_jane(app, jane)
        await jane.get("/api/access")
        assert await redis.exists(f"{KEY}account:{JANE}:ips", f"{KEY}account:{JANE}:ip_hits") == 2
        assert (await jane.request("DELETE", "/api/account", json={"confirm": "delete my account"})).status_code == 204
    assert await redis.exists(f"{KEY}account:{JANE}:ips", f"{KEY}account:{JANE}:ip_hits") == 0
