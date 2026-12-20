"""Unit tests for Stage 1 and Stage 2 visual debug overlay renderers."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from maplift.debug import (
    HEADER_HEIGHT,
    debug_filename,
    render_stage1_debug,
    render_stage2_debug,
)
from maplift.stages.stage1_extract import run_stage1
from maplift.stages.stage2_vectorize import run_stage2


def _make_syn_venue(tmp_path: Path) -> tuple[str, str, Path]:
    h, w = 260, 320
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    beige = (203, 210, 215)
    slate = (138, 115, 84)
    cv2.rectangle(img, (40, 40), (140, 110), beige, thickness=-1)
    cv2.rectangle(img, (180, 40), (280, 180), slate, thickness=-1)
    cv2.rectangle(img, (40, 140), (140, 210), beige, thickness=-1)
    cv2.circle(img, (160, 125), 8, (10, 10, 10), thickness=-1)
    cv2.putText(img, "i", (158, 129), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)

    img_path = tmp_path / "syn.png"
    cv2.imwrite(str(img_path), img)

    venue = "syn-dbg"
    level = "syn-dbg-l1"
    cfg_dir = tmp_path / "configs" / venue
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text(
        f"""
venue_id: "{venue}"
name: "Synthetic Debug Mall"
adapter: "colored_directory"
meters_per_pixel: 0.5
levels:
  - level_id: "{level}"
    name: "Main Floor"
    short_name: "L1"
    image: "{img_path}"
stage1:
  palette_clusters: 5
  min_unit_area_px: 120
  entrance_gap_max_px: 52
""",
        encoding="utf-8",
    )
    return venue, level, img_path


def test_debug_filename_single_vs_multi_level() -> None:
    assert debug_filename("l1", "01_palette_clusters.png", multi_level=False) == (
        "01_palette_clusters.png"
    )
    assert debug_filename("l1", "01_palette_clusters.png", multi_level=True) == (
        "l1_01_palette_clusters.png"
    )


def test_run_stage1_and_stage2_write_all_debug_pngs(tmp_path: Path) -> None:
    venue, level, img_path = _make_syn_venue(tmp_path)
    source = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    assert source is not None
    h, w = source.shape[:2]

    s1_results = run_stage1(venue, data_dir=tmp_path, repo_root=tmp_path)
    s2_results = run_stage2(venue, data_dir=tmp_path, repo_root=tmp_path)

    dbg_dir = tmp_path / "debug" / venue
    for name in (
        "01_palette_clusters.png",
        "01_instances_and_corridor.png",
        "02_vector_polygons.png",
    ):
        path = dbg_dir / name
        assert path.is_file(), f"Missing debug PNG: {path}"
        decoded = cv2.imread(str(path), cv2.IMREAD_COLOR)
        assert decoded is not None
        assert decoded.shape == (h + HEADER_HEIGHT, w, 3)
        assert float(decoded.std()) > 5.0

    # Also verify direct renderer calls with multi_level=True prefixing.
    s1_out = s1_results[level][0]
    s2_out = s2_results[level][0]
    p_pal, p_inst = render_stage1_debug(
        s1_out,
        venue_id=venue,
        level_id=level,
        data_dir=tmp_path,
        multi_level=True,
    )
    p_vec = render_stage2_debug(s2_out, source, data_dir=tmp_path, multi_level=True)
    assert p_pal.name == f"{level}_01_palette_clusters.png" and p_pal.is_file()
    assert p_inst.name == f"{level}_01_instances_and_corridor.png" and p_inst.is_file()
    assert p_vec.name == f"{level}_02_vector_polygons.png" and p_vec.is_file()
