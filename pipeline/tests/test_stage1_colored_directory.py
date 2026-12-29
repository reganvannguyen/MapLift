"""Unit and integration tests for Stage 1 ColoredDirectoryAdapter and runner."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from maplift.adapters import (
    ColoredDirectoryAdapter,
    create_adapter,
    validate_stage1_output,
)
from maplift.config import VenueConfig, load_venue_config
from maplift.stages.stage1_extract import compute_stage1_metrics, run_stage1


def _make_synthetic_config(
    *,
    image_path: str = "synthetic.png",
    entrance_gap_max_px: int = 52,
    palette_clusters: int = 5,
) -> VenueConfig:
    return VenueConfig.model_validate(
        {
            "venue_id": "synthetic-mall",
            "name": "Synthetic Mall",
            "adapter": "colored_directory",
            "meters_per_pixel": 0.5,
            "levels": [
                {
                    "level_id": "syn-l1",
                    "name": "Main Floor",
                    "short_name": "L1",
                    "image": image_path,
                }
            ],
            "stage1": {
                "palette_clusters": palette_clusters,
                "min_unit_area_px": 120,
                "entrance_gap_max_px": entrance_gap_max_px,
            },
        }
    )


def _draw_synthetic_mall(*, corridor_bgr: tuple[int, int, int]) -> np.ndarray:
    """Create a synthetic mall with touching shops, anchor, kiosk, entrance gap & cutout."""
    h, w = 420, 560
    img = np.full((h, w, 3), 255, dtype=np.uint8)

    if corridor_bgr != (255, 255, 255):
        # Paint interior hallway floor slightly off-white (Case A).
        cv2.rectangle(img, (80, 120), (480, 300), corridor_bgr, thickness=-1)

    beige = (203, 210, 215)
    divider = (153, 158, 162)
    slate = (138, 115, 84)

    # Top row: two touching beige inline shops split by a 1px dark divider line.
    cv2.rectangle(img, (80, 120), (190, 190), beige, thickness=-1)
    cv2.rectangle(img, (191, 120), (300, 190), beige, thickness=-1)
    cv2.line(img, (190, 120), (190, 190), divider, thickness=1)

    # Top hallway connector wall leaving a 30px entrance gap (x=360..390).
    cv2.rectangle(img, (300, 155), (360, 190), beige, thickness=-1)

    # Large slate-blue anchor on the right side.
    cv2.rectangle(img, (390, 120), (480, 300), slate, thickness=-1)  # 90x180 = 16200 px

    # Bottom row left + right leaving a 30px entrance gap (x=210..240).
    cv2.rectangle(img, (80, 250), (210, 300), beige, thickness=-1)
    cv2.rectangle(img, (240, 250), (390, 300), beige, thickness=-1)

    # Close left side (leaving a 30px gap at y=200..230).
    cv2.rectangle(img, (80, 190), (105, 200), beige, thickness=-1)
    cv2.rectangle(img, (80, 230), (105, 250), beige, thickness=-1)

    # Small isolated kiosk floating inside the hallway (30x22 = 660 px = 165 m^2 at 0.5 m/px).
    cv2.rectangle(img, (220, 206), (250, 228), beige, thickness=-1)

    # Outdoor 'P' circle (must NOT be detected as indoor POI).
    cv2.circle(img, (30, 50), 8, (10, 10, 10), thickness=-1)
    cv2.putText(img, "P", (26, 54), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)

    # Indoor amenity circle inside hallway (MUST be detected as POI).
    cv2.circle(img, (320, 215), 8, (10, 10, 10), thickness=-1)
    cv2.putText(img, "i", (319, 219), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)

    # Perimeter entrance triangle just outside the 30px left entrance gap.
    tri = np.array([[56, 215], [66, 209], [66, 221]], dtype=np.int32)
    cv2.fillConvexPoly(img, tri, (10, 10, 10))

    return img


@pytest.mark.parametrize(
    "corridor_bgr",
    [
        (255, 255, 255),  # Case B: pure-white hallways identical to outdoor background
        (243, 242, 242),  # Case A: distinct off-white hallway fill (Orchard Park style)
    ],
)
def test_synthetic_directory_extraction(corridor_bgr: tuple[int, int, int]) -> None:
    image = _draw_synthetic_mall(corridor_bgr=corridor_bgr)
    clusters = 5 if corridor_bgr == (255, 255, 255) else 6
    cfg = _make_synthetic_config(palette_clusters=clusters)
    adapter = create_adapter("colored_directory")

    output = adapter.extract(image, cfg, "syn-l1")
    validate_stage1_output(output)

    # Touching beige shops at (135, 155) and (245, 155) MUST have distinct non-zero IDs.
    id_left = int(output.unit_instances[155, 135])
    id_right = int(output.unit_instances[155, 245])
    assert id_left > 0 and id_right > 0
    assert id_left != id_right

    # Large slate unit classified as anchor; floating small unit classified as kiosk.
    id_anchor = int(output.unit_instances[200, 440])
    assert output.unit_metadata[id_anchor].kind == "anchor"
    id_kiosk = int(output.unit_instances[218, 238])
    assert output.unit_metadata[id_kiosk].kind == "kiosk"

    # Outdoor corner stays excluded; interior hallway is marked walkable.
    assert output.corridor_mask[0, 0] == 0
    assert output.corridor_mask[220, 160] == 255

    # Outdoor 'P' circle at (30, 50) ignored; indoor icon at (320, 215) detected.
    assert all(p.x_px > 100 for p in output.pois)
    assert any(abs(p.x_px - 320) <= 6 and abs(p.y_px - 215) <= 6 for p in output.pois)

    # Perimeter entrance triangle near (62, 215) detected.
    assert any(abs(e.x_px - 62) <= 8 and abs(e.y_px - 215) <= 8 for e in output.entrances)


def test_orchard_park_real_integration() -> None:
    cfg = load_venue_config("orchard-park")
    image_path = cfg.get_level("orchard-park-l1").resolve_image_path()
    assert image_path.is_file()

    from maplift.adapters import load_image_bgr

    output = ColoredDirectoryAdapter().extract(load_image_bgr(image_path), cfg, "orchard-park-l1")
    validate_stage1_output(output)
    metrics = compute_stage1_metrics(output)

    assert set(metrics.keys()) == {
        "units_extracted",
        "anchors",
        "inline_units",
        "kiosks",
        "entrance_candidates",
        "poi_candidates",
        "corridor_area_px",
    }
    assert metrics["units_extracted"] >= 110
    assert 10 <= metrics["anchors"] <= 18
    assert metrics["kiosks"] >= 3
    assert metrics["entrance_candidates"] >= 5
    assert 7 <= metrics["poi_candidates"] <= 12

    # Outdoor corner and top outdoor parking cutout P icon (x=818, y=223) must stay exterior.
    assert output.corridor_mask[0, 0] == 0
    assert output.corridor_mask[223, 818] == 0
    # Main indoor hallway must be walkable.
    assert output.corridor_mask[750, 1000] == 255
    # Anchor logo holes (Leon's, Sport Chek, Best Buy, Indigo, etc.) must be filled automatically.
    for uid, meta in output.unit_metadata.items():
        if meta.kind == "anchor":
            anchor_bin = (output.unit_instances == uid).astype(np.uint8)
            _contours, hier = cv2.findContours(anchor_bin, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
            hole_count = sum(1 for h in hier[0] if h[3] != -1) if hier is not None else 0
            assert hole_count == 0, f"Anchor #{uid} still has {hole_count} interior hole(s)"


def test_stage1_fills_logo_specks_and_absorbs_same_color_logo_island() -> None:
    """Sub-threshold specks and tiny same-color islands inside closed letters must fill solid."""
    image = _draw_synthetic_mall(corridor_bgr=(243, 242, 242))
    slate = (138, 115, 84)
    dark = (15, 15, 15)

    # Inside the large slate anchor (x=390..480, y=120..300):
    # 1) A small closed ring mimicking a letter with a sub-threshold slate speck inside.
    cv2.circle(image, (425, 165), 10, dark, thickness=3)
    cv2.circle(image, (425, 165), 5, slate, thickness=-1)  # ~78 px < min_unit_area_px=120

    # 2) A larger hollow "O" ring whose interior slate island exceeds min_unit_area_px (~250 px).
    cv2.circle(image, (435, 240), 14, dark, thickness=4)
    cv2.circle(image, (435, 240), 9, slate, thickness=-1)  # ~254 px > min_unit_area_px=120

    cfg = _make_synthetic_config(palette_clusters=6)
    output = create_adapter("colored_directory").extract(image, cfg, "syn-l1")
    validate_stage1_output(output)

    id_anchor = int(output.unit_instances[200, 440])
    assert id_anchor > 0
    # Both letter interiors must belong to the anchor, not holes or fake nested units.
    assert int(output.unit_instances[165, 425]) == id_anchor
    assert int(output.unit_instances[240, 435]) == id_anchor
    anchor_bin = (output.unit_instances == id_anchor).astype(np.uint8)
    _contours, hier = cv2.findContours(anchor_bin, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    hole_count = sum(1 for h in hier[0] if h[3] != -1) if hier is not None else 0
    assert hole_count == 0


def test_run_stage1_persists_interim_files(tmp_path: Path) -> None:
    image = _draw_synthetic_mall(corridor_bgr=(243, 242, 242))
    img_path = tmp_path / "syn.png"
    cv2.imwrite(str(img_path), image)

    cfg_dir = tmp_path / "configs" / "syn-venue"
    cfg_dir.mkdir(parents=True)
    cfg_file = cfg_dir / "config.yaml"
    cfg_file.write_text(
        f"""
venue_id: "syn-venue"
name: "Synthetic Venue"
adapter: "colored_directory"
meters_per_pixel: 0.5
levels:
  - level_id: "syn-l1"
    name: "Main Floor"
    short_name: "L1"
    image: "{img_path}"
stage1:
  palette_clusters: 6
  min_unit_area_px: 120
  entrance_gap_max_px: 52
""",
        encoding="utf-8",
    )

    results = run_stage1("syn-venue", data_dir=tmp_path, repo_root=tmp_path)
    assert "syn-l1" in results
    _output, npz_path, meta_path = results["syn-l1"]
    assert npz_path.is_file()
    assert meta_path.is_file()

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["venue_id"] == "syn-venue"
    assert meta["metrics"]["units_extracted"] >= 6
