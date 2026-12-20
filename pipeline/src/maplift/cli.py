"""Typer CLI entry point for the MapLift floorplan-to-3D compiler."""

from __future__ import annotations

import typer

app = typer.Typer(
    name="maplift",
    help="Compile 2D floorplan images into searchable 3D indoor navigation bundles.",
    no_args_is_help=True,
)


def _not_implemented(command: str, venue: str, issue: str) -> None:
    typer.echo(
        f"[maplift] '{command}' for venue '{venue}' is scaffolded and not implemented yet ({issue})."
    )


@app.command()
def run(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stages 1–5 end-to-end and emit static bundle + debug overlays."""
    _not_implemented("run", venue, "Issue #11")


@app.command()
def stage1(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 1 (Stage1Adapter extraction) and save separated instance masks."""
    _not_implemented("stage1", venue, "Issues #3–#4")


@app.command()
def stage2(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 2 (0°/45°/90° polygonization and metric scaling)."""
    _not_implemented("stage2", venue, "Issue #5")


@app.command()
def stage3(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 3 (local RapidOCR label extraction and overrides merge)."""
    _not_implemented("stage3", venue, "Issues #7–#8")


@app.command()
def stage4(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 4 (corridor skeletonization, doorway snapping, routing graph)."""
    _not_implemented("stage4", venue, "Issue #10")


@app.command()
def stage5(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 5 (IMDF-inspired GeoJSON + routing_graph.json export)."""
    _not_implemented("stage5", venue, "Issue #11")


@app.command()
def review(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Launch the local browser HITL review UI for editing overrides.yaml."""
    _not_implemented("review", venue, "Issue #9")


@app.command()
def validate(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Validate exported GeoJSON geometry, IDs, and routing graph connectivity."""
    _not_implemented("validate", venue, "Issue #11")
