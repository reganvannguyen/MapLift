"""Unit and integration tests for spatial-keyed overrides.yaml merging (Issue #8)."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from pydantic import ValidationError
from shapely.geometry import box

from maplift.config import (
    AddedUnitOverride,
    MarkerOverride,
    SplitLineOverride,
    UnitOverride,
    VenueOverrides,
    load_venue_config,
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


def test_split_line_validation_and_yaml_roundtrip(tmp_path: Path) -> None:
    # Empty split_lines omitted from saved YAML.
    plain = VenueOverrides(venue_id="syn-plain")
    plain_path = save_venue_overrides(plain, data_dir=tmp_path)
    assert "split_lines" not in plain_path.read_text(encoding="utf-8")

    overrides = VenueOverrides(
        venue_id="syn-split",
        split_lines=[
            SplitLineOverride(points_px=[(20.0, 40.0), (100.0, 40.0)]),
            SplitLineOverride(points_px=[(50.0, 20.0), (50.0, 60.0), (80.0, 60.0)]),
        ],
    )
    save_venue_overrides(overrides, data_dir=tmp_path)
    reloaded = load_venue_overrides("syn-split", data_dir=tmp_path)
    assert reloaded == overrides

    with pytest.raises(ValidationError):
        SplitLineOverride(points_px=[(10.0, 10.0)])
    with pytest.raises(ValidationError):
        SplitLineOverride(points_px=[(-1.0, 10.0), (20.0, 10.0)])
    with pytest.raises(ValidationError):
        SplitLineOverride(points_px=[(10.0, 10.0), (10.2, 10.2)])


def test_apply_overrides_split_straight_bent_chained_snap_sliver_and_reocr(
    tmp_path: Path,
) -> None:
    # Image: 200 (h) x 300 (w) at 0.5 m/px
    # Unit 1 covers x_m [10, 70], y_m [20, 80] => x_px [20, 140], y_px [40, 160], area=3600 m2
    img = np.full((200, 300, 3), 230, dtype=np.uint8)
    cfg_dir = tmp_path / "configs" / "syn-split"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text(
        """
venue_id: "syn-split"
name: "Synthetic Split Mall"
adapter: "colored_directory"
meters_per_pixel: 0.5
levels:
  - level_id: "syn-split-l1"
    name: "Main Floor"
    short_name: "L1"
    image: "unused.png"
""",
        encoding="utf-8",
    )
    cfg = load_venue_config("syn-split", data_dir=tmp_path)

    s3 = Stage3Output(
        venue_id="syn-split",
        level_id="syn-split-l1",
        source_image_shape=(200, 300),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 150.0, 100.0),
        units=[
            LabeledUnit(
                instance_id=1,
                kind="anchor",
                category="anchor",
                parent_instance_id=None,
                area_m2=3600.0,
                geometry_m=box(10.0, 20.0, 70.0, 80.0),
                label_point_m=(40.0, 50.0),
                label_point_px=(80.0, 100.0),
                name="OLD MERGED BLOB",
                confidence=0.91,
                source="ocr",
                review_status="confident",
            )
        ],
        corridor_geometry_m=box(0.0, 0.0, 150.0, 100.0),
        entrances=[],
        pois=[],
    )

    class _SeqOCR:
        name = "seq"

        def __init__(self) -> None:
            self.calls = 0

        def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
            _ = crop_bgr
            self.calls += 1
            return [OCRCandidate(text=f"Store {self.calls}", confidence=0.95, bbox_px=(0, 0, 20, 10))]

    ocr = _SeqOCR()
    overrides = VenueOverrides(
        venue_id="syn-split",
        split_lines=[
            # Straight vertical cut with endpoints 4px inside Unit 1 top/bottom walls (snaps!)
            SplitLineOverride(points_px=[(60.0, 44.0), (60.0, 156.0)]),
            # Bent L-shaped cut slicing the right piece (x_px [60, 140], y_px [40, 160])
            SplitLineOverride(points_px=[(60.0, 100.0), (100.0, 100.0), (100.0, 162.0)]),
            # Non-intersecting wall far away (should log warning)
            SplitLineOverride(points_px=[(220.0, 20.0), (260.0, 20.0)]),
        ],
        units=[
            # Phase C override matching the left split piece (x_px [20, 60], y_px [40, 160])
            UnitOverride(anchor_px=(40.0, 100.0), name="Cora", category="food_court"),
        ],
    )

    result, report = apply_overrides(
        s3,
        overrides,
        image_bgr=img,
        config=cfg,
        ocr_engine=ocr,
    )

    assert len(result.units) == 3
    assert report.split_count == 2
    assert result.split_count == 2
    assert len(report.warnings) == 1
    assert "did not split" in report.warnings[0]

    # Selective re-OCR ran on all 3 final split pieces (not on intermediate fragments).
    assert ocr.calls >= 3
    # Phase C override matched the left piece after splitting.
    cora = next(u for u in result.units if u.name == "Cora")
    assert cora.category == "food_court"
    assert cora.review_status == "verified"
    # Remaining 2 pieces received fresh OCR labels (not stale "OLD MERGED BLOB").
    others = [u for u in result.units if u.name != "Cora"]
    assert all(u.name and u.name != "OLD MERGED BLOB" for u in others)
    # Small split piece (< 900 m2) from merged "anchor" normalized to "inline".
    assert any(u.kind == "inline" and u.area_m2 < 900.0 for u in result.units)
    # Original input was not mutated.
    assert len(s3.units) == 1
    assert s3.units[0].name == "OLD MERGED BLOB"


def test_apply_overrides_split_order_independent_t_and_y_junctions() -> None:
    # Image: 200 (h) x 300 (w) at 0.5 m/px
    # Test 1: T-junction where inner cut is listed BEFORE outer main cut.
    s3_t = Stage3Output(
        venue_id="syn-t",
        level_id="syn-t-l1",
        source_image_shape=(200, 300),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 150.0, 100.0),
        units=[
            LabeledUnit(
                instance_id=1,
                kind="inline",
                category="inline",
                parent_instance_id=None,
                area_m2=2500.0,
                geometry_m=box(10.0, 20.0, 60.0, 70.0),  # x_px [20, 120], y_px [60, 160]
                label_point_m=(35.0, 45.0),
                label_point_px=(70.0, 110.0),
            )
        ],
        corridor_geometry_m=box(0.0, 0.0, 150.0, 100.0),
        entrances=[],
        pois=[],
    )
    overrides_t = VenueOverrides(
        venue_id="syn-t",
        split_lines=[
            # Inner T-branch listed FIRST (stops at x=70, before the main vertical line exists)
            SplitLineOverride(points_px=[(70.0, 110.0), (120.0, 110.0)]),
            # Main vertical divider listed SECOND
            SplitLineOverride(points_px=[(70.0, 60.0), (70.0, 160.0)]),
        ],
    )
    res_t, rep_t = apply_overrides(s3_t, overrides_t)
    assert len(res_t.units) == 3
    assert rep_t.split_count == 2
    assert not rep_t.warnings
    assert sum(u.area_m2 for u in res_t.units) == pytest.approx(2500.0)

    # Test 2: 3-way interior Y-junction (none of the 3 lines spans boundary-to-boundary alone).
    overrides_y = VenueOverrides(
        venue_id="syn-t",
        split_lines=[
            SplitLineOverride(points_px=[(70.0, 110.0), (70.0, 60.0)]),
            SplitLineOverride(points_px=[(70.0, 110.0), (20.0, 140.0)]),
            SplitLineOverride(points_px=[(70.0, 110.0), (120.0, 140.0)]),
        ],
    )
    res_y, rep_y = apply_overrides(s3_t, overrides_y)
    assert len(res_y.units) == 3
    assert rep_y.split_count == 2
    assert not rep_y.warnings
    assert sum(u.area_m2 for u in res_y.units) == pytest.approx(2500.0)


def test_added_unit_validation_roundtrip_and_apply_overrides(tmp_path: Path) -> None:
    # Empty added_units omitted from saved YAML.
    plain = VenueOverrides(venue_id="syn-no-add")
    plain_path = save_venue_overrides(plain, data_dir=tmp_path)
    assert "added_units" not in plain_path.read_text(encoding="utf-8")

    # Validation rejects <3 points, negative coords, and collinear zero-area polygons.
    with pytest.raises(ValidationError):
        AddedUnitOverride(polygon_px=[(10.0, 10.0), (20.0, 10.0)])
    with pytest.raises(ValidationError):
        AddedUnitOverride(polygon_px=[(-1.0, 10.0), (20.0, 10.0), (20.0, 20.0)])
    with pytest.raises(ValidationError):
        AddedUnitOverride(polygon_px=[(10.0, 10.0), (20.0, 10.0), (30.0, 10.0)])

    overrides = VenueOverrides(
        venue_id="syn-add",
        added_units=[
            AddedUnitOverride(
                polygon_px=[(140.0, 100.0), (160.0, 100.0), (160.0, 120.0), (140.0, 120.0)],
                name="Phantom Guard",
                category="kiosk",
                aliases=["Phone Repair"],
            ),
            AddedUnitOverride(
                polygon_px=[(190.0, 100.0), (220.0, 100.0), (220.0, 120.0), (190.0, 120.0)],
                name=None,
                category="inline",
            ),
        ],
        units=[
            # Phase C override matching the newly added Phantom Guard kiosk by anchor_px.
            UnitOverride(anchor_px=(150.0, 110.0), aliases=["Screen Repair"]),
        ],
    )
    save_venue_overrides(overrides, data_dir=tmp_path)
    reloaded = load_venue_overrides("syn-add", data_dir=tmp_path)
    assert reloaded == overrides

    img = np.full((200, 300, 3), 240, dtype=np.uint8)
    cfg_dir = tmp_path / "configs" / "syn-add"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.yaml").write_text(
        """
venue_id: "syn-add"
name: "Synthetic Add Mall"
adapter: "colored_directory"
meters_per_pixel: 0.5
levels:
  - level_id: "syn-add-l1"
    name: "Main Floor"
    short_name: "L1"
    image: "unused.png"
""",
        encoding="utf-8",
    )
    cfg = load_venue_config("syn-add", data_dir=tmp_path)

    class _MockOCR:
        name = "mock"

        def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
            _ = crop_bgr
            return [OCRCandidate(text="New Kiosk", confidence=0.93, bbox_px=(0, 0, 20, 10))]

    s3 = Stage3Output(
        venue_id="syn-add",
        level_id="syn-add-l1",
        source_image_shape=(200, 300),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 150.0, 100.0),
        units=[],
        corridor_geometry_m=box(0.0, 0.0, 150.0, 100.0),
        entrances=[],
        pois=[],
    )
    result, report = apply_overrides(
        s3,
        overrides,
        image_bgr=img,
        config=cfg,
        ocr_engine=_MockOCR(),
    )
    assert len(result.units) == 2
    assert report.added_count == 2
    assert not report.warnings
    pg = next(u for u in result.units if u.name == "Phantom Guard")
    assert pg.kind == "kiosk"
    assert pg.review_status == "verified"
    assert pg.aliases == ["Screen Repair"]
    auto_u = next(u for u in result.units if u.name == "New Kiosk")
    assert auto_u.kind == "inline"
    assert auto_u.review_status == "confident"

    # Re-applying overrides onto the already-saved result (restart simulation) must NOT duplicate
    # Phantom Guard and must preserve the user-provided name without calling OCR over it.
    renamed = overrides.model_copy(
        update={
            "added_units": [
                overrides.added_units[0].model_copy(update={"name": "Phantom Guard Kiosk"}),
                overrides.added_units[1],
            ],
            "units": [],
        }
    )
    re_result, re_report = apply_overrides(
        result,
        renamed,
        image_bgr=img,
        config=cfg,
        ocr_engine=_MockOCR(),
    )
    assert len(re_result.units) == 2
    assert re_report.added_count == 0
    pg2 = next(u for u in re_result.units if u.instance_id == pg.instance_id)
    assert pg2.name == "Phantom Guard Kiosk"
    assert pg2.review_status == "verified"


def test_fill_holes_validation_roundtrip_and_targeted_removal(tmp_path: Path) -> None:
    from shapely.geometry import Polygon

    from maplift.config import FillHoleOverride

    with pytest.raises(ValueError, match="non-negative"):
        FillHoleOverride(anchor_px=(-1.0, 5.0))

    # Build a unit polygon (0..100, 0..100) in meters with two interior holes:
    # Hole A: (10..30, 10..30) -> center (20, 20) m -> px (40, 160) at 0.5 m/px, H=200
    # Hole B: (60..80, 10..30) -> center (70, 20) m -> px (140, 160)
    poly_with_two_holes = Polygon(
        [(0, 0), (100, 0), (100, 100), (0, 100)],
        holes=[
            [(10, 10), (10, 30), (30, 30), (30, 10)],
            [(60, 10), (60, 30), (80, 30), (80, 10)],
        ],
    )
    unit = LabeledUnit(
        instance_id=1,
        kind="anchor",
        category="anchor",
        parent_instance_id=None,
        area_m2=9200.0,
        geometry_m=poly_with_two_holes,
        label_point_m=(50.0, 70.0),
        label_point_px=(100.0, 60.0),
        name="Leon's",
        aliases=[],
        confidence=0.95,
        source="ocr",
        review_status="confident",
        ocr_rotation_deg=0,
        raw_ocr_candidates=[],
    )
    s3 = Stage3Output(
        venue_id="syn-hole",
        level_id="syn-hole-l1",
        source_image_shape=(200, 240),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 120.0, 100.0),
        units=[unit],
        corridor_geometry_m=box(0.0, 0.0, 120.0, 100.0),
        entrances=[],
        pois=[],
    )
    overrides = VenueOverrides(
        venue_id="syn-hole",
        fill_holes=[
            FillHoleOverride(anchor_px=(40.0, 160.0)),   # Hole A (matched)
            FillHoleOverride(anchor_px=(220.0, 10.0)),   # Unmatched (outside unit)
        ],
    )
    save_venue_overrides(overrides, data_dir=tmp_path)
    reloaded = load_venue_overrides("syn-hole", data_dir=tmp_path)
    assert reloaded == overrides

    result, report = apply_overrides(s3, overrides)
    assert report.filled_hole_count == 1
    assert len(report.warnings) == 1
    assert "Unmatched fill_holes" in report.warnings[0]
    updated_geom = result.units[0].geometry_m
    assert isinstance(updated_geom, Polygon)
    # Hole A removed, Hole B preserved.
    assert len(updated_geom.interiors) == 1
    assert result.units[0].area_m2 == pytest.approx(9600.0)
