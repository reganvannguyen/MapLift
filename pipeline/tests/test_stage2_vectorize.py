"""Unit and integration tests for Stage 2 polygonization, angle snapping, and metric scaling."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from maplift.adapters import ColoredDirectoryAdapter, load_image_bgr
from maplift.config import VenueConfig, load_venue_config
from maplift.models import Stage1Output, UnitInstanceMeta
from maplift.stages.stage2_vectorize import (
    PixelMetricTransform,
    compute_stage2_metrics,
    load_stage2_interim,
    save_stage2_interim,
    vectorize_stage1,
)


def _syn_config(
    *,
    meters_per_pixel: float = 0.5,
    min_polygon_area_m2: float = 2.0,
) -> VenueConfig:
    return VenueConfig.model_validate(
        {
            "venue_id": "syn-vec",
            "name": "Synthetic Vector Venue",
            "adapter": "colored_directory",
            "meters_per_pixel": meters_per_pixel,
            "levels": [
                {
                    "level_id": "syn-vec-l1",
                    "name": "Main Floor",
                    "short_name": "L1",
                    "image": "syn.png",
                }
            ],
            "stage2": {
                "simplify_epsilon_px": 1.5,
                "angle_snap_axes_deg": [0, 45, 90, 135],
                "angle_snap_tolerance_deg": 6.0,
                "min_polygon_area_m2": min_polygon_area_m2,
            },
        }
    )


def _edge_angles_mod180(poly: Polygon) -> list[float]:
    coords = list(poly.exterior.coords)
    angles: list[float] = []
    for i in range(len(coords) - 1):
        dx = coords[i + 1][0] - coords[i][0]
        dy = coords[i + 1][1] - coords[i][1]
        if math.hypot(dx, dy) > 1.0:
            angles.append(math.degrees(math.atan2(dy, dx)) % 180.0)
    return angles


def test_pixel_metric_transform_roundtrip() -> None:
    tf = PixelMetricTransform(image_height=1000, image_width=1200, meters_per_pixel=0.25)
    x_m, y_m = tf.px_to_m(400.0, 200.0)
    assert x_m == pytest.approx(100.0)
    assert y_m == pytest.approx(200.0)  # (1000 - 200) * 0.25
    x_px, y_px = tf.m_to_px(x_m, y_m)
    assert x_px == pytest.approx(400.0)
    assert y_px == pytest.approx(200.0)


def test_orthogonal_rectangle_and_sliver_filtering() -> None:
    instances = np.zeros((200, 240), dtype=np.int32)
    instances[40:100, 50:150] = 1  # 100x60 px -> 50x30 m = 1500 m^2 at 0.5 m/px
    instances[10:12, 10:12] = 2  # 2x2 px -> 1 m^2 sliver (should be dropped)
    corridor = np.zeros((200, 240), dtype=np.uint8)
    corridor[100:150, 50:150] = 255

    s1 = Stage1Output(
        source_image_shape=(200, 240),
        unit_instances=instances,
        unit_metadata={
            1: UnitInstanceMeta(instance_id=1, kind="inline", area_px=6000),
            2: UnitInstanceMeta(instance_id=2, kind="inline", area_px=4),
        },
        corridor_mask=corridor,
    )
    out = vectorize_stage1(s1, _syn_config(), "syn-vec-l1")

    assert len(out.units) == 1
    assert out.dropped_slivers == 1
    unit = out.units[0]
    assert unit.geometry_m.is_valid
    assert isinstance(unit.geometry_m, Polygon)
    assert len(unit.geometry_m.exterior.coords) - 1 == 4
    assert unit.area_m2 == pytest.approx(1500.0, rel=0.05)
    assert unit.geometry_m.contains(Point(*unit.label_point_m))
    # Top of image (y_px=40) should be HIGHER in metric +Y up than bottom (y_px=100).
    _, min_y, _, max_y = unit.geometry_m.bounds
    assert min_y == pytest.approx(50.0, abs=0.5)
    assert max_y == pytest.approx(80.0, abs=0.5)


def test_45_degree_rotated_wing_preserves_diagonals() -> None:
    instances = np.zeros((300, 300), dtype=np.int32)
    # Use a slightly off-45° (43°) rotated rectangle so CHAIN_APPROX_SIMPLE produces real
    # staircase vertices that must be both simplified AND snapped back to crisp 45°/135° walls.
    rect = ((150.0, 150.0), (140.0, 90.0), 43.0)
    box = np.rint(cv2.boxPoints(rect)).astype(np.int32)
    cv2.fillConvexPoly(instances, box, 1)
    corridor = np.zeros((300, 300), dtype=np.uint8)

    s1 = Stage1Output(
        source_image_shape=(300, 300),
        unit_instances=instances,
        unit_metadata={1: UnitInstanceMeta(instance_id=1, kind="anchor", area_px=12600)},
        corridor_mask=corridor,
    )
    out = vectorize_stage1(s1, _syn_config(), "syn-vec-l1")
    assert len(out.units) == 1
    poly = out.units[0].geometry_m
    assert poly.is_valid
    assert isinstance(poly, Polygon)

    angles = _edge_angles_mod180(poly)
    assert len(angles) == 4
    for angle in angles:
        dist_to_diag = min(abs(angle - 45.0), abs(angle - 135.0))
        assert dist_to_diag <= 1.5, f"Expected 45/135 deg edge, got {angle}"

    metrics = compute_stage2_metrics(out)
    assert metrics["raw_vertices"] > 30
    assert metrics["vertex_reduction_pct"] > 85.0


def test_concave_l_shape_and_corridor_hole_preservation() -> None:
    instances = np.zeros((220, 260), dtype=np.int32)
    # Concave L-shape
    instances[30:170, 30:70] = 1
    instances[130:170, 30:160] = 1
    # Corridor rectangle with an interior kiosk hole
    corridor = np.zeros((220, 260), dtype=np.uint8)
    corridor[40:120, 100:230] = 255
    corridor[65:95, 145:185] = 0

    s1 = Stage1Output(
        source_image_shape=(220, 260),
        unit_instances=instances,
        unit_metadata={1: UnitInstanceMeta(instance_id=1, kind="inline", area_px=10000)},
        corridor_mask=corridor,
    )
    out = vectorize_stage1(s1, _syn_config(), "syn-vec-l1")
    unit = out.units[0]
    assert unit.geometry_m.is_valid
    assert unit.geometry_m.contains(Point(*unit.label_point_m))

    assert out.corridor_geometry_m.is_valid
    assert isinstance(out.corridor_geometry_m, Polygon)
    assert len(out.corridor_geometry_m.interiors) == 1


def test_orchard_park_real_integration_and_roundtrip(tmp_path: Path) -> None:
    cfg = load_venue_config("orchard-park")
    img = load_image_bgr(cfg.get_level("orchard-park-l1").resolve_image_path())
    stage1_out = ColoredDirectoryAdapter().extract(img, cfg, "orchard-park-l1")
    stage2_out = vectorize_stage1(stage1_out, cfg, "orchard-park-l1")
    metrics = compute_stage2_metrics(stage2_out)

    assert len(stage2_out.units) >= 120
    assert all(u.geometry_m.is_valid for u in stage2_out.units)
    assert all(u.geometry_m.contains(Point(*u.label_point_m)) for u in stage2_out.units)
    assert stage2_out.corridor_geometry_m.is_valid
    assert set(metrics.keys()) == {"raw_vertices", "simplified_vertices", "vertex_reduction_pct"}
    assert metrics["vertex_reduction_pct"] > 40.0
    assert 340.0 <= stage2_out.bounds_m[2] <= 460.0

    saved_path = save_stage2_interim(stage2_out, data_dir=tmp_path)
    assert saved_path.is_file()
    reloaded = load_stage2_interim("orchard-park", "orchard-park-l1", data_dir=tmp_path)
    assert len(reloaded.units) == len(stage2_out.units)
    assert reloaded.raw_vertices == stage2_out.raw_vertices
    assert reloaded.simplified_vertices == stage2_out.simplified_vertices
