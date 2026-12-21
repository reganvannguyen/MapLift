"""Unit and integration tests for spatial-keyed overrides.yaml merging (Issue #8)."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from pydantic import ValidationError
from shapely.geometry import box

from maplift.config import (
    MarkerOverride,
    UnitOverride,
    VenueOverrides,
    load_venue_overrides,
    save_venue_overrides,
)
from maplift.models import MarkerCandidate, OCRCandidate
from maplift.stages.stage2_vectorize import Stage2Output, VectorizedUnit, save_stage2_interim
from maplift.stages.stage3_labels import (
    LabeledUnit,
    Stage3Output,
    compute_stage3_metrics,
    run_stage3,
)
from maplift.stages.stage3_overrides import apply_overrides


def _make_stage3() -> Stage3Output:
    # Image: 200 (h) x 300 (w) at 0.5 m/px -> bounds 150 m x 100 m
    # y_m = (200 - y_px) * 0.5  =>  y_px = 200 - 2 * y_m
    # x_m = x_px * 0.5          =>  x_px = 2 * x_m
    return Stage3Output(
        venue_id="syn-ovr",
        level_id="syn-ovr-l1",
        source_image_shape=(200, 300),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 150.0, 100.0),
        units=[
            # Unit 1 (Anchor): x_m in [10, 50], y_m in [40, 80] => x_px [20, 100], y_px [40, 120]
            LabeledUnit(
                instance_id=1,
                kind="anchor",
                category="anchor",
                parent_instance_id=None,
                area_m2=1600.0,
                geometry_m=box(10.0, 40.0, 50.0, 80.0),
                label_point_m=(30.0, 60.0),
                label_point_px=(60.0, 80.0),
                name="Indgo",
                confidence=0.62,
                source="ocr",
                review_status="needs_review",
            ),
            # Unit 2 (Inset child inside Anchor 1): x_m [35, 45], y_m [45, 55] => x_px [70, 90], y_px [90, 110]
            LabeledUnit(
                instance_id=2,
                kind="kiosk",
                category="kiosk",
                parent_instance_id=1,
                area_m2=100.0,
                geometry_m=box(35.0, 45.0, 45.0, 55.0),
                label_point_m=(40.0, 50.0),
                label_point_px=(80.0, 100.0),
                name=None,
                confidence=0.0,
                source="unlabeled",
                review_status="missing",
            ),
            # Unit 3 (Noise speck): x_m [60, 64], y_m [70, 74] => x_px [120, 128], y_px [52, 60]
            LabeledUnit(
                instance_id=3,
                kind="inline",
                category="inline",
                parent_instance_id=None,
                area_m2=16.0,
                geometry_m=box(60.0, 70.0, 64.0, 74.0),
                label_point_m=(62.0, 72.0),
                label_point_px=(124.0, 56.0),
                name="?",
                confidence=0.30,
                source="ocr",
                review_status="missing",
            ),
            # Merge chain: Unit 4 -> Unit 5 -> Unit 6
            LabeledUnit(
                instance_id=4,
                kind="inline",
                category="inline",
                parent_instance_id=None,
                area_m2=100.0,
                geometry_m=box(80.0, 40.0, 90.0, 50.0),  # x_px [160, 180], y_px [100, 120]
                label_point_m=(85.0, 45.0),
                label_point_px=(170.0, 110.0),
            ),
            LabeledUnit(
                instance_id=5,
                kind="inline",
                category="inline",
                parent_instance_id=None,
                area_m2=100.0,
                geometry_m=box(90.0, 40.0, 100.0, 50.0),  # x_px [180, 200], y_px [100, 120]
                label_point_m=(95.0, 45.0),
                label_point_px=(190.0, 110.0),
            ),
            LabeledUnit(
                instance_id=6,
                kind="inline",
                category="inline",
                parent_instance_id=None,
                area_m2=100.0,
                geometry_m=box(100.0, 40.0, 110.0, 50.0),  # x_px [200, 220], y_px [100, 120]
                label_point_m=(105.0, 45.0),
                label_point_px=(210.0, 110.0),
                name="Merged Shop",
                confidence=0.90,
                source="ocr",
                review_status="confident",
            ),
        ],
        corridor_geometry_m=box(0.0, 0.0, 150.0, 100.0),
        entrances=[
            MarkerCandidate(x_px=15.0, y_px=80.0, kind="entrance", confidence=0.7),
            MarkerCandidate(x_px=285.0, y_px=180.0, kind="entrance", confidence=0.7),
        ],
        pois=[
            MarkerCandidate(x_px=140.0, y_px=150.0, kind="unknown", confidence=0.75),
        ],
    )


def test_overrides_yaml_roundtrip_and_validation(tmp_path: Path) -> None:
    assert load_venue_overrides("missing-venue", data_dir=tmp_path) is None

    overrides = VenueOverrides(
        venue_id="syn-ovr",
        units=[
            UnitOverride(
                anchor_px=(50.0, 70.0),
                name="Sport Chek",
                category="anchor",
                aliases=["SportChek"],
            ),
            UnitOverride(anchor_px=(124.0, 56.0), ignore=True),
            UnitOverride(anchor_px=(170.0, 110.0), merge_into=(190.0, 110.0)),
        ],
        amenities=[MarkerOverride(anchor_px=(140.0, 150.0), name="Restroom", category="restroom")],
        entrances=[MarkerOverride(anchor_px=(15.0, 80.0), name="Pear Entrance")],
    )
    saved = save_venue_overrides(overrides, data_dir=tmp_path)
    assert saved.is_file()

    reloaded = load_venue_overrides("syn-ovr", data_dir=tmp_path)
    assert reloaded == overrides

    with pytest.raises(ValidationError):
        UnitOverride(anchor_px=(-1.0, 10.0), name="Bad")
    with pytest.raises(ValidationError):
        UnitOverride(anchor_px=(10.0, 10.0), merge_into=(5.0, -2.0))


def test_apply_overrides_exact_nested_fallback_ignore_merge_and_markers() -> None:
    s3 = _make_stage3()
    overrides = VenueOverrides(
        venue_id="syn-ovr",
        units=[
            # Exact anchor inside parent (outside child)
            UnitOverride(anchor_px=(40.0, 60.0), name="Indigo", category="anchor", aliases=["Books"]),
            # Exact anchor inside inset child -> must match Unit 2, NOT Unit 1!
            UnitOverride(anchor_px=(80.0, 100.0), name="Starbucks", category="food_court"),
            # Slightly shifted anchor (~3px outside Unit 3 right edge) -> nearest fallback
            UnitOverride(anchor_px=(131.0, 56.0), ignore=True),
            # 2-hop merge chain: 4 -> 5 -> 6
            UnitOverride(anchor_px=(170.0, 110.0), merge_into=(190.0, 110.0)),
            UnitOverride(anchor_px=(190.0, 110.0), merge_into=(210.0, 110.0)),
            # Self-merge (should warn and skip)
            UnitOverride(anchor_px=(40.0, 60.0), merge_into=(40.0, 60.0)),
            # Completely unmatched anchor (should warn)
            UnitOverride(anchor_px=(295.0, 10.0), name="Ghost Store"),
        ],
        amenities=[
            MarkerOverride(anchor_px=(142.0, 148.0), name="Food Court", category="food_court"),
            MarkerOverride(anchor_px=(200.0, 20.0), name="ATM", category="atm"),
        ],
        entrances=[
            MarkerOverride(anchor_px=(15.0, 82.0), name="Pear Entrance"),
            MarkerOverride(anchor_px=(285.0, 180.0), ignore=True),
        ],
    )

    merged, report = apply_overrides(s3, overrides)
    by_id = {u.instance_id: u for u in merged.units}

    # Original Stage3Output was not mutated.
    assert s3.units[0].name == "Indgo"
    assert not s3.units[2].ignored

    # Parent & inset child matched distinctly.
    assert by_id[1].name == "Indigo"
    assert by_id[1].aliases == ["Books"]
    assert by_id[1].source == "manual_override"
    assert by_id[1].review_status == "verified"
    assert by_id[1].confidence == pytest.approx(1.0)

    assert by_id[2].name == "Starbucks"
    assert by_id[2].category == "food_court"
    assert by_id[2].review_status == "verified"

    # Ignored noise speck via nearest-polygon fallback.
    assert by_id[3].ignored is True

    # 2-hop merge chain folded units 4 and 5 into unit 6 (total area 300 m^2).
    assert by_id[4].ignored is True
    assert by_id[5].ignored is True
    assert by_id[6].ignored is False
    assert by_id[6].area_m2 == pytest.approx(300.0)

    # Warnings recorded for self-merge and unmatched anchor.
    assert len(report.warnings) == 2

    # Marker overrides applied (1 updated + 1 added amenity; 1 renamed + 1 removed entrance).
    assert len(merged.pois) == 2
    assert any(p.label_hint == "Food Court" and p.kind == "food_court" for p in merged.pois)
    assert any(p.label_hint == "ATM" and p.kind == "atm" for p in merged.pois)
    assert len(merged.entrances) == 1
    assert merged.entrances[0].label_hint == "Pear Entrance"

    assert report.ignored_count == 2  # unit 3 + entrance 2
    assert report.merged_count == 2  # units 4 & 5 into 6
    assert report.hitl_override_count == 9  # 2 edits + 1 unit ignore + 2 merges + 4 marker edits

    metrics = compute_stage3_metrics(merged)
    assert metrics["auto_labeled_pct"] == 100.0  # active units 1, 2 (verified) and 6 (confident)
    assert metrics["hitl_override_count"] == 9
    assert metrics["ignored_count"] == 2
    assert metrics["merged_count"] == 2


def test_run_stage3_auto_applies_overrides_yaml(tmp_path: Path) -> None:
    img = np.full((160, 200, 3), 255, dtype=np.uint8)
    img_path = tmp_path / "syn.png"
    cv2.imwrite(str(img_path), img)

    cfg_dir = tmp_path / "configs" / "syn-ovr"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text(
        f"""
venue_id: "syn-ovr"
name: "Synthetic Override Mall"
adapter: "colored_directory"
meters_per_pixel: 0.5
levels:
  - level_id: "syn-ovr-l1"
    name: "Main Floor"
    short_name: "L1"
    image: "{img_path}"
""",
        encoding="utf-8",
    )

    s2 = Stage2Output(
        venue_id="syn-ovr",
        level_id="syn-ovr-l1",
        source_image_shape=(160, 200),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 100.0, 80.0),
        units=[
            VectorizedUnit(
                instance_id=1,
                kind="anchor",
                parent_instance_id=None,
                area_m2=600.0,
                geometry_m=box(10.0, 20.0, 40.0, 40.0),  # x_px [20, 80], y_px [80, 120]
                label_point_m=(25.0, 30.0),
                label_point_px=(50.0, 100.0),
                raw_vertices=4,
                simplified_vertices=4,
            )
        ],
        corridor_geometry_m=box(0.0, 0.0, 100.0, 80.0),
        entrances=[],
        pois=[],
        raw_vertices=4,
        simplified_vertices=4,
        dropped_slivers=0,
    )
    save_stage2_interim(s2, data_dir=tmp_path)
    save_venue_overrides(
        VenueOverrides(
            venue_id="syn-ovr",
            units=[UnitOverride(anchor_px=(50.0, 100.0), name="Sport Chek", category="anchor")],
        ),
        data_dir=tmp_path,
    )

    class _BlankOCR:
        name = "blank"

        def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
            _ = crop_bgr
            return []

    results = run_stage3("syn-ovr", data_dir=tmp_path, repo_root=tmp_path, engine=_BlankOCR())
    out, _json_path = results["syn-ovr-l1"]
    assert out.units[0].name == "Sport Chek"
    assert out.units[0].review_status == "verified"
    assert out.hitl_override_count == 1
    assert compute_stage3_metrics(out)["auto_labeled_pct"] == 100.0
    assert (tmp_path / "debug" / "syn-ovr" / "03_ocr_review_overlay.png").is_file()
