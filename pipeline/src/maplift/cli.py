"""Typer CLI entry point for the MapLift floorplan-to-3D compiler."""

from __future__ import annotations

import typer

app = typer.Typer(
    name="maplift",
    help="Compile 2D floorplan images into searchable 3D indoor navigation bundles.",
    no_args_is_help=True,
)


def _print_metrics_summary(metrics: dict, *, validation_ok: bool, warnings: int, errors: int) -> None:
    s1 = metrics.get("stage1", {})
    s2 = metrics.get("stage2", {})
    s3 = metrics.get("stage3", {})
    s4 = metrics.get("stage4", {})
    s5 = metrics.get("stage5", {})
    status = "VALID" if validation_ok else f"FAILED ({errors} errors)"
    typer.echo("\n=== MapLift Pipeline Summary ===")
    typer.echo(f"  Venue:        {metrics.get('venue_id')}")
    typer.echo(
        f"  Stage 1:      {s1.get('units_extracted', 0)} units "
        f"({s1.get('anchors', 0)} anchors, {s1.get('inline_units', 0)} inline, {s1.get('kiosks', 0)} kiosks) | "
        f"corridor={s1.get('corridor_area_px', 0):,} px"
    )
    typer.echo(
        f"  Stage 2:      vertices {s2.get('raw_vertices', 0):,} -> {s2.get('simplified_vertices', 0):,} "
        f"({s2.get('vertex_reduction_pct', 0.0)}% reduction)"
    )
    typer.echo(
        f"  Stage 3:      {s3.get('auto_labeled_pct', 0.0)}% auto | "
        f"{s3.get('needs_review_pct', 0.0)}% review | "
        f"{s3.get('missing_pct', 0.0)}% missing | "
        f"overrides={s3.get('hitl_override_count', 0)}"
    )
    typer.echo(
        f"  Stage 4:      skeleton={s4.get('skeleton_nodes', 0)} nodes, {s4.get('skeleton_edges', 0)} edges | "
        f"spurs_pruned={s4.get('spurs_pruned', 0)} | "
        f"coverage={s4.get('connected_unit_coverage_pct', 0.0)}%"
    )
    typer.echo(
        f"  Stage 5:      bundle_size={s5.get('bundle_size_kb', 0.0)} KB | "
        f"validation={status} ({warnings} warnings)"
    )
    typer.echo("================================")


@app.command()
def run(
    venue: str = typer.Argument(..., help="Venue slug (e.g., orchard-park)."),
) -> None:
    """Run Stages 1–5 end-to-end and emit static bundle + debug overlays."""
    from maplift.stages.stage1_extract import run_stage1
    from maplift.stages.stage2_vectorize import run_stage2
    from maplift.stages.stage3_labels import run_stage3
    from maplift.stages.stage4_graph import run_stage4
    from maplift.stages.stage5_export import run_stage5
    from maplift.validate import validate_venue_bundle

    typer.echo(f"[run] Compiling venue '{venue}' (Stages 1–5)...")
    run_stage1(venue)
    run_stage2(venue)
    run_stage3(venue)
    run_stage4(venue)
    s5_out = run_stage5(venue)
    report = validate_venue_bundle(s5_out.bundle_dir)

    _print_metrics_summary(
        s5_out.metrics,
        validation_ok=report.ok,
        warnings=len(report.warnings),
        errors=len(report.errors),
    )
    typer.echo(f"  bundle dir:   {s5_out.bundle_dir}")
    typer.echo(f"  metrics json: {s5_out.files['metrics']}")
    if not report.ok:
        for err in report.errors:
            typer.echo(f"  [ERROR] {err}", err=True)
        raise typer.Exit(code=1)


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
    from maplift.config import DEFAULT_DATA_DIR
    from maplift.stages.stage5_export import run_stage5

    out = run_stage5(venue)
    debug_dir = DEFAULT_DATA_DIR / "debug" / venue
    typer.echo(
        f"[stage5] {venue}: exported {out.unit_count} units, {out.opening_count} openings, "
        f"{out.amenity_count} amenities, {out.graph_node_count} nodes, {out.graph_edge_count} edges | "
        f"bundle_size={out.bundle_size_kb} KB | warnings={len(out.warnings)}"
    )
    typer.echo(f"  saved bundle: {out.bundle_dir}")
    typer.echo(f"  saved metrics:{out.files['metrics']}")
    typer.echo(f"  saved debug:  {debug_dir / '05_routing_validation.png'}")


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
    venue: str = typer.Argument(..., help="Venue slug or path to processed bundle directory."),
) -> None:
    """Validate exported GeoJSON geometry, IDs, and routing graph connectivity."""
    from maplift.validate import validate_venue_bundle

    report = validate_venue_bundle(venue)
    for warning in report.warnings:
        typer.echo(f"  [WARN] {warning}")
    for error in report.errors:
        typer.echo(f"  [ERROR] {error}", err=True)

    status = "VALID" if report.ok else "FAILED"
    typer.echo(
        f"[validate] {report.venue_id}: {status} "
        f"({len(report.errors)} errors, {len(report.warnings)} warnings) | "
        f"{report.bundle_dir}"
    )
    if not report.ok:
        raise typer.Exit(code=1)
