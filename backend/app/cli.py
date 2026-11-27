"""Run the pipeline from a terminal: `uv run python -m app.cli NVIDIA --out reports/nvidia.json`."""

import asyncio
from pathlib import Path

import typer
from rich.console import Console

from app.config import get_settings
from app.pipeline.graph import PipelineError, run_analysis
from app.pipeline.services import build_services
from app.schemas import ProgressEvent

console = Console(stderr=True)
cli = typer.Typer(add_completion=False)


def _print_event(event: ProgressEvent) -> None:
    style = {"started": "bold cyan", "progress": "dim", "completed": "green"}[event.status]
    console.print(f"[{style}]{event.step:>8} │ {event.message}[/{style}]")


@cli.command()
def main(
    company: str = typer.Argument(..., help="Company to analyze, e.g. NVIDIA"),
    out: Path | None = typer.Option(None, help="Write the report JSON to this file instead of stdout"),
) -> None:
    settings = get_settings()
    try:
        report = asyncio.run(run_analysis(company, settings, build_services(settings), on_event=_print_event))
    except PipelineError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    payload = report.model_dump_json(indent=2)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload)
        console.print(f"[bold green]Saved[/bold green] {out}")
    else:
        print(payload)

    s = report.stats
    console.print(
        f"{len(report.sources)} sources cited · {s.research_rounds} research rounds · "
        f"{s.duration_seconds}s · {s.input_tokens:,} in / {s.output_tokens:,} out tokens"
    )


if __name__ == "__main__":
    cli()
