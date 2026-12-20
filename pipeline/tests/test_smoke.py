"""Smoke tests verifying the pipeline environment, models, and CLI scaffold."""

from __future__ import annotations

import importlib

import numpy as np
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from maplift import (
    GeoAnchor,
    GraphEdge,
    GraphNode,
    LevelManifestEntry,
    MarkerCandidate,
    OCRCandidate,
    RoutingGraph,
    Stage1Output,
    UnitInstanceMeta,
    VenueManifest,
)
from maplift.cli import app

CORE_MODULES = [
    "cv2",
    "skimage",
    "shapely",
    "sknw",
    "networkx",
    "rapidocr_onnxruntime",
    "pydantic",
    "yaml",
    "typer",
    "numpy",
]


@pytest.mark.parametrize("module_name", CORE_MODULES)
def test_core_dependency_imports(module_name: str) -> None:
    module = importlib.import_module(module_name)
    assert module is not None


def test_stage1_and_ocr_dataclasses() -> None:
    instances = np.zeros((10, 12), dtype=np.int32)
    instances[2:6, 2:6] = 1
    corridors = np.full((10, 12), 255, dtype=np.uint8)

    meta = UnitInstanceMeta(instance_id=1, kind="inline", area_px=16)
    entrance = MarkerCandidate(x_px=1.0, y_px=4.0, kind="entrance", confidence=0.95, label_hint="Pear")
    output = Stage1Output(
        source_image_shape=(10, 12),
        unit_instances=instances,
        unit_metadata={1: meta},
        corridor_mask=corridors,
        entrances=[entrance],
    )
    ocr = OCRCandidate(text="Lululemon", confidence=0.94, bbox_px=(1, 1, 20, 8))

    assert output.source_image_shape == (10, 12)
    assert output.unit_metadata[1].kind == "inline"
    assert output.entrances[0].label_hint == "Pear"
    assert output.pois == []
    assert ocr.text == "Lululemon"


def test_manifest_and_routing_graph_roundtrip() -> None:
    manifest = VenueManifest(
        venue_id="orchard-park",
        name="Orchard Park Mall",
        meters_per_pixel=0.35,
        bounds_m=(0.0, 0.0, 438.2, 375.9),
        geo_anchor=GeoAnchor(lat=49.8806, lon=-119.4437, bearing_deg=0.0),
        levels=[
            LevelManifestEntry(
                id="orchard-park-l1",
                name="Main Floor",
                short_name="L1",
                ordinal=0,
                elevation_m=0.0,
                ceiling_height_m=4.5,
            )
        ],
        files={"routing_graph": "routing_graph.json"},
    )
    graph = RoutingGraph(
        venue_id="orchard-park",
        nodes=[
            GraphNode(
                id="n-1",
                level_id="orchard-park-l1",
                ordinal=0,
                x=10.0,
                y=20.0,
                kind="entrance",
                ref_id="open-pear",
            ),
            GraphNode(
                id="n-2",
                level_id="orchard-park-l1",
                ordinal=0,
                x=15.0,
                y=20.0,
                kind="corridor",
            ),
        ],
        edges=[
            GraphEdge(
                source="n-1",
                target="n-2",
                weight_m=5.0,
                kind="corridor",
                accessible=True,
            )
        ],
    )

    assert VenueManifest.model_validate_json(manifest.model_dump_json()) == manifest
    assert RoutingGraph.model_validate_json(graph.model_dump_json()) == graph


def test_validation_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        VenueManifest(
            venue_id="bad",
            name="Bad Venue",
            meters_per_pixel=0.0,
            bounds_m=(0.0, 0.0, 10.0, 10.0),
        )

    with pytest.raises(ValidationError):
        GraphEdge(source="n-1", target="n-2", weight_m=-1.5, kind="corridor")


def test_cli_help_and_stub_command() -> None:
    runner = CliRunner()
    help_result = runner.invoke(app, ["--help"])
    assert help_result.exit_code == 0
    for cmd in ("run", "stage1", "stage2", "stage3", "stage4", "stage5", "review", "validate"):
        assert cmd in help_result.stdout

    stub_result = runner.invoke(app, ["stage1", "orchard-park"])
    assert stub_result.exit_code == 0
    assert "orchard-park" in stub_result.stdout
