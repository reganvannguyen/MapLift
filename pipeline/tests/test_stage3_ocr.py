"""Unit and integration tests for Stage 3 OCREngine registry and rotated label extraction."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from shapely.geometry import box

from maplift.adapters import load_image_bgr
from maplift.config import VenueConfig, load_venue_config
from maplift.debug import HEADER_HEIGHT, render_stage3_debug
from maplift.models import OCRCandidate
from maplift.ocr import (
    OCRRegistry,
    RapidOCREngine,
    UnknownOCREngineError,
    create_ocr_engine,
)
from maplift.stages.stage2_vectorize import Stage2Output, VectorizedUnit
from maplift.stages.stage3_labels import (
    compute_stage3_metrics,
    label_stage2_units,
    load_stage3_interim,
    save_stage3_interim,
)


class _StubOCREngine:
    name = "stub"

    def __init__(self, responses: list[list[OCRCandidate]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
        _ = crop_bgr
        idx = self.calls
        self.calls += 1
        if idx < len(self._responses):
            return self._responses[idx]
        return []


def _syn_config() -> VenueConfig:
    return VenueConfig.model_validate(
        {
            "venue_id": "syn-ocr",
            "name": "Synthetic OCR Mall",
            "adapter": "colored_directory",
            "meters_per_pixel": 0.5,
            "levels": [
                {
                    "level_id": "syn-ocr-l1",
                    "name": "Main Floor",
                    "short_name": "L1",
                    "image": "syn.png",
                }
            ],
            "stage3": {
                "ocr_engine": "rapidocr",
                "min_crop_scale": 2.0,
                "ocr_crop_pad_px": 2,
                "confident_threshold": 0.80,
                "review_threshold": 0.45,
            },
        }
    )


def test_ocr_registry_and_unknown_error() -> None:
    registry = OCRRegistry()
    registry.register(RapidOCREngine)
    assert registry.list_names() == ["rapidocr"]
    assert registry.create("rapidocr").name == "rapidocr"

    with pytest.raises(UnknownOCREngineError, match="easyocr"):
        registry.create("easyocr")

    # Global registry has RapidOCR registered out of the box.
    assert create_ocr_engine("rapidocr").name == "rapidocr"


def test_label_stage2_units_gating_orientation_and_nearby_kiosk(tmp_path: Path) -> None:
    img = np.full((200, 260, 3), 243, dtype=np.uint8)
    s2 = Stage2Output(
        venue_id="syn-ocr",
        level_id="syn-ocr-l1",
        source_image_shape=(200, 260),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 130.0, 100.0),
        units=[
            # Unit 1: horizontal store -> confident at 0°
            VectorizedUnit(
                instance_id=1,
                kind="inline",
                parent_instance_id=None,
                area_m2=200.0,
                geometry_m=box(10.0, 60.0, 30.0, 70.0),
                label_point_m=(20.0, 65.0),
                label_point_px=(40.0, 70.0),
                raw_vertices=4,
                simplified_vertices=4,
            ),
            # Unit 2: tall narrow store -> vertical 90° beats 0°
            VectorizedUnit(
                instance_id=2,
                kind="inline",
                parent_instance_id=None,
                area_m2=150.0,
                geometry_m=box(40.0, 30.0, 46.0, 55.0),
                label_point_m=(43.0, 42.5),
                label_point_px=(86.0, 115.0),
                raw_vertices=4,
                simplified_vertices=4,
            ),
            # Unit 3: blank tiny kiosk -> falls back to nearby corridor label -> needs_review
            VectorizedUnit(
                instance_id=3,
                kind="kiosk",
                parent_instance_id=None,
                area_m2=20.0,
                geometry_m=box(70.0, 50.0, 75.0, 54.0),
                label_point_m=(72.5, 52.0),
                label_point_px=(145.0, 96.0),
                raw_vertices=4,
                simplified_vertices=4,
            ),
            # Unit 4: blank anchor -> missing
            VectorizedUnit(
                instance_id=4,
                kind="anchor",
                parent_instance_id=None,
                area_m2=1000.0,
                geometry_m=box(85.0, 20.0, 120.0, 50.0),
                label_point_m=(102.5, 35.0),
                label_point_px=(205.0, 130.0),
                raw_vertices=4,
                simplified_vertices=4,
            ),
        ],
        corridor_geometry_m=box(0.0, 0.0, 130.0, 100.0),
        entrances=[],
        pois=[],
        raw_vertices=16,
        simplified_vertices=16,
        dropped_slivers=0,
    )

    engine = _StubOCREngine(
        [
            # Unit 1 (non-vertical): 0° confident, 90° slightly lower
            [OCRCandidate("ZARA", 0.92, (0, 0, 40, 12))],
            [OCRCandidate("ARA", 0.70, (0, 0, 30, 12))],
            # Unit 2 (prefer_vertical=True): 90° tried first -> confident
            [OCRCandidate("LULULEMON", 0.96, (0, 0, 60, 12))],
            [OCRCandidate("LULU", 0.55, (0, 0, 25, 12))],
            # Unit 3 (kiosk): 0°, 90°, 270° interior blank -> nearby 0° finds BLENZ, 90° empty
            [],
            [],
            [],
            [OCRCandidate("BLENZ", 0.94, (0, 0, 30, 10))],
            [],
            # Unit 4 (blank anchor): 0°, 90°, 270° all empty
            [],
            [],
            [],
        ]
    )

    s3 = label_stage2_units(s2, img, _syn_config(), engine)
    by_id = {u.instance_id: u for u in s3.units}

    assert by_id[1].name == "ZARA"
    assert by_id[1].review_status == "confident"
    assert by_id[1].source == "ocr"
    assert by_id[1].ocr_rotation_deg == 0

    assert by_id[2].name == "LULULEMON"
    assert by_id[2].review_status == "confident"
    assert by_id[2].ocr_rotation_deg == 90

    assert by_id[3].name == "BLENZ"
    assert by_id[3].source == "nearby_label"
    assert by_id[3].review_status == "needs_review"

    assert by_id[4].name is None
    assert by_id[4].source == "unlabeled"
    assert by_id[4].review_status == "missing"

    metrics = compute_stage3_metrics(s3)
    assert metrics == {
        "auto_labeled_pct": 50.0,
        "needs_review_pct": 25.0,
        "missing_pct": 25.0,
        "hitl_override_count": 0,
        "ignored_count": 0,
        "merged_count": 0,
        "split_count": 0,
    }

    # Persistence round-trip and debug overlay check
    saved = save_stage3_interim(s3, data_dir=tmp_path)
    reloaded = load_stage3_interim("syn-ocr", "syn-ocr-l1", data_dir=tmp_path)
    assert saved.is_file()
    assert len(reloaded.units) == 4
    assert reloaded.units[2].source == "nearby_label"

    dbg_path = render_stage3_debug(reloaded, img, data_dir=tmp_path)
    decoded = cv2.imread(str(dbg_path), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape == (200 + HEADER_HEIGHT, 260, 3)


def test_rapidocr_real_orchard_park_crops() -> None:
    cfg = load_venue_config("orchard-park")
    img = load_image_bgr(cfg.get_level("orchard-park-l1").resolve_image_path())
    engine = RapidOCREngine()

    # Horizontal inline store (Laura / Bath & Body Works region)
    horiz_crop = cv2.resize(img[535:710, 535:690], None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    horiz_text = " ".join(c.text.upper() for c in engine.recognize(horiz_crop))
    assert "LAURA" in horiz_text

    # 90°-rotated vertical narrow store (Lululemon)
    vert_crop = cv2.resize(img[790:935, 690:760], None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    vert_text = " ".join(c.text.upper() for c in engine.recognize(vert_crop))
    assert "LULULEMON" in vert_text

    # Hallway kiosk text rotated sideways (Blenz)
    kiosk_crop = cv2.resize(img[680:750, 820:900], None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    kiosk_rot = cv2.rotate(kiosk_crop, cv2.ROTATE_90_CLOCKWISE)
    kiosk_text = " ".join(c.text.upper() for c in engine.recognize(kiosk_rot))
    assert "BLENZ" in kiosk_text
