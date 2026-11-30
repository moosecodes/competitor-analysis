"""Run the pipeline from a terminal.

uv run python -m app.cli NVIDIA --out reports/nvidia.json   # local, no Redis needed
python -m app.cli NVIDIA --publish --featured               # in the worker container: seed the home page
"""

import asyncio
from pathlib import Path

import typer
from rich.console import Console

from app.config import get_settings
from app.pipeline.graph import PipelineError, run_analysis
from app.pipeline.services import build_services
from app.schemas import ProgressEvent, Report, slugify

console = Console(stderr=True)
cli = typer.Typer(add_completion=False)


def _print_event(event: ProgressEvent) -> None:
    style = {"started": "bold cyan", "progress": "dim", "completed": "green"}[event.status]
    console.print(f"[{style}]{event.step:>8} │ {event.message}[/{style}]")


@cli.command()
def main(
    company: str = typer.Argument(..., help="Company to analyze, e.g. NVIDIA"),
    out: Path | None = typer.Option(None, help="Write the report JSON to this file instead of stdout"),
    publish: bool = typer.Option(False, help="Store the report in Redis (REDIS_URL) so the site serves it"),
    featured: bool = typer.Option(False, help="With --publish: show it on the home page and never expire it"),
) -> None:
    settings = get_settings()
    try:
        report = asyncio.run(run_analysis(company, settings, build_services(settings), on_event=_print_event))
    except PipelineError as exc:
        console.print(f"[bold red]Error{f' during {exc.step}' if exc.step else ''}:[/bold red] {exc.message}")
        if exc.hint:
            console.print(f"[yellow]What to do:[/yellow] {exc.hint}")
        if exc.detail:
            console.print(f"[dim]Details: {exc.detail}[/dim]")
        raise typer.Exit(1) from exc

    if publish:
        asyncio.run(_publish(report, slugify(company), featured))
        console.print(f"[bold green]Published[/bold green] /r/{report.slug}" + (" (featured)" if featured else ""))

    payload = report.model_dump_json(indent=2)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload)
        console.print(f"[bold green]Saved[/bold green] {out}")
    elif not publish:
        print(payload)

    s = report.stats
    console.print(
        f"{len(report.sources)} sources cited · {s.research_rounds} research rounds · "
        f"{s.duration_seconds}s · {s.input_tokens:,} in / {s.output_tokens:,} out tokens"
    )
    if s.verification and (sentence := s.verification.sentence()):
        console.print(sentence)


async def _publish(report: Report, input_slug: str, featured: bool) -> None:
    from redis.asyncio import Redis

    from app.store import Store

    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        await Store(redis, settings).save_report(report, input_slug=input_slug, featured=featured)
    finally:
        await redis.aclose()


if __name__ == "__main__":
    cli()
