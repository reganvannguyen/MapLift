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
    from maplift.config import DEFAULT_DATA_DIR
    from maplift.debug import debug_filename
    from maplift.stages.stage1_extract import compute_stage1_metrics, run_stage1

    results = run_stage1(venue)
    multi = len(results) > 1
    for level_id, (output, npz_path, meta_path) in results.items():
        m = compute_stage1_metrics(output)
        debug_dir = DEFAULT_DATA_DIR / "debug" / venue
        typer.echo(
            f"[stage1] {venue} / {level_id}: "
            f"{m['units_extracted']} units "
            f"({m['anchors']} anchors, {m['inline_units']} inline, {m['kiosks']} kiosks), "
            f"corridor={m['corridor_area_px']} px, "
            f"entrances={m['entrance_candidates']}, pois={m['poi_candidates']}"
        )
        typer.echo(f"  saved arrays: {npz_path}")
        typer.echo(f"  saved meta:   {meta_path}")
        typer.echo(
            f"  saved debug:  {debug_dir / debug_filename(level_id, '01_palette_clusters.png', multi_level=multi)}"
        )
        typer.echo(
            f"  saved debug:  {debug_dir / debug_filename(level_id, '01_instances_and_corridor.png', multi_level=multi)}"
        )


@app.command()
def stage2(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 2 (0°/45°/90° polygonization and metric scaling)."""
    from maplift.config import DEFAULT_DATA_DIR
    from maplift.debug import debug_filename
    from maplift.stages.stage2_vectorize import compute_stage2_metrics, run_stage2

    results = run_stage2(venue)
    multi = len(results) > 1
    for level_id, (output, out_path) in results.items():
        m = compute_stage2_metrics(output)
        debug_dir = DEFAULT_DATA_DIR / "debug" / venue
        typer.echo(
            f"[stage2] {venue} / {level_id}: "
            f"{len(output.units)} units (dropped {output.dropped_slivers} slivers), "
            f"vertices {m['raw_vertices']} -> {m['simplified_vertices']} "
            f"({m['vertex_reduction_pct']}% reduction), "
            f"bounds={output.bounds_m[2]}x{output.bounds_m[3]} m"
        )
        typer.echo(f"  saved vectors: {out_path}")
        typer.echo(
            f"  saved debug:   {debug_dir / debug_filename(level_id, '02_vector_polygons.png', multi_level=multi)}"
        )


@app.command()
def stage3(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 3 (local RapidOCR label extraction and overrides merge)."""
    from maplift.config import DEFAULT_DATA_DIR
    from maplift.debug import debug_filename
    from maplift.stages.stage3_labels import compute_stage3_metrics, run_stage3

    results = run_stage3(venue)
    multi = len(results) > 1
    for level_id, (output, out_path) in results.items():
        m = compute_stage3_metrics(output)
        debug_dir = DEFAULT_DATA_DIR / "debug" / venue
        typer.echo(
            f"[stage3] {venue} / {level_id}: "
            f"{len(output.units)} units — "
            f"{m['auto_labeled_pct']}% confident, "
            f"{m['needs_review_pct']}% review, "
            f"{m['missing_pct']}% missing | "
            f"overrides={m['hitl_override_count']} "
            f"(ignored={m['ignored_count']}, merged={m['merged_count']})"
        )
        typer.echo(f"  saved labels: {out_path}")
        typer.echo(
            f"  saved debug:  {debug_dir / debug_filename(level_id, '03_ocr_review_overlay.png', multi_level=multi)}"
        )


@app.command()
def stage4(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 4 (corridor skeletonization, doorway snapping, routing graph)."""
    from maplift.config import DEFAULT_DATA_DIR
    from maplift.debug import debug_filename
    from maplift.stages.stage4_graph import compute_stage4_metrics, run_stage4

    results = run_stage4(venue)
    multi = len(results) > 1
    for level_id, (output, out_path) in results.items():
        m = compute_stage4_metrics(output)
        debug_dir = DEFAULT_DATA_DIR / "debug" / venue
        typer.echo(
            f"[stage4] {venue} / {level_id}: "
            f"skeleton={m['skeleton_nodes']} nodes, {m['skeleton_edges']} edges | "
            f"spurs_pruned={m['spurs_pruned']} | "
            f"coverage={m['connected_unit_coverage_pct']}% | "
            f"openings={len(output.openings)} | "
            f"exterior_only={len(output.exterior_only_unit_ids)} | "
            f"warnings={len(output.warnings)}"
        )
        typer.echo(f"  saved graph:  {out_path}")
        typer.echo(
            f"  saved debug:  {debug_dir / debug_filename(level_id, '04_skeleton_and_doors.png', multi_level=multi)}"
        )


@app.command()
def stage5(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stage 5 (IMDF-inspired GeoJSON + routing_graph.json export)."""
    _not_implemented("stage5", venue, "Issue #11")


@app.command()
def review(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
    host: str = typer.Option("127.0.0.1", help="Host interface to bind."),
    port: int = typer.Option(8765, help="Local port for the review UI."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not auto-open the browser."),
) -> None:
    """Launch the local browser HITL review UI for editing overrides.yaml."""
    from maplift.review import serve_review_ui

    serve_review_ui(venue, host=host, port=port, open_browser=not no_browser)


@app.command()
def validate(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Validate exported GeoJSON geometry, IDs, and routing graph connectivity."""
    _not_implemented("validate", venue, "Issue #11")
