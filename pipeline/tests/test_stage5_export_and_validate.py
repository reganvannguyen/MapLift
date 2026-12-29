"""Unit tests for Stage 5 static bundle exporter, validator, debug overlay, and CLI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from shapely.geometry import Polygon, box
from typer.testing import CliRunner

from maplift.cli import app
from maplift.config import LevelConfig, VenueConfig
from maplift.debug import HEADER_HEIGHT, render_stage5_debug
from maplift.models import GeoAnchor, GraphEdge, GraphNode, RoutingGraph, VenueManifest
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output
from maplift.stages.stage4_graph import OpeningCandidate, SnappedAmenity, Stage4Output
from maplift.stages.stage5_export import export_venue_bundle
from maplift.validate import validate_venue_bundle


def _build_synthetic_stage_outputs() -> tuple[VenueConfig, Stage3Output, Stage4Output]:
    config = VenueConfig(
        venue_id="demo-mall",
        name="Demo Mall",
        adapter="colored_directory",
        meters_per_pixel=0.5,
        geo_anchor=GeoAnchor(lat=49.88, lon=-119.44, bearing_deg=0.0),
        levels=[
            LevelConfig(
                level_id="demo-mall-l1",
                name="Main Floor",
                short_name="L1",
                ordinal=0,
                elevation_m=0.0,
                ceiling_height_m=4.5,
                image="data/raw/dummy.png",
            )
        ],
    )

    anchor = LabeledUnit(
        instance_id=1,
        kind="anchor",
        category="anchor",
        parent_instance_id=None,
        area_m2=400.0,
        geometry_m=box(10.0, 20.0, 30.0, 40.0),
        label_point_m=(20.0, 30.0),
        label_point_px=(40.0, 60.0),
        name="Sport Chek",
        confidence=0.95,
        source="manual_override",
        review_status="verified",
    )
    inline = LabeledUnit(
        instance_id=2,
        kind="inline",
        category="inline",
        parent_instance_id=1,
        area_m2=100.0,
        geometry_m=box(35.0, 20.0, 45.0, 30.0),
        label_point_m=(40.0, 25.0),
        label_point_px=(80.0, 70.0),
        name="Starbucks",
        confidence=0.92,
        source="ocr",
        review_status="confident",
    )
    kiosk = LabeledUnit(
        instance_id=3,
        kind="kiosk",
        category="kiosk",
        parent_instance_id=None,
        area_m2=16.0,
        geometry_m=box(22.0, 12.0, 26.0, 16.0),
        label_point_m=(24.0, 14.0),
        label_point_px=(48.0, 92.0),
        name="Starbucks",  # Intentional duplicate name to test slug deduplication.
        confidence=0.72,
        source="nearby_label",
        review_status="needs_review",
    )
    exterior = LabeledUnit(
        instance_id=4,
        kind="inline",
        category="inline",
        parent_instance_id=None,
        area_m2=64.0,
        geometry_m=box(55.0, 40.0, 63.0, 48.0),
        label_point_m=(59.0, 44.0),
        label_point_px=(118.0, 32.0),
        name="Exterior Clinic",
        confidence=0.88,
        source="ocr",
        review_status="confident",
    )

    corridor = Polygon([(5.0, 5.0), (50.0, 5.0), (50.0, 19.0), (5.0, 19.0)])
    s3 = Stage3Output(
        venue_id="demo-mall",
        level_id="demo-mall-l1",
        source_image_shape=(120, 160),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 80.0, 60.0),
        units=[anchor, inline, kiosk, exterior],
        corridor_geometry_m=corridor,
        entrances=[],
        pois=[],
        hitl_override_count=1,
        ignored_count=0,
        merged_count=0,
    )

    # Main connected component + one stray detached pocket to test export hygiene.
    nodes = [
        GraphNode(id="n-0001", level_id="demo-mall-l1", ordinal=0, x=8.0, y=12.0, kind="corridor"),
        GraphNode(id="n-0002", level_id="demo-mall-l1", ordinal=0, x=24.0, y=12.0, kind="corridor"),
        GraphNode(id="n-0003", level_id="demo-mall-l1", ordinal=0, x=40.0, y=12.0, kind="corridor"),
        GraphNode(id="n-0004", level_id="demo-mall-l1", ordinal=0, x=20.0, y=20.0, kind="opening", ref_id="open-u1-1"),
        GraphNode(id="n-0005", level_id="demo-mall-l1", ordinal=0, x=40.0, y=20.0, kind="opening", ref_id="open-u2-1"),
        GraphNode(id="n-0006", level_id="demo-mall-l1", ordinal=0, x=24.0, y=16.0, kind="opening", ref_id="open-u3-1"),
        GraphNode(id="n-0007", level_id="demo-mall-l1", ordinal=0, x=5.0, y=12.0, kind="entrance", ref_id="open-ent-1"),
        GraphNode(id="n-0008", level_id="demo-mall-l1", ordinal=0, x=46.0, y=12.0, kind="amenity", ref_id="amen-1"),
        # Stray disconnected pocket.
        GraphNode(id="n-9901", level_id="demo-mall-l1", ordinal=0, x=70.0, y=50.0, kind="corridor"),
        GraphNode(id="n-9902", level_id="demo-mall-l1", ordinal=0, x=72.0, y=50.0, kind="opening", ref_id="open-stray"),
    ]
    edges = [
        GraphEdge(source="n-0001", target="n-0002", weight_m=16.0, kind="corridor"),
        GraphEdge(source="n-0002", target="n-0003", weight_m=16.0, kind="corridor"),
        GraphEdge(source="n-0002", target="n-0004", weight_m=8.944, kind="door_connector"),
        GraphEdge(source="n-0003", target="n-0005", weight_m=8.0, kind="door_connector"),
        GraphEdge(source="n-0002", target="n-0006", weight_m=4.0, kind="door_connector"),
        GraphEdge(source="n-0001", target="n-0007", weight_m=3.0, kind="door_connector"),
        GraphEdge(source="n-0003", target="n-0008", weight_m=6.0, kind="door_connector"),
        GraphEdge(source="n-9901", target="n-9902", weight_m=2.0, kind="door_connector"),
    ]
    s4 = Stage4Output(
        venue_id="demo-mall",
        level_id="demo-mall-l1",
        ordinal=0,
        source_image_shape=(120, 160),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 80.0, 60.0),
        routing_graph=RoutingGraph(venue_id="demo-mall", nodes=nodes, edges=edges),
        openings=[
            OpeningCandidate("open-u1-1", "demo-mall-l1", 0, "door", None, [], 1, 20.0, 20.0, "n-0004", 8.944),
            OpeningCandidate("open-u2-1", "demo-mall-l1", 0, "door", None, [], 2, 40.0, 20.0, "n-0005", 8.0),
            OpeningCandidate("open-u3-1", "demo-mall-l1", 0, "door", None, [], 3, 24.0, 16.0, "n-0006", 4.0),
            OpeningCandidate("open-ent-1", "demo-mall-l1", 0, "entrance", "West Entrance", [], None, 5.0, 12.0, "n-0007", 3.0),
            OpeningCandidate("open-ent-2", "demo-mall-l1", 0, "entrance", "Far Gate", [], None, 79.0, 59.0, None, 40.0),
            OpeningCandidate("open-stray", "demo-mall-l1", 0, "door", None, [], 4, 72.0, 50.0, "n-9902", 2.0),
        ],
        amenities=[
            SnappedAmenity("amen-1", "demo-mall-l1", 0, "restroom", "Restroom", 46.0, 12.0, "n-0008", 6.0),
        ],
        exterior_only_unit_ids=[4],
        disconnected_node_ids=["n-9902"],
        warnings=[],
        skeleton_nodes=4,
        skeleton_edges=3,
        spurs_pruned=2,
        connected_unit_coverage_pct=75.0,
    )
    return config, s3, s4


def _export_synthetic(tmp_path: Path) -> Path:
    cfg, s3, s4 = _build_synthetic_stage_outputs()
    out = export_venue_bundle(
        cfg,
        {"demo-mall-l1": s3},
        {"demo-mall-l1": s4},
        data_dir=tmp_path,
        stage1_metrics_by_level={
            "demo-mall-l1": {
                "units_extracted": 4,
                "anchors": 1,
                "inline_units": 2,
                "kiosks": 1,
                "entrance_candidates": 2,
                "poi_candidates": 1,
                "corridor_area_px": 2520,
            }
        },
        stage2_metrics_by_level={
            "demo-mall-l1": {"raw_vertices": 200, "simplified_vertices": 40}
        },
    )
    return out.bundle_dir


def test_stage5_export_bundle_schema_metrics_and_validation(tmp_path: Path) -> None:
    cfg, s3, s4 = _build_synthetic_stage_outputs()
    out = export_venue_bundle(
        cfg,
        {"demo-mall-l1": s3},
        {"demo-mall-l1": s4},
        data_dir=tmp_path,
        stage1_metrics_by_level={
            "demo-mall-l1": {
                "units_extracted": 4,
                "anchors": 1,
                "inline_units": 2,
                "kiosks": 1,
                "entrance_candidates": 2,
                "poi_candidates": 1,
                "corridor_area_px": 2520,
            }
        },
        stage2_metrics_by_level={
            "demo-mall-l1": {"raw_vertices": 200, "simplified_vertices": 40}
        },
    )

    expected_files = {
        "manifest.json",
        "venue.geojson",
        "building.geojson",
        "level.geojson",
        "unit.geojson",
        "opening.geojson",
        "amenity.geojson",
        "routing_graph.json",
        "metrics.json",
    }
    assert expected_files.issubset({p.name for p in out.bundle_dir.iterdir()})

    manifest = VenueManifest.model_validate_json((out.bundle_dir / "manifest.json").read_text())
    graph = RoutingGraph.model_validate_json((out.bundle_dir / "routing_graph.json").read_text())
    assert manifest.venue_id == "demo-mall"
    assert len(graph.nodes) == 8  # Stray pocket (n-9901, n-9902) dropped!
    assert out.warnings

    level_fc = json.loads((out.bundle_dir / "level.geojson").read_text())
    assert level_fc["features"][0]["properties"]["walkable_area"]["type"] == "MultiPolygon"

    unit_fc = json.loads((out.bundle_dir / "unit.geojson").read_text())
    unit_ids = [f["properties"]["id"] for f in unit_fc["features"]]
    assert len(unit_ids) == len(set(unit_ids)) == 4
    assert "unit-starbucks" in unit_ids and "unit-starbucks-2" in unit_ids

    opening_fc = json.loads((out.bundle_dir / "opening.geojson").read_text())
    opening_ids = {f["properties"]["id"] for f in opening_fc["features"]}
    assert len(opening_fc["features"]) == 4  # 3 doors + 1 snapped entrance; stray & far dropped
    assert all(f["properties"]["graph_node_id"] for f in opening_fc["features"])

    amenity_fc = json.loads((out.bundle_dir / "amenity.geojson").read_text())
    amenity_ids = {f["properties"]["id"] for f in amenity_fc["features"]}

    # GraphNode.ref_id must match final exported GeoJSON slug IDs.
    for node in graph.nodes:
        if node.kind in ("opening", "entrance"):
            assert node.ref_id in opening_ids
        elif node.kind == "amenity":
            assert node.ref_id in amenity_ids

    metrics = json.loads((out.bundle_dir / "metrics.json").read_text())
    assert {"stage1", "stage2", "stage3", "stage4", "stage5"}.issubset(metrics.keys())
    assert metrics["stage2"]["vertex_reduction_pct"] == 80.0
    assert metrics["stage4"]["connected_unit_coverage_pct"] == 75.0
    assert metrics["stage5"]["bundle_size_kb"] > 0.0

    report = validate_venue_bundle(out.bundle_dir)
    assert report.ok, f"Unexpected validation errors: {report.errors}"
    assert any("unit-exterior-clinic" in w for w in report.warnings)


def _copy_bundle(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst


@pytest.mark.parametrize(
    "mutator,expected_substr",
    [
        ("bad_scale", "meters_per_pixel"),
        ("out_of_bounds", "bounds_m"),
        ("invalid_poly", "is_valid"),
        ("dup_unit_id", "Duplicate feature id"),
        ("dup_node_id", "Duplicate routing_graph node id"),
        ("dangling_opening_unit", "unit_id"),
        ("dangling_opening_node", "graph_node_id"),
        ("dangling_edge_target", "not found in nodes"),
        ("dangling_parent_unit", "parent_unit_id"),
        ("disconnected_opening", "Disconnected"),
        ("negative_weight", "negative weight_m"),
    ],
)
def test_validate_catches_every_broken_invariant(
    tmp_path: Path,
    mutator: str,
    expected_substr: str,
) -> None:
    clean = _export_synthetic(tmp_path / "src")
    bad = _copy_bundle(clean, tmp_path / mutator)

    if mutator == "bad_scale":
        p = bad / "manifest.json"
        d = json.loads(p.read_text())
        d["meters_per_pixel"] = 0.0
        p.write_text(json.dumps(d))
    elif mutator == "out_of_bounds":
        p = bad / "routing_graph.json"
        d = json.loads(p.read_text())
        d["nodes"][0]["x"] = 999.0
        p.write_text(json.dumps(d))
    elif mutator == "invalid_poly":
        p = bad / "unit.geojson"
        d = json.loads(p.read_text())
        d["features"][0]["geometry"] = {
            "type": "Polygon",
            "coordinates": [[[10, 20], [30, 40], [30, 20], [10, 40], [10, 20]]],
        }
        p.write_text(json.dumps(d))
    elif mutator == "dup_unit_id":
        p = bad / "unit.geojson"
        d = json.loads(p.read_text())
        d["features"][1]["properties"]["id"] = d["features"][0]["properties"]["id"]
        p.write_text(json.dumps(d))
    elif mutator == "dup_node_id":
        p = bad / "routing_graph.json"
        d = json.loads(p.read_text())
        d["nodes"].append(dict(d["nodes"][0]))
        p.write_text(json.dumps(d))
    elif mutator == "dangling_opening_unit":
        p = bad / "opening.geojson"
        d = json.loads(p.read_text())
        d["features"][0]["properties"]["unit_id"] = "unit-does-not-exist"
        p.write_text(json.dumps(d))
    elif mutator == "dangling_opening_node":
        p = bad / "opening.geojson"
        d = json.loads(p.read_text())
        d["features"][0]["properties"]["graph_node_id"] = "n-9999"
        p.write_text(json.dumps(d))
    elif mutator == "dangling_edge_target":
        p = bad / "routing_graph.json"
        d = json.loads(p.read_text())
        d["edges"][0]["target"] = "n-missing"
        p.write_text(json.dumps(d))
    elif mutator == "dangling_parent_unit":
        p = bad / "unit.geojson"
        d = json.loads(p.read_text())
        d["features"][1]["properties"]["parent_unit_id"] = "unit-missing-parent"
        p.write_text(json.dumps(d))
    elif mutator == "disconnected_opening":
        p = bad / "routing_graph.json"
        d = json.loads(p.read_text())
        d["nodes"].append(
            {
                "id": "n-iso-1",
                "level_id": "demo-mall-l1",
                "ordinal": 0,
                "x": 50.0,
                "y": 50.0,
                "kind": "opening",
                "connector_type": None,
                "ref_id": None,
            }
        )
        p.write_text(json.dumps(d))
    elif mutator == "negative_weight":
        p = bad / "routing_graph.json"
        d = json.loads(p.read_text())
        d["edges"][0]["weight_m"] = -2.5
        p.write_text(json.dumps(d))

    report = validate_venue_bundle(bad)
    assert not report.ok
    assert any(expected_substr in err for err in report.errors), (
        f"Expected error containing {expected_substr!r}, got {report.errors}"
    )


def test_render_stage5_debug_draws_routes(tmp_path: Path) -> None:
    bundle_dir = _export_synthetic(tmp_path)
    report = validate_venue_bundle(bundle_dir)
    fake_bgr = np.full((120, 160, 3), 245, dtype=np.uint8)
    out_path = render_stage5_debug(
        bundle_dir,
        fake_bgr,
        level_id="demo-mall-l1",
        data_dir=tmp_path,
        validation_report=report,
    )
    assert out_path.is_file()
    img = cv2.imread(str(out_path))
    assert img is not None
    assert img.shape == (120 + HEADER_HEIGHT, 160, 3)


def test_cli_validate_exit_codes(tmp_path: Path) -> None:
    bundle_dir = _export_synthetic(tmp_path)
    runner = CliRunner()

    ok_result = runner.invoke(app, ["validate", str(bundle_dir)])
    assert ok_result.exit_code == 0
    assert "VALID" in ok_result.output

    # Break edge weight and confirm CLI exits non-zero.
    graph_path = bundle_dir / "routing_graph.json"
    data = json.loads(graph_path.read_text())
    data["edges"][0]["weight_m"] = -1.0
    graph_path.write_text(json.dumps(data))

    bad_result = runner.invoke(app, ["validate", str(bundle_dir)])
    assert bad_result.exit_code == 1
    assert "FAILED" in bad_result.output
