"""Stage 3: Local rotated OCR label extraction and kiosk nearby-label association.

Runs an ``OCREngine`` (default ``RapidOCREngine``, PP-OCRv4 via ONNX) on padded,
neighbor-masked, upscaled crops for every Stage 2 unit polygon, scoring multiple
orientations (0°, 90°, conditional 270°) and associating nearby hallway text for
tiny blank kiosks (docs/cv-pipeline.md §4.1).

Spatial-keyed ``overrides.yaml`` merging is implemented in Issue #8.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import MultiPolygon, Polygon, mapping, shape

from maplift.adapters import load_image_bgr
from maplift.config import (
    DEFAULT_DATA_DIR,
    REPO_ROOT,
    VenueConfig,
    load_venue_config,
    load_venue_overrides,
)
from maplift.models import (
    LabelSource,
    MarkerCandidate,
    OCRCandidate,
    ReviewStatus,
    UnitKind,
)
from maplift.ocr import OCREngine, create_ocr_engine
from maplift.stages.stage2_vectorize import (
    PixelMetricTransform,
    Polygonal,
    Stage2Output,
    VectorizedUnit,
    load_stage2_interim,
)

_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


@dataclass(slots=True)
class LabeledUnit:
    """Vectorized unit enriched with OCR/override label metadata and review status."""

    instance_id: int
    kind: UnitKind
    category: str
    parent_instance_id: int | None
    area_m2: float
    geometry_m: Polygonal
    label_point_m: tuple[float, float]
    label_point_px: tuple[float, float]
    name: str | None = None
    aliases: list[str] = field(default_factory=list)
    confidence: float = 0.0
    source: LabelSource = "unlabeled"
    review_status: ReviewStatus = "missing"
    ocr_rotation_deg: int | None = None
    raw_ocr_candidates: list[OCRCandidate] = field(default_factory=list)
    ignored: bool = False


@dataclass(slots=True)
class Stage3Output:
    """Complete Stage 3 output for a single floor level."""

    venue_id: str
    level_id: str
    source_image_shape: tuple[int, int]
    meters_per_pixel: float
    bounds_m: tuple[float, float, float, float]
    units: list[LabeledUnit]
    corridor_geometry_m: Polygonal
    entrances: list[MarkerCandidate]
    pois: list[MarkerCandidate]
    hitl_override_count: int = 0
    ignored_count: int = 0
    merged_count: int = 0
    split_count: int = 0


def _rasterize_polygonal(
    geom_m: Polygonal,
    tf: PixelMetricTransform,
    *,
    x0: int,
    y0: int,
    height: int,
    width: int,
) -> np.ndarray:
    """Rasterize a metric Polygon/MultiPolygon into a local binary mask shifted by (x0, y0)."""
    mask = np.zeros((height, width), dtype=np.uint8)
    parts = [geom_m] if isinstance(geom_m, Polygon) else list(geom_m.geoms)
    for poly in parts:
        if poly.is_empty:
            continue
        ext_pts = [tf.m_to_px(float(x), float(y)) for x, y, *_ in poly.exterior.coords]
        ext_arr = np.rint(np.asarray(ext_pts, dtype=np.float64) - np.array([x0, y0])).astype(
            np.int32
        )
        cv2.fillPoly(mask, [ext_arr], 255)
        for hole in poly.interiors:
            hole_pts = [tf.m_to_px(float(x), float(y)) for x, y, *_ in hole.coords]
            hole_arr = np.rint(np.asarray(hole_pts, dtype=np.float64) - np.array([x0, y0])).astype(
                np.int32
            )
            cv2.fillPoly(mask, [hole_arr], 0)
    return mask


def _unit_bbox_px(
    unit: VectorizedUnit | LabeledUnit,
    tf: PixelMetricTransform,
    *,
    img_w: int,
    img_h: int,
    pad_px: int,
) -> tuple[int, int, int, int]:
    min_x_m, min_y_m, max_x_m, max_y_m = unit.geometry_m.bounds
    x_left, y_bot = tf.m_to_px(min_x_m, min_y_m)
    x_right, y_top = tf.m_to_px(max_x_m, max_y_m)
    x0 = max(0, int(np.floor(min(x_left, x_right))) - pad_px)
    y0 = max(0, int(np.floor(min(y_top, y_bot))) - pad_px)
    x1 = min(img_w, int(np.ceil(max(x_left, x_right))) + pad_px)
    y1 = min(img_h, int(np.ceil(max(y_top, y_bot))) + pad_px)
    return x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)


def extract_unit_crop(
    image_bgr: np.ndarray,
    unit: VectorizedUnit | LabeledUnit,
    tf: PixelMetricTransform,
    *,
    pad_px: int = 4,
    min_crop_scale: float = 3.0,
) -> tuple[np.ndarray, int, int]:
    """Crop a unit polygon, mask neighbors with its median fill, add margin, and upscale."""
    img_h, img_w = image_bgr.shape[:2]
    x0, y0, x1, y1 = _unit_bbox_px(unit, tf, img_w=img_w, img_h=img_h, pad_px=pad_px)
    roi = image_bgr[y0:y1, x0:x1]
    crop_h, crop_w = roi.shape[:2]

    mask = _rasterize_polygonal(unit.geometry_m, tf, x0=x0, y0=y0, height=crop_h, width=crop_w)
    inside = mask > 0
    if np.any(inside):
        median_bgr = np.median(roi[inside], axis=0).astype(np.uint8)
    else:
        median_bgr = np.array([255, 255, 255], dtype=np.uint8)

    masked = np.empty_like(roi)
    masked[:] = median_bgr
    masked[inside] = roi[inside]

    # Add a solid border matching the unit's fill so DBNet detects text close to walls.
    border = max(12, pad_px * 3)
    padded = cv2.copyMakeBorder(
        masked,
        border,
        border,
        border,
        border,
        borderType=cv2.BORDER_CONSTANT,
        value=[int(c) for c in median_bgr],
    )

    # Smart upscaling: tiny narrow shops get full min_crop_scale; huge anchors stay fast.
    short_side = max(1, min(crop_w, crop_h))
    scale = min(min_crop_scale, max(1.0, 220.0 / short_side))
    if scale > 1.05:
        padded = cv2.resize(padded, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return padded, crop_w, crop_h


def _extract_nearby_kiosk_crop(
    image_bgr: np.ndarray,
    unit: VectorizedUnit | LabeledUnit,
    other_units: Sequence[VectorizedUnit | LabeledUnit],
    tf: PixelMetricTransform,
    *,
    expand_px: int = 44,
    min_crop_scale: float = 2.5,
) -> np.ndarray:
    """Build a wider corridor-context crop around a kiosk with neighboring units masked out."""
    img_h, img_w = image_bgr.shape[:2]
    x0, y0, x1, y1 = _unit_bbox_px(unit, tf, img_w=img_w, img_h=img_h, pad_px=expand_px)
    roi = image_bgr[y0:y1, x0:x1].copy()
    crop_h, crop_w = roi.shape[:2]

    # Hide other units with neutral off-white corridor color so their interior names don't leak.
    other_mask = np.zeros((crop_h, crop_w), dtype=np.uint8)
    for other in other_units:
        if other.instance_id == unit.instance_id:
            continue
        ox0, oy0, ox1, oy1 = _unit_bbox_px(other, tf, img_w=img_w, img_h=img_h, pad_px=0)
        if ox1 <= x0 or ox0 >= x1 or oy1 <= y0 or oy0 >= y1:
            continue
        other_mask |= _rasterize_polygonal(
            other.geometry_m,
            tf,
            x0=x0,
            y0=y0,
            height=crop_h,
            width=crop_w,
        )

    roi[other_mask > 0] = (243, 242, 242)
    short_side = max(1, min(crop_w, crop_h))
    scale = min(min_crop_scale, max(1.0, 260.0 / short_side))
    if scale > 1.05:
        roi = cv2.resize(roi, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return roi


def _alnum_count(text: str) -> int:
    return len(_ALNUM_RE.findall(text))


def _score_candidates(candidates: list[OCRCandidate]) -> tuple[str | None, float, float]:
    """Combine OCR candidates in reading order and return (joined_text, mean_conf, rank_score)."""
    valid = [c for c in candidates if _alnum_count(c.text) >= 1 and c.confidence >= 0.25]
    if not valid:
        return None, 0.0, 0.0

    # Group into approximate horizontal reading bands by y-center, then sort left-to-right.
    valid.sort(key=lambda c: ((c.bbox_px[1] + c.bbox_px[3]) // 24, c.bbox_px[0]))
    joined = " ".join(c.text.strip() for c in valid if c.text.strip())
    joined = re.sub(r"\s+", " ", joined).strip()
    total_alnum = _alnum_count(joined)
    if total_alnum < 2:
        return None, 0.0, 0.0

    weights = [max(1, len(c.text.strip())) for c in valid]
    weighted_conf = sum(c.confidence * w for c, w in zip(valid, weights, strict=True)) / sum(
        weights
    )
    rank_score = weighted_conf * (1.0 + 0.05 * min(total_alnum, 20))
    return joined, round(float(weighted_conf), 4), float(rank_score)


def _rotate_crop(crop_bgr: np.ndarray, angle_deg: int) -> np.ndarray:
    if angle_deg == 0:
        return crop_bgr
    if angle_deg == 90:
        return cv2.rotate(crop_bgr, cv2.ROTATE_90_CLOCKWISE)
    if angle_deg == 270:
        return cv2.rotate(crop_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    raise ValueError(f"Unsupported OCR rotation angle: {angle_deg}")


def recognize_crop_best_orientation(
    crop_bgr: np.ndarray,
    engine: OCREngine,
    *,
    confident_threshold: float,
    try_270_when_uncertain: bool = True,
    prefer_vertical: bool = False,
) -> tuple[str | None, float, int | None, list[OCRCandidate]]:
    """Run OCR across 0°, 90° (and conditional 270°) and return the highest-scoring reading."""
    best_text: str | None = None
    best_conf = 0.0
    best_rank = 0.0
    best_rot: int | None = None
    best_candidates: list[OCRCandidate] = []

    orientations = (90, 0) if prefer_vertical else (0, 90)
    for angle in orientations:
        candidates = engine.recognize(_rotate_crop(crop_bgr, angle))
        text, conf, rank = _score_candidates(candidates)
        # Prefer natural 0° reading order on non-vertical crops to avoid swapped multi-line words
        # (e.g., "PLANET URBAN" when 90° edges out 0° by 0.01 confidence).
        if not prefer_vertical and angle == 0:
            rank *= 1.08
        if text is not None and rank > best_rank:
            best_text = text
            best_conf = conf
            best_rank = rank
            best_rot = angle
            best_candidates = candidates

    if try_270_when_uncertain and best_conf < confident_threshold and (
        prefer_vertical or best_text is None
    ):
        candidates = engine.recognize(_rotate_crop(crop_bgr, 270))
        text, conf, rank = _score_candidates(candidates)
        if text is not None and rank > best_rank:
            best_text = text
            best_conf = conf
            best_rank = rank
            best_rot = 270
            best_candidates = candidates

    return best_text, best_conf, best_rot, best_candidates


def _classify_review_status(
    text: str | None,
    confidence: float,
    source: LabelSource,
    *,
    confident_threshold: float,
    review_threshold: float,
) -> ReviewStatus:
    if text is None or _alnum_count(text) < 2:
        return "missing"
    if source == "nearby_label":
        return "needs_review"
    if confidence >= confident_threshold:
        return "confident"
    if confidence >= review_threshold:
        return "needs_review"
    return "missing"


def label_single_unit(
    unit: VectorizedUnit | LabeledUnit,
    all_units: Sequence[VectorizedUnit | LabeledUnit],
    image_bgr: np.ndarray,
    config: VenueConfig,
    engine: OCREngine,
    tf: PixelMetricTransform,
) -> LabeledUnit:
    """Run rotated local OCR and kiosk nearby-label fallback for one unit polygon."""
    pad_px = config.stage3.ocr_crop_pad_px
    min_scale = config.stage3.min_crop_scale
    conf_thresh = config.stage3.confident_threshold
    rev_thresh = config.stage3.review_threshold

    crop, crop_w, crop_h = extract_unit_crop(
        image_bgr,
        unit,
        tf,
        pad_px=pad_px,
        min_crop_scale=min_scale,
    )
    prefer_vertical = crop_h > 1.25 * crop_w
    text, conf, rot, cands = recognize_crop_best_orientation(
        crop,
        engine,
        confident_threshold=conf_thresh,
        try_270_when_uncertain=True,
        prefer_vertical=prefer_vertical,
    )
    source: LabelSource = "ocr" if text is not None else "unlabeled"

    # Fallback: look into adjacent corridor text for small/blank kiosks.
    if (unit.kind == "kiosk" or unit.area_m2 <= 30.0) and conf < conf_thresh:
        nearby_crop = _extract_nearby_kiosk_crop(
            image_bgr,
            unit,
            all_units,
            tf,
            expand_px=44,
            min_crop_scale=min(min_scale, 2.5),
        )
        n_text, n_conf, n_rot, n_cands = recognize_crop_best_orientation(
            nearby_crop,
            engine,
            confident_threshold=conf_thresh,
            try_270_when_uncertain=False,
            prefer_vertical=False,
        )
        if n_text is not None and (text is None or n_conf > conf + 0.05):
            text = n_text
            conf = round(min(n_conf, max(0.0, conf_thresh - 0.05)), 4)
            rot = n_rot
            cands = n_cands
            source = "nearby_label"

    review_status = _classify_review_status(
        text,
        conf,
        source,
        confident_threshold=conf_thresh,
        review_threshold=rev_thresh,
    )
    category = unit.category if isinstance(unit, LabeledUnit) else unit.kind
    return LabeledUnit(
        instance_id=unit.instance_id,
        kind=unit.kind,
        category=category,
        parent_instance_id=unit.parent_instance_id,
        area_m2=unit.area_m2,
        geometry_m=unit.geometry_m,
        label_point_m=unit.label_point_m,
        label_point_px=unit.label_point_px,
        name=text,
        aliases=[],
        confidence=conf,
        source=source,
        review_status=review_status,
        ocr_rotation_deg=rot,
        raw_ocr_candidates=cands,
    )


def label_stage2_units(
    stage2_output: Stage2Output,
    image_bgr: np.ndarray,
    config: VenueConfig,
    engine: OCREngine,
) -> Stage3Output:
    """Run rotated local OCR and kiosk nearby-label association across all Stage 2 units."""
    height, width = stage2_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=stage2_output.meters_per_pixel,
    )
    labeled_units = [
        label_single_unit(unit, stage2_output.units, image_bgr, config, engine, tf)
        for unit in stage2_output.units
    ]

    return Stage3Output(
        venue_id=stage2_output.venue_id,
        level_id=stage2_output.level_id,
        source_image_shape=stage2_output.source_image_shape,
        meters_per_pixel=stage2_output.meters_per_pixel,
        bounds_m=stage2_output.bounds_m,
        units=labeled_units,
        corridor_geometry_m=stage2_output.corridor_geometry_m,
        entrances=list(stage2_output.entrances),
        pois=list(stage2_output.pois),
    )


def compute_stage3_metrics(output: Stage3Output) -> dict[str, int | float]:
    """Compute Stage 3 metrics matching docs/schema.md §3.4."""
    active = [u for u in output.units if not u.ignored]
    total = len(active)
    if total == 0:
        return {
            "auto_labeled_pct": 0.0,
            "needs_review_pct": 0.0,
            "missing_pct": 0.0,
            "hitl_override_count": output.hitl_override_count,
            "ignored_count": output.ignored_count,
            "merged_count": output.merged_count,
            "split_count": output.split_count,
        }

    auto_count = sum(1 for u in active if u.review_status in ("confident", "verified"))
    review_count = sum(1 for u in active if u.review_status == "needs_review")
    missing_count = sum(1 for u in active if u.review_status == "missing")
    return {
        "auto_labeled_pct": round(100.0 * auto_count / total, 1),
        "needs_review_pct": round(100.0 * review_count / total, 1),
        "missing_pct": round(100.0 * missing_count / total, 1),
        "hitl_override_count": output.hitl_override_count,
        "ignored_count": output.ignored_count,
        "merged_count": output.merged_count,
        "split_count": output.split_count,
    }


def save_stage3_interim(
    output: Stage3Output,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """Persist Stage 3 labeled units and metrics to ``data/interim/<venue>/``."""
    out_dir = data_dir / "interim" / output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{output.level_id}_stage3.json"

    payload = {
        "venue_id": output.venue_id,
        "level_id": output.level_id,
        "source_image_shape": list(output.source_image_shape),
        "meters_per_pixel": output.meters_per_pixel,
        "bounds_m": list(output.bounds_m),
        "corridor_geometry_m": mapping(output.corridor_geometry_m)
        if not output.corridor_geometry_m.is_empty
        else None,
        "units": [
            {
                "instance_id": u.instance_id,
                "kind": u.kind,
                "category": u.category,
                "parent_instance_id": u.parent_instance_id,
                "area_m2": u.area_m2,
                "geometry_m": mapping(u.geometry_m),
                "label_point_m": list(u.label_point_m),
                "label_point_px": list(u.label_point_px),
                "name": u.name,
                "aliases": u.aliases,
                "confidence": u.confidence,
                "source": u.source,
                "review_status": u.review_status,
                "ocr_rotation_deg": u.ocr_rotation_deg,
                "raw_ocr_candidates": [asdict(c) for c in u.raw_ocr_candidates],
                "ignored": u.ignored,
            }
            for u in output.units
        ],
        "entrances": [asdict(m) for m in output.entrances],
        "pois": [asdict(m) for m in output.pois],
        "hitl_override_count": output.hitl_override_count,
        "ignored_count": output.ignored_count,
        "merged_count": output.merged_count,
        "split_count": output.split_count,
        "metrics": compute_stage3_metrics(output),
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def load_stage3_interim(
    venue_id: str,
    level_id: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Stage3Output:
    """Load persisted Stage 3 output from ``data/interim/<venue>/``."""
    in_path = data_dir / "interim" / venue_id / f"{level_id}_stage3.json"
    if not in_path.is_file():
        raise FileNotFoundError(
            f"Stage 3 interim output not found for '{venue_id}/{level_id}' at {in_path}. "
            f"Run 'uv run maplift stage3 {venue_id}' first."
        )

    payload = json.loads(in_path.read_text(encoding="utf-8"))
    corridor_raw = payload.get("corridor_geometry_m")
    corridor_geom = shape(corridor_raw) if corridor_raw else Polygon()
    if not isinstance(corridor_geom, (Polygon, MultiPolygon)):
        corridor_geom = Polygon()

    units = [
        LabeledUnit(
            instance_id=int(u["instance_id"]),
            kind=u["kind"],
            category=u["category"],
            parent_instance_id=u["parent_instance_id"],
            area_m2=float(u["area_m2"]),
            geometry_m=shape(u["geometry_m"]),  # type: ignore[arg-type]
            label_point_m=(float(u["label_point_m"][0]), float(u["label_point_m"][1])),
            label_point_px=(float(u["label_point_px"][0]), float(u["label_point_px"][1])),
            name=u.get("name"),
            aliases=list(u.get("aliases", [])),
            confidence=float(u.get("confidence", 0.0)),
            source=u.get("source", "unlabeled"),
            review_status=u.get("review_status", "missing"),
            ocr_rotation_deg=u.get("ocr_rotation_deg"),
            raw_ocr_candidates=[
                OCRCandidate(
                    text=c["text"],
                    confidence=float(c["confidence"]),
                    bbox_px=tuple(int(v) for v in c["bbox_px"]),  # type: ignore[arg-type]
                )
                for c in u.get("raw_ocr_candidates", [])
            ],
            ignored=bool(u.get("ignored", False)),
        )
        for u in payload["units"]
    ]
    return Stage3Output(
        venue_id=payload["venue_id"],
        level_id=payload["level_id"],
        source_image_shape=(
            int(payload["source_image_shape"][0]),
            int(payload["source_image_shape"][1]),
        ),
        meters_per_pixel=float(payload["meters_per_pixel"]),
        bounds_m=tuple(float(v) for v in payload["bounds_m"]),  # type: ignore[assignment]
        units=units,
        corridor_geometry_m=corridor_geom,
        entrances=[MarkerCandidate(**item) for item in payload.get("entrances", [])],
        pois=[MarkerCandidate(**item) for item in payload.get("pois", [])],
        hitl_override_count=int(payload.get("hitl_override_count", 0)),
        ignored_count=int(payload.get("ignored_count", 0)),
        merged_count=int(payload.get("merged_count", 0)),
        split_count=int(payload.get("split_count", 0)),
    )


def run_stage3(
    venue: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
    render_debug: bool = True,
    engine: OCREngine | None = None,
) -> dict[str, tuple[Stage3Output, Path]]:
    """Run Stage 3 OCR label extraction and apply ``overrides.yaml`` if present."""
    from maplift.debug import render_stage3_debug
    from maplift.stages.stage3_overrides import apply_overrides

    config = load_venue_config(venue, data_dir=data_dir)
    overrides = load_venue_overrides(config.venue_id, data_dir=data_dir)
    ocr_engine = engine if engine is not None else create_ocr_engine(config.stage3.ocr_engine)
    multi_level = len(config.levels) > 1

    results: dict[str, tuple[Stage3Output, Path]] = {}
    for level in config.levels:
        stage2_out = load_stage2_interim(config.venue_id, level.level_id, data_dir=data_dir)
        image_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
        stage3_out = label_stage2_units(stage2_out, image_bgr, config, ocr_engine)
        if overrides is not None:
            stage3_out, _report = apply_overrides(
                stage3_out,
                overrides,
                image_bgr=image_bgr,
                config=config,
                ocr_engine=ocr_engine,
            )
        out_path = save_stage3_interim(stage3_out, data_dir=data_dir)
        if render_debug:
            render_stage3_debug(
                stage3_out,
                image_bgr,
                data_dir=data_dir,
                multi_level=multi_level,
            )
        results[level.level_id] = (stage3_out, out_path)
    return results
