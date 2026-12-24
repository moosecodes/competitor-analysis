"""Your company (app/your_company.py): every report framed against the company you run."""

from typing import Any

from fastapi import FastAPI

from app.billing import BillingStore
from app.your_company import Move, TakeDraft
from tests.fakes import FakeLLM, fake_services, sample_report
from tests.test_access import app, as_jane, as_sam, client, store  # noqa: F401 (fixtures)

JANE, SAM = "google:1001", "google:1002"

DRAFT = TakeDraft(
    headline="NVIDIA's lead is your opening in the mid-market",
    standing="The analysis scores NVIDIA 7 out of 10 on technology. It doesn't cover Acme directly.",
    threats=["NVIDIA could move down-market.", "A rival grew 97.3% last year."],  # 97.3: not in the report
    opportunities=["Customers the leaders under-serve."],
    moves=[
        Move(title="Price under the leader", why="The analysis finds buyers weighing cost."),
        Move(title="Win 4,000 accounts", why="An invented target."),  # 4,000: not in the report
        Move(title="Partner on software", why="Software is where the analysis sees the gap."),
    ],
)


def services_with(app: FastAPI, llm: FakeLLM) -> None:  # noqa: F811
    app.state.ai_services = fake_services(llm)


async def test_setting_your_company(app: FastAPI) -> None:  # noqa: F811
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/account/company")).json() is None
        bad = await jane.put("/api/account/company", json={"website": "not a site"})
        assert bad.status_code == 422
        saved = await jane.put(
            "/api/account/company", json={"website": "https://www.Acme.example/about", "name": " Acme  Corp "}
        )
        assert saved.json() == {"website": "acme.example", "name": "Acme Corp", "color": None}
        assert (await jane.get("/api/account/company")).json() == {
            "website": "acme.example",
            "name": "Acme Corp",
            "color": None,
        }
        branded = await jane.put("/api/account/company", json={"website": "acme.example", "color": "#C8102E"})
        assert branded.json()["color"] == "#c8102e"  # its board decks' colour
        assert (
            await jane.put("/api/account/company", json={"website": "acme.example", "color": "red"})
        ).status_code == 422
        assert (await jane.delete("/api/account/company")).status_code == 204
        assert (await jane.get("/api/account/company")).json() is None
    async with client(app) as stranger:
        assert (await stranger.get("/api/account/company")).status_code == 401


async def test_each_report_says_what_it_means_for_your_company(app: FastAPI) -> None:  # noqa: F811
    cache: Any = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    for who in (JANE, SAM):
        await app.state.access.grant(who, "nvidia")
        await BillingStore(app.state.access).set_plan(who, plan="pro", source="admin", status="active")
    llm = FakeLLM({TakeDraft: [DRAFT]})
    services_with(app, llm)
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/reports/nvidia/for-you")).json()["status"] == "no_company"
        await jane.put("/api/account/company", json={"website": "acme.example", "name": "Acme"})
        assert (await jane.get("/api/reports/nvidia/for-you")).json()["status"] == "none"
        made = (await jane.post("/api/reports/nvidia/for-you")).json()
    take = made["take"]
    assert made["status"] == "ready" and take["me"] == "Acme" and take["company"] == "NVIDIA"
    assert take["threats"] == ["NVIDIA could move down-market."]  # the invented figure went
    assert [m["title"] for m in take["moves"]] == ["Price under the leader", "Partner on software"]
    assert take["covered"] is False  # the report doesn't profile Acme
    user = llm.calls[0][1]
    assert "Your company: Acme (acme.example)" in user and "Recommendations:" in user  # paid: the full report

    async with client(app, "198.51.100.4") as sam:  # same company, same report: shared, no new call
        await as_sam(app, sam)
        await sam.put("/api/account/company", json={"website": "acme.example", "name": "Acme"})
        again = (await sam.get("/api/reports/nvidia/for-you")).json()
        assert again["status"] == "ready" and again["take"]["headline"] == DRAFT.headline
        # Another name for the company: the take is written with it, so it isn't the shared one
        await sam.put("/api/account/company", json={"website": "acme.example", "name": "Acme Robotics"})
        assert (await sam.get("/api/reports/nvidia/for-you")).json()["status"] == "none"
        # Nor after the company's own report is refreshed: its analysis is part of the take
        await sam.put("/api/account/company", json={"website": "acme.example", "name": "Acme"})
        acme = sample_report("Acme")
        acme.website = "acme.example"
        await app.state.store.save_report(acme, "site:acme.example")
        assert (await sam.get("/api/reports/nvidia/for-you")).json()["status"] == "none"
    assert llm.count(TakeDraft) == 1


async def test_a_free_account_gets_it_from_the_free_copy_and_a_rival_is_covered(app: FastAPI) -> None:  # noqa: F811
    cache: Any = app.state.store
    report = sample_report("NVIDIA")
    await cache.save_report(report)
    await app.state.access.grant(JANE, "nvidia")
    rival = next(c for c in report.companies if not c.is_target)
    llm = FakeLLM({TakeDraft: [DRAFT]})
    services_with(app, llm)
    async with client(app) as jane:  # on Starter
        await as_jane(app, jane)
        await jane.put("/api/account/company", json={"website": f"{rival.name.lower()}.com", "name": rival.name})
        take = (await jane.post("/api/reports/nvidia/for-you")).json()["take"]
    assert take["covered"] is True  # the report profiles her company, as a rival
    assert "Recommendations:" not in llm.calls[0][1]  # the free copy: no paid sections
    async with client(app, "198.51.100.4") as sam:  # not his report: nothing
        await as_sam(app, sam)
        await sam.put("/api/account/company", json={"website": "acme.example"})
        await cache.redis.sadd("compete:briefing:private", "nvidia")
        await cache.redis.sadd("compete:briefing:checked", "nvidia")
        assert (await sam.get("/api/reports/nvidia/for-you")).status_code == 404


async def test_the_brief_is_for_executive_plans(app: FastAPI) -> None:  # noqa: F811
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/brief")).json() == {"status": "locked", "brief": None}  # Starter
        assert (await jane.post("/api/brief")).status_code == 403
        await BillingStore(app.state.access).set_plan(JANE, plan="executive", source="admin", status="active")
        assert (await jane.get("/api/brief")).json() == {"status": "none", "brief": None}  # nothing written yet
    async with client(app) as stranger:
        assert (await stranger.get("/api/brief")).status_code == 401


async def test_emailing_the_brief_now_is_for_executive_plans_with_email_set_up(app: FastAPI) -> None:  # noqa: F811
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.post("/api/brief/email")).status_code == 403  # Starter
        await BillingStore(app.state.access).set_plan(JANE, plan="executive", source="admin", status="active")
        no_email = await jane.post("/api/brief/email")  # this server sends no email
        assert no_email.status_code == 409 and "Email" in no_email.json()["detail"]


async def test_a_brief_that_couldnt_be_written_doesnt_start_the_email_cooldown(app: FastAPI) -> None:  # noqa: F811
    from app.brief import KEY

    class Mailer:
        async def send(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("nothing should be sent")

    app.state.settings = app.state.settings.model_copy(update={"resend_api_key": "re_x", "email_from": "a@b.example"})
    app.state.mailer = Mailer()
    await BillingStore(app.state.access).set_plan(JANE, plan="executive", source="admin", status="active")
    redis = app.state.access.redis
    await redis.set(f"{KEY}{JANE}:writing", "1", ex=120)  # another request is writing it
    async with client(app) as jane:
        await as_jane(app, jane)
        busy = await jane.post("/api/brief/email")
        assert busy.status_code == 409
        assert not await redis.exists(f"{KEY}{JANE}:emailed")  # free to try again, not "emailed in the last hour"
