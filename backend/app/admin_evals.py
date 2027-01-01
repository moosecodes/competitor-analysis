"""The eval set, managed from the admin panel (admin only, like all /api/admin).

  GET    /api/admin/evals/cases          every case, where it lives, and its latest measured figures
  GET    /api/admin/evals/cases/{name}   one case in full: its pages (with a preview) and lookups
  PATCH  /api/admin/evals/cases/{name}   edits a case (company, website, sector, rivals, drops pages)
  POST   /api/admin/evals/cases/{name}/exclude   leaves any case out of runs, until included again
  POST   /api/admin/evals/cases/{name}/restore   includes an excluded case in runs again
  POST   /api/admin/evals/cases/{name}/revert    a repo case edited here goes back to the repo's
  DELETE /api/admin/evals/cases/{name}   deletes a case added here for good (a repo case can't
                                         be: it's in the image; exclude it instead)
  (Adding cases: Server tasks → Add to evals, from report ids.)
  POST   /api/admin/evals/baseline       {last: 3}: the mean of the latest runs becomes the baseline;
                                         {at}: one run's figures do
  DELETE /api/admin/evals/baseline       back to the repo's baseline (backend/evals/baseline.json)

Cases come from two places: the repo (backend/evals/cases/, in the image) and the server
(`eval-cases/` next to the archive, where Server tasks → Add to evals writes them). A server
case with a repo case's name replaces it, since it's the newer export (or an edit made here). A
repo case can't be deleted on the server (it's in the image). Any case can be excluded: its name
goes in `eval-cases/excluded.txt`, and runs skip it until it's included again. Each action has its
own endpoint, so the page never has to explain one button that does three things. The baseline accepted
here is kept in Redis (`evals:baseline`, no expiry, so the nightly backup keeps it) and is used
instead of the repo's until it's reset.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.access import ADMIN_ONLY
from app.store import PREFIX
from app.websites import normalize_website

router = APIRouter(prefix="/api/admin/evals", dependencies=ADMIN_ONLY)

CASES_DIR = "eval-cases"  # under the archive's folder: where cases added on the server go
BASELINE_KEY = f"{PREFIX}evals:baseline"

Where = Literal["repo", "server"]
EXCLUDED = "excluded.txt"  # in the server's cases folder: repo cases left out of runs, one name a line


def server_cases_dir(archive_path: str | Path | None) -> Path | None:
    return Path(archive_path).parent / CASES_DIR if archive_path else None


def excluded(archive_path: str | Path | None) -> set[str]:
    folder = server_cases_dir(archive_path)
    path = folder / EXCLUDED if folder else None
    if not path or not path.exists():
        return set()
    return {line.strip() for line in path.read_text().splitlines() if line.strip()}


def set_excluded(archive_path: str | Path | None, name: str, exclude: bool) -> None:
    folder = server_cases_dir(archive_path)
    if folder is None:
        raise HTTPException(409, "The server has no archive folder to keep the eval set's changes in.")
    names = excluded(archive_path)
    names = names | {name} if exclude else names - {name}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / EXCLUDED).write_text("".join(f"{n}\n" for n in sorted(names)))


def all_cases(archive_path: str | Path | None, *, with_excluded: bool = False) -> list[tuple[Any, Where]]:
    """Every case the runs use, with where it lives: the repo's, each replaced by a server case
    of its name, less the excluded (with_excluded: those too, for the eval set's page)."""
    from evals.cases import load

    found: dict[str, tuple[Any, Where]] = {c.name: (c, "repo") for c in load()}
    folder = server_cases_dir(archive_path)
    if folder and folder.is_dir():
        found.update({c.name: (c, "server") for c in load(folder)})
    if not with_excluded:
        for name in excluded(archive_path):
            found.pop(name, None)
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


class LastMeasured(BaseModel):
    """A case's figures in the latest eval run that had it."""

    at: str
    ok: bool
    precision: float | None = None
    recall: float | None = None
    backed_as_written: float | None = None
    claims: int | None = None


class EvalCase(BaseModel):
    name: str
    company: str
    website: str | None = None
    sector: str
    min_rivals: int = 2
    pages: int
    lookups: int  # structured lookups saved with the case
    report_id: int | None
    where: Where
    in_repo: bool = False  # the repo has a case of this name (a server one replaces it)
    excluded: bool = False  # left out of runs until restored
    last: LastMeasured | None = None


class EvalPage(BaseModel):
    title: str
    url: str
    chars: int
    preview: str  # the start of its text


class EvalCaseDetail(EvalCase):
    page_list: list[EvalPage]
    lookup_names: list[str]


def _repo_names() -> set[str]:
    from evals.cases import load

    return {c.name for c in load()}


async def _last_measured(redis: Any) -> dict[str, LastMeasured]:
    out: dict[str, LastMeasured] = {}
    for raw in await redis.lrange(f"{PREFIX}evals:results", 0, -1):  # newest first
        run = json.loads(raw)
        for r in run.get("results") or []:
            if r.get("case") and r["case"] not in out:
                out[r["case"]] = LastMeasured(
                    at=run["at"],
                    ok=bool(r.get("ok")),
                    precision=r.get("precision"),
                    recall=r.get("recall"),
                    backed_as_written=r.get("backed_as_written"),
                    claims=r.get("claims"),
                )
    return out


def _summary(c: Any, where: Where, repo: set[str], out: set[str], last: dict[str, LastMeasured]) -> dict[str, Any]:
    return {
        "name": c.name,
        "company": c.company,
        "website": c.website,
        "sector": c.sector,
        "min_rivals": c.min_rivals,
        "pages": len(c.pages),
        "lookups": len(c.lookups),
        "report_id": c.report_id,
        "where": where,
        "in_repo": c.name in repo,
        "excluded": c.name in out,
        "last": last.get(c.name),
    }


def _find(request: Request, name: str) -> tuple[Any, Where]:
    for c, where in all_cases(request.app.state.settings.archive_path, with_excluded=True):
        if c.name == name:
            return c, where
    raise HTTPException(404, "There's no such eval case.")


@router.get("/cases")
async def list_cases(request: Request) -> list[EvalCase]:
    path = request.app.state.settings.archive_path
    repo, out = _repo_names(), excluded(path)
    last = await _last_measured(request.app.state.store.redis)
    return [EvalCase(**_summary(c, where, repo, out, last)) for c, where in all_cases(path, with_excluded=True)]


@router.get("/cases/{name}", responses={404: {}})
async def get_case(name: str, request: Request) -> EvalCaseDetail:
    case, where = _find(request, name)
    path = request.app.state.settings.archive_path
    last = await _last_measured(request.app.state.store.redis)
    return EvalCaseDetail(
        **_summary(case, where, _repo_names(), excluded(path), last),
        page_list=[
            EvalPage(
                title=p.get("title", ""),
                url=p.get("url", ""),
                chars=len(p.get("text", "")),
                preview=p.get("text", "")[:400],
            )
            for p in case.pages
        ],
        lookup_names=sorted(case.lookups),
    )


class CaseEdit(BaseModel):
    company: str | None = Field(None, min_length=1, max_length=200)
    website: str | None = Field(None, max_length=200)  # "" for none
    sector: str | None = Field(None, min_length=1, max_length=200)
    min_rivals: int | None = Field(None, ge=1, le=10)
    drop_pages: list[str] = Field(default_factory=list, max_length=500)  # by url


MIN_PAGES = 3  # fewer, and the replayed research has too little to find


@router.patch("/cases/{name}", responses={404: {}, 409: {}, 422: {}})
async def edit_case(name: str, body: CaseEdit, request: Request) -> EvalCaseDetail:
    """Edits a case. It's saved in the server's cases folder, so a repo case edited here is
    replaced by the edit (Remove goes back to the repo's). An edit changes what the runs measure:
    runs before and after it aren't on the same case."""
    from evals.cases import save

    case, _ = _find(request, name)
    folder = server_cases_dir(request.app.state.settings.archive_path)
    if folder is None:
        raise HTTPException(409, "The server has no archive folder to keep the eval set's changes in.")
    update: dict[str, Any] = {}
    # Normalized first, then validated: whitespace alone isn't a name, and a website is its host
    # (the same parser the app's own forms use), never a path or a query.
    if body.company is not None:
        if not (company := " ".join(body.company.split())):
            raise HTTPException(422, "Enter the company's name.")
        update["company"] = company
    if body.website is not None:
        if body.website.strip():
            try:
                update["website"] = normalize_website(body.website)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        else:
            update["website"] = None
    if body.sector is not None:
        if not (sector := " ".join(body.sector.split())):
            raise HTTPException(422, "Enter the company's sector.")
        update["sector"] = sector
    if body.min_rivals is not None:
        update["min_rivals"] = body.min_rivals
    if body.drop_pages:
        unknown = set(body.drop_pages) - {p["url"] for p in case.pages}
        if unknown:
            raise HTTPException(422, f"The case has no page {sorted(unknown)[0]}.")
        kept = [p for p in case.pages if p["url"] not in set(body.drop_pages)]
        if len(kept) < MIN_PAGES:
            raise HTTPException(422, f"A case needs at least {MIN_PAGES} pages.")
        update["pages"] = kept
    if not update:
        raise HTTPException(422, "Nothing to change.")
    edited = case.model_copy(update=update)
    # The case's must-have facts each come from one of its saved pages: an edit that drops the
    # only source of a required fact would leave the judge asking for what the research can't find.
    from evals import must_have

    listed = must_have.for_case(name)
    if listed is not None and (broken := must_have.problems(listed, edited)):
        raise HTTPException(
            422,
            "That would break the case's must-have facts: "
            + "; ".join(broken[:3])
            + ". Edit evals/must_have/ first, or keep those pages.",
        )
    save(edited, folder)
    return await get_case(name, request)


def _server_file(request: Request, name: str) -> Path:
    folder = server_cases_dir(request.app.state.settings.archive_path)
    assert folder is not None  # a server case means there's a folder
    return folder / f"{name}.json"


@router.delete("/cases/{name}", status_code=204, responses={404: {}, 409: {}})
async def delete_case(name: str, request: Request) -> None:
    """Deletes a case added here, for good. A repo case is in the image: exclude it instead; an
    edited repo case: revert it."""
    _, where = _find(request, name)
    if where != "server" or name in _repo_names():
        raise HTTPException(409, "This case is in the repo, so it can't be deleted here: exclude it instead.")
    _server_file(request, name).unlink(missing_ok=True)
    set_excluded(request.app.state.settings.archive_path, name, False)  # nothing left to exclude


@router.post("/cases/{name}/revert", status_code=204, responses={404: {}, 409: {}})
async def revert_case(name: str, request: Request) -> None:
    """A repo case edited here goes back to the repo's version."""
    _, where = _find(request, name)
    if where != "server" or name not in _repo_names():
        raise HTTPException(409, "This case has no edits to revert: it's the repo's, or was added here.")
    _server_file(request, name).unlink(missing_ok=True)


@router.post("/cases/{name}/exclude", status_code=204, responses={404: {}, 409: {}})
async def exclude_case(name: str, request: Request) -> None:
    """Leaves a case out of runs (kept, and listed), until it's included again."""
    _find(request, name)
    set_excluded(request.app.state.settings.archive_path, name, True)


@router.post("/cases/{name}/restore", status_code=204, responses={404: {}})
async def restore_case(name: str, request: Request) -> None:
    """Includes an excluded case in runs again."""
    _find(request, name)
    set_excluded(request.app.state.settings.archive_path, name, False)


class AcceptRun(BaseModel):
    at: str | None = None  # one eval run, by its time as on Performance
    last: int | None = Field(None, ge=2, le=10)  # or the mean of the latest runs (runs vary: steadier)


@router.post("/baseline", responses={404: {}, 409: {}, 422: {}})
async def accept_baseline(body: AcceptRun, request: Request) -> dict[str, Any]:
    redis = request.app.state.store.redis
    runs = [json.loads(r) for r in await redis.lrange(f"{PREFIX}evals:results", 0, -1)]  # newest first
    runs = [r for r in runs if not r.get("subset")]  # only runs on every case make a baseline
    if body.last:
        chosen = runs[: body.last]
        if len(chosen) < body.last:
            raise HTTPException(
                409, f"There are only {len(chosen)} eval runs on every case: run them {body.last} times first."
            )
        case_sets = {tuple(sorted(r["case"] for r in run["results"])) for run in chosen}
        if len(case_sets) > 1:
            raise HTTPException(
                409, f"The last {body.last} runs weren't on the same cases: run the evals again after changing the set."
            )
    elif body.at:
        chosen = [r for r in runs if r.get("at") == body.at][:1]
        if not chosen:
            raise HTTPException(
                404, "There's no such eval run on every case (a development run can't be the baseline)."
            )
    else:
        raise HTTPException(422, "Say which run (at) or how many of the latest (last).")
    broken = sorted({f"{r['case']} ({run['at'][:10]})" for run in chosen for r in run["results"] if not r.get("ok")})
    if broken:
        raise HTTPException(409, f"A guarantee failed in {', '.join(broken)}: it can't be the baseline.")
    unjudged = sorted(
        {f"{r['case']} ({run['at'][:10]})" for run in chosen for r in run["results"] if r.get("judge_failures")}
    )
    if unjudged:
        raise HTTPException(
            409, f"The judge failed on {', '.join(unjudged)}: the run is incomplete, so it can't be the baseline."
        )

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
    by_case: dict[str, dict[str, float | None]] = {}  # each case's means: what a development run is compared with
    for name in sorted({r["case"] for run in chosen for r in run["results"]}):
        by_case[name] = summary([r for run in chosen for r in run["results"] if r["case"] == name])
    baseline = {
        "precision": mean("precision"),
        "backed_as_written": mean("backed_as_written"),
        "recall": mean("recall"),
        "results": chosen[0]["results"],
        "by_case": by_case,
        "run_at": chosen[0]["at"],  # the newest run it's from
        "run_ats": [run["at"] for run in chosen],  # every run it's from: their claims make the paired guard
        "runs": len(chosen),
        "accepted_at": datetime.now(UTC).isoformat(),
        "note": note,
    }
    await redis.set(BASELINE_KEY, json.dumps(baseline))
    return {**baseline, "source": "server"}


@router.delete("/baseline", status_code=204)
async def reset_baseline(request: Request) -> None:
    await request.app.state.store.redis.delete(BASELINE_KEY)


@router.get("/history")
async def history(request: Request) -> dict[str, Any]:
    """Admin → Model quality: the benchmark over time and every experiment. The repo's history
    (backend/evals/history/, in the image) with the server's runs not yet merged into it, each run
    summarised as RESULTS.md shows it."""
    try:
        from evals.history import RUNS, groups_of, load, load_experiments, release_summaries, summarize_run
    except ImportError:  # evals not in this image
        return {"runs": [], "releases": [], "experiments": [], "target": None}
    runs = load(RUNS)
    known = {r["at"] for r in runs}
    redis = request.app.state.store.redis
    server = [json.loads(r) for r in await redis.lrange(f"{PREFIX}evals:results", 0, -1)]
    runs += [{**summarize_run(r), "server": True} for r in reversed(server) if r.get("at") not in known]
    runs.sort(key=lambda r: r["at"])
    record = load_experiments()
    comparable = {id(r) for rs in groups_of(runs).values() for r in rs}
    return {
        "runs": [{**r, "comparable": id(r) in comparable} for r in runs],
        "releases": release_summaries(runs),
        "experiments": record.get("experiments", []),
        "target": record.get("target"),
    }
