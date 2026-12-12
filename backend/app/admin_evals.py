"""The eval set, managed from the admin panel (admin only, like all /api/admin).

  GET    /api/admin/evals/cases          every case the server's eval runs use, and where it lives
  DELETE /api/admin/evals/cases/{name}   removes a case added on the server
  POST   /api/admin/evals/baseline       {last: 3}: the mean of the latest runs becomes the baseline;
                                         {at}: one run's figures do
  DELETE /api/admin/evals/baseline       back to the repo's baseline (backend/evals/baseline.json)

Cases come from two places: the repo (backend/evals/cases/, in the image) and the server
(`eval-cases/` next to the archive, where Server tasks → Add to evals writes them). A server
case with a repo case's name replaces it, since it's the newer export. The baseline accepted
here is kept in Redis (`evals:baseline`, no expiry, so the nightly backup keeps it) and is used
instead of the repo's until it's reset.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.store import PREFIX

router = APIRouter(prefix="/api/admin/evals")

CASES_DIR = "eval-cases"  # under the archive's folder: where cases added on the server go
BASELINE_KEY = f"{PREFIX}evals:baseline"

Where = Literal["repo", "server"]


def server_cases_dir(archive_path: str | Path | None) -> Path | None:
    return Path(archive_path).parent / CASES_DIR if archive_path else None


def all_cases(archive_path: str | Path | None) -> list[tuple[Any, Where]]:
    """Every case, with where it lives: the repo's, each replaced by a server case of its name."""
    from evals.cases import load

    found: dict[str, tuple[Any, Where]] = {c.name: (c, "repo") for c in load()}
    folder = server_cases_dir(archive_path)
    if folder and folder.is_dir():
        found.update({c.name: (c, "server") for c in load(folder)})
    return sorted(found.values(), key=lambda item: item[0].name)


def summary(results: list[dict[str, Any]]) -> dict[str, float | None]:
    def mean(key: str) -> float | None:
        values = [r[key] for r in results if r.get(key) is not None]
        return round(sum(values) / len(values), 3) if values else None

    return {"precision": mean("precision"), "backed_as_written": mean("backed_as_written"), "recall": mean("recall")}


async def current_baseline(redis: Any) -> dict[str, Any] | None:
    """The baseline eval runs are compared with: one accepted in the admin panel, else the repo's."""
    raw = await redis.get(BASELINE_KEY)
    if raw:
        return {**json.loads(raw), "source": "server"}
    try:
        from evals.run import BASELINE
    except ImportError:  # evals not in this image
        return None
    if not BASELINE.exists():
        return None
    return {**json.loads(BASELINE.read_text()), "source": "repo"}


class EvalCase(BaseModel):
    name: str
    company: str
    sector: str
    pages: int
    lookups: int  # structured lookups saved with the case
    report_id: int | None
    where: Where


@router.get("/cases")
async def list_cases(request: Request) -> list[EvalCase]:
    return [
        EvalCase(
            name=c.name,
            company=c.company,
            sector=c.sector,
            pages=len(c.pages),
            lookups=len(c.lookups),
            report_id=c.report_id,
            where=where,
        )
        for c, where in all_cases(request.app.state.settings.archive_path)
    ]


@router.delete("/cases/{name}", status_code=204, responses={404: {}, 409: {}})
async def remove_case(name: str, request: Request) -> None:
    cases = {c.name: where for c, where in all_cases(request.app.state.settings.archive_path)}
    if name not in cases:
        raise HTTPException(404, "There's no such eval case.")
    if cases[name] == "repo":
        raise HTTPException(409, "This case is in the repo: remove it from backend/evals/cases/ and deploy.")
    folder = server_cases_dir(request.app.state.settings.archive_path)
    assert folder is not None  # a server case means there's a folder
    (folder / f"{name}.json").unlink(missing_ok=True)


class AcceptRun(BaseModel):
    at: str | None = None  # one eval run, by its time as on Performance
    last: int | None = Field(None, ge=2, le=10)  # or the mean of the latest runs (runs vary: steadier)


@router.post("/baseline", responses={404: {}, 409: {}, 422: {}})
async def accept_baseline(body: AcceptRun, request: Request) -> dict[str, Any]:
    redis = request.app.state.store.redis
    runs = [json.loads(r) for r in await redis.lrange(f"{PREFIX}evals:results", 0, -1)]  # newest first
    if body.last:
        chosen = runs[: body.last]
        if len(chosen) < body.last:
            raise HTTPException(409, f"There are only {len(chosen)} eval runs: run them {body.last} times first.")
        case_sets = {tuple(sorted(r["case"] for r in run["results"])) for run in chosen}
        if len(case_sets) > 1:
            raise HTTPException(
                409, f"The last {body.last} runs weren't on the same cases: run the evals again after changing the set."
            )
    elif body.at:
        chosen = [r for r in runs if r.get("at") == body.at][:1]
        if not chosen:
            raise HTTPException(404, "There's no such eval run.")
    else:
        raise HTTPException(422, "Say which run (at) or how many of the latest (last).")
    broken = sorted({f"{r['case']} ({run['at'][:10]})" for run in chosen for r in run["results"] if not r.get("ok")})
    if broken:
        raise HTTPException(409, f"A guarantee failed in {', '.join(broken)}: it can't be the baseline.")

    per_run = [summary(run["results"]) for run in chosen]

    def mean(key: str) -> float | None:
        values = [v for m in per_run if (v := m[key]) is not None]
        return round(sum(values) / len(values), 3) if values else None

    def when(run: dict[str, Any]) -> str:
        return f"{run['at'][:16].replace('T', ' ')} UTC"

    cases = len(chosen[0]["results"])
    note = (
        f"Accepted in the admin panel: the mean of the {len(chosen)} runs from {when(chosen[-1])} to "
        f"{when(chosen[0])}, {cases} cases."
        if len(chosen) > 1
        else f"Accepted in the admin panel from the run of {when(chosen[0])}, {cases} cases."
    )
    baseline = {
        "precision": mean("precision"),
        "backed_as_written": mean("backed_as_written"),
        "recall": mean("recall"),
        "results": chosen[0]["results"],
        "run_at": chosen[0]["at"],  # the newest run it's from
        "runs": len(chosen),
        "accepted_at": datetime.now(UTC).isoformat(),
        "note": note,
    }
    await redis.set(BASELINE_KEY, json.dumps(baseline))
    return {**baseline, "source": "server"}


@router.delete("/baseline", status_code=204)
async def reset_baseline(request: Request) -> None:
    await request.app.state.store.redis.delete(BASELINE_KEY)
