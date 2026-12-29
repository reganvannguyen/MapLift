"""Spatial-keyed ``overrides.yaml`` merge engine for Stage 3 (docs/cv-pipeline.md §4.2).

Matches manual HITL edits by raw-image pixel anchor coordinates (``anchor_px``) via
point-in-polygon lookup (with a bounded nearest-polygon fallback) so fixes survive
Stage 1–2 CV re-runs even when auto-generated instance IDs change.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from typing import get_args

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, polygonize, unary_union

from maplift.config import (
    AddedUnitOverride,
    FillHoleOverride,
    MarkerOverride,
    PointPx,
    SplitLineOverride,
    UnitOverride,
    VenueConfig,
    VenueOverrides,
)
from maplift.models import MarkerCandidate, MarkerKind, UnitKind
from maplift.ocr import OCREngine
from maplift.stages.stage2_vectorize import PixelMetricTransform, Polygonal, _clean_polygonal
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output, label_single_unit

logger = logging.getLogger(__name__)

_VALID_MARKER_KINDS: set[str] = set(get_args(MarkerKind))
_VALID_UNIT_KINDS: set[str] = set(get_args(UnitKind))


@dataclass(slots=True)
class OverrideMergeReport:
    """Summary counters and non-fatal warnings returned by ``apply_overrides``."""

    hitl_override_count: int = 0
    ignored_count: int = 0
    merged_count: int = 0
    split_count: int = 0
    added_count: int = 0
    filled_hole_count: int = 0
    warnings: list[str] = field(default_factory=list)


def resolve_unit_anchor(
    anchor_px: PointPx,
    units: list[LabeledUnit],
    tf: PixelMetricTransform,
    *,
    fallback_radius_m: float | None = None,
) -> LabeledUnit | None:
    """Resolve an ``anchor_px`` point to an active unit (smallest containing or nearest)."""
    x_m, y_m = tf.px_to_m(anchor_px[0], anchor_px[1])
    pt = Point(x_m, y_m)
    active = [u for u in units if not u.ignored and not u.geometry_m.is_empty]
    if not active:
        return None

    # Pass 1: exact containment (if nested child & parent both cover pt, prefer smallest child).
    containing = [u for u in active if u.geometry_m.covers(pt)]
    if containing:
        return min(containing, key=lambda u: u.area_m2)

    # Pass 2: bounded nearest-polygon fallback for small shifts across CV re-runs.
    max_dist = fallback_radius_m if fallback_radius_m is not None else max(3.0, 12.0 * tf.meters_per_pixel)
    best_unit: LabeledUnit | None = None
    best_dist = max_dist + 1e-9
    for unit in active:
        dist = float(unit.geometry_m.distance(pt))
        if dist < best_dist:
            best_dist = dist
            best_unit = unit
    return best_unit


def _apply_hole_fills(
    units: list[LabeledUnit],
    fill_hole_entries: list[FillHoleOverride],
    tf: PixelMetricTransform,
    report: OverrideMergeReport,
) -> None:
    """Remove unwanted interior holes matching ``fill_holes`` pixel anchors."""
    if not fill_hole_entries:
        return

    max_fallback_m = max(1.0, 5.0 * tf.meters_per_pixel)
    for entry in fill_hole_entries:
        x_m, y_m = tf.px_to_m(entry.anchor_px[0], entry.anchor_px[1])
        pt = Point(x_m, y_m)

        # Pass 1: exact containment inside an interior hole ring (prefer smallest hole).
        best_match: tuple[LabeledUnit, int, int] | None = None
        best_area = float("inf")
        for unit in units:
            if unit.ignored or unit.geometry_m.is_empty:
                continue
            polys = (
                list(unit.geometry_m.geoms)
                if isinstance(unit.geometry_m, MultiPolygon)
                else [unit.geometry_m]
            )
            for poly_idx, poly in enumerate(polys):
                for hole_idx, inter in enumerate(poly.interiors):
                    hole_poly = Polygon(inter)
                    if hole_poly.covers(pt) and hole_poly.area < best_area:
                        best_area = float(hole_poly.area)
                        best_match = (unit, poly_idx, hole_idx)

        # Pass 2: bounded nearest-hole fallback for slight shifts across CV re-runs.
        if best_match is None:
            best_dist = max_fallback_m + 1e-9
            for unit in units:
                if unit.ignored or unit.geometry_m.is_empty:
                    continue
                polys = (
                    list(unit.geometry_m.geoms)
                    if isinstance(unit.geometry_m, MultiPolygon)
                    else [unit.geometry_m]
                )
                for poly_idx, poly in enumerate(polys):
                    for hole_idx, inter in enumerate(poly.interiors):
                        dist = float(Polygon(inter).distance(pt))
                        if dist < best_dist:
                            best_dist = dist
                            best_match = (unit, poly_idx, hole_idx)

        if best_match is None:
            msg = f"Unmatched fill_holes override anchor={entry.anchor_px}"
            logger.warning(msg)
            report.warnings.append(msg)
            continue

        target_unit, target_poly_idx, target_hole_idx = best_match
        polys = (
            list(target_unit.geometry_m.geoms)
            if isinstance(target_unit.geometry_m, MultiPolygon)
            else [target_unit.geometry_m]
        )
        old_poly = polys[target_poly_idx]
        kept_holes = [
            list(inter.coords)
            for h_idx, inter in enumerate(old_poly.interiors)
            if h_idx != target_hole_idx
        ]
        polys[target_poly_idx] = Polygon(list(old_poly.exterior.coords), kept_holes)
        rebuilt: BaseGeometry = polys[0] if len(polys) == 1 else MultiPolygon(polys)
        cleaned = _clean_polygonal(rebuilt)
        if not cleaned.is_empty:
            target_unit.geometry_m = cleaned
            target_unit.area_m2 = round(float(cleaned.area), 2)
            report.filled_hole_count += 1
            report.hitl_override_count += 1


def _resolve_root_merge_target(
    start_id: int,
    merge_map: dict[int, int],
) -> int | None:
    """Follow multi-hop merge chains ``A -> B -> C``, returning ``None`` on cycles."""
    seen: set[int] = {start_id}
    curr = start_id
    while curr in merge_map:
        nxt = merge_map[curr]
        if nxt in seen:
            return None
        seen.add(nxt)
        curr = nxt
    return curr


def _apply_unit_merges(
    units: list[LabeledUnit],
    merge_entries: list[UnitOverride],
    tf: PixelMetricTransform,
    fallback_radius_m: float | None,
    report: OverrideMergeReport,
) -> None:
    by_id = {u.instance_id: u for u in units}
    merge_map: dict[int, int] = {}

    for entry in merge_entries:
        assert entry.merge_into is not None
        src = resolve_unit_anchor(
            entry.anchor_px,
            units,
            tf,
            fallback_radius_m=fallback_radius_m,
        )
        dst = resolve_unit_anchor(
            entry.merge_into,
            units,
            tf,
            fallback_radius_m=fallback_radius_m,
        )
        if src is None or dst is None:
            msg = (
                f"Unmatched merge_into override anchor={entry.anchor_px} -> "
                f"target={entry.merge_into}"
            )
            logger.warning(msg)
            report.warnings.append(msg)
            continue
        if src.instance_id == dst.instance_id:
            msg = f"Ignoring self-merge override on unit #{src.instance_id} at {entry.anchor_px}"
            logger.warning(msg)
            report.warnings.append(msg)
            continue
        merge_map[src.instance_id] = dst.instance_id

    if not merge_map:
        return

    grouped_sources: dict[int, list[LabeledUnit]] = {}
    for src_id in merge_map:
        root_id = _resolve_root_merge_target(src_id, merge_map)
        if root_id is None:
            msg = f"Ignoring cyclic merge_into override involving unit #{src_id}"
            logger.warning(msg)
            report.warnings.append(msg)
            continue
        grouped_sources.setdefault(root_id, []).append(by_id[src_id])

    for root_id, sources in grouped_sources.items():
        root = by_id[root_id]
        geoms = [root.geometry_m, *(s.geometry_m for s in sources)]
        merged_geom = _clean_polygonal(unary_union(geoms))
        if merged_geom.is_empty:
            continue
        root.geometry_m = merged_geom
        root.area_m2 = round(float(merged_geom.area), 2)
        rep = merged_geom.representative_point()
        root.label_point_m = (round(float(rep.x), 3), round(float(rep.y), 3))
        lx_px, ly_px = tf.m_to_px(root.label_point_m[0], root.label_point_m[1])
        root.label_point_px = (round(lx_px, 1), round(ly_px, 1))
        for src in sources:
            src.ignored = True
            report.merged_count += 1
            report.hitl_override_count += 1


def _snap_line_endpoints_to_targets(
    raw_line: LineString,
    poly: Polygonal,
    target_geom: BaseGeometry,
    snap_m: float,
) -> LineString:
    """Snap/extend line endpoints onto ``target_geom`` (boundary + other drawn walls)."""
    coords = list(raw_line.coords)
    if len(coords) < 2:
        return raw_line

    # Start endpoint
    p0 = Point(coords[0])
    nearest0 = nearest_points(p0, target_geom)[1]
    dist0 = float(p0.distance(nearest0))
    if dist0 <= 1e-6:
        dx = coords[0][0] - coords[1][0]
        dy = coords[0][1] - coords[1][1]
        length = max(math.hypot(dx, dy), 1e-6)
        coords.insert(0, (coords[0][0] + (dx / length) * 0.02, coords[0][1] + (dy / length) * 0.02))
    elif poly.contains(p0) and dist0 <= snap_m:
        dx = nearest0.x - p0.x
        dy = nearest0.y - p0.y
        length = max(math.hypot(dx, dy), 1e-6)
        coords.insert(0, (nearest0.x + (dx / length) * 0.05, nearest0.y + (dy / length) * 0.05))

    # End endpoint
    p_end = Point(coords[-1])
    nearest_e = nearest_points(p_end, target_geom)[1]
    dist_e = float(p_end.distance(nearest_e))
    if dist_e <= 1e-6:
        dx = coords[-1][0] - coords[-2][0]
        dy = coords[-1][1] - coords[-2][1]
        length = max(math.hypot(dx, dy), 1e-6)
        coords.append(
            (coords[-1][0] + (dx / length) * 0.02, coords[-1][1] + (dy / length) * 0.02)
        )
    elif poly.contains(p_end) and dist_e <= snap_m:
        dx = nearest_e.x - p_end.x
        dy = nearest_e.y - p_end.y
        length = max(math.hypot(dx, dy), 1e-6)
        coords.append(
            (nearest_e.x + (dx / length) * 0.05, nearest_e.y + (dy / length) * 0.05)
        )

    return LineString(coords)


def _apply_unit_splits(
    units: list[LabeledUnit],
    split_entries: list[SplitLineOverride],
    tf: PixelMetricTransform,
    report: OverrideMergeReport,
    *,
    min_split_area_m2: float = 1.0,
    image_bgr: np.ndarray | None = None,
    config: VenueConfig | None = None,
    ocr_engine: OCREngine | None = None,
) -> list[LabeledUnit]:
    """Slice merged units simultaneously via noded ``polygonize`` (+ selective re-OCR)."""
    if not split_entries:
        return units

    snap_m = max(2.0, 8.0 * tf.meters_per_pixel)
    next_id = max((u.instance_id for u in units), default=0) + 1
    newly_split_ids: set[int] = set()
    used_line_indices: set[int] = set()

    raw_lines = [
        (idx, entry, LineString([tf.px_to_m(x, y) for x, y in entry.points_px]))
        for idx, entry in enumerate(split_entries)
    ]

    updated_units: list[LabeledUnit] = []
    for unit in units:
        if unit.ignored or unit.geometry_m.is_empty:
            updated_units.append(unit)
            continue

        intersecting = [
            (idx, line) for idx, _entry, line in raw_lines if unit.geometry_m.intersects(line)
        ]
        if not intersecting:
            updated_units.append(unit)
            continue

        snapped_lines: list[LineString] = []
        for idx, line in intersecting:
            other_lines = [other for other_idx, other in intersecting if other_idx != idx]
            target_geom = unary_union([unit.geometry_m.boundary, *other_lines])
            snapped_lines.append(
                _snap_line_endpoints_to_targets(line, unit.geometry_m, target_geom, snap_m)
            )

        noded = unary_union([unit.geometry_m.boundary, *snapped_lines])
        valid_parts: list[Polygonal] = []
        for face in polygonize(noded):
            cleaned = _clean_polygonal(face)
            if (
                not cleaned.is_empty
                and float(cleaned.area) >= min_split_area_m2
                and unit.geometry_m.contains(cleaned.representative_point())
            ):
                valid_parts.append(cleaned)

        if len(valid_parts) < 2:
            updated_units.append(unit)
            continue

        valid_parts.sort(
            key=lambda part: (
                -float(part.area),
                float(part.representative_point().x),
                float(part.representative_point().y),
            )
        )
        for piece_idx, part in enumerate(valid_parts):
            piece_id = unit.instance_id if piece_idx == 0 else next_id
            if piece_idx > 0:
                next_id += 1
            area_m2 = round(float(part.area), 2)
            rep = part.representative_point()
            lx_m, ly_m = round(float(rep.x), 3), round(float(rep.y), 3)
            lx_px, ly_px = tf.m_to_px(lx_m, ly_m)

            if unit.kind == "anchor" and area_m2 < 900.0:
                piece_kind: UnitKind = "inline"
                piece_cat = "inline"
            else:
                piece_kind = unit.kind
                piece_cat = unit.category

            updated_units.append(
                LabeledUnit(
                    instance_id=piece_id,
                    kind=piece_kind,
                    category=piece_cat,
                    parent_instance_id=unit.parent_instance_id,
                    area_m2=area_m2,
                    geometry_m=part,
                    label_point_m=(lx_m, ly_m),
                    label_point_px=(round(lx_px, 1), round(ly_px, 1)),
                    name=None,
                    aliases=[],
                    confidence=0.0,
                    source="unlabeled",
                    review_status="missing",
                    ocr_rotation_deg=None,
                    raw_ocr_candidates=[],
                    ignored=False,
                )
            )
            newly_split_ids.add(piece_id)

        for idx, _line in intersecting:
            used_line_indices.add(idx)
        report.split_count += len(valid_parts) - 1

    units = updated_units
    for idx, entry, _line in raw_lines:
        if idx in used_line_indices:
            report.hitl_override_count += 1
        else:
            msg = f"Split line {entry.points_px} did not split any active unit"
            logger.warning(msg)
            report.warnings.append(msg)

    # Selective re-OCR runs once after all splits finish.
    if newly_split_ids and image_bgr is not None and config is not None and ocr_engine is not None:
        for i, unit in enumerate(units):
            if unit.instance_id in newly_split_ids:
                units[i] = label_single_unit(unit, units, image_bgr, config, ocr_engine, tf)

    return units


def _apply_added_units(
    units: list[LabeledUnit],
    added_entries: list[AddedUnitOverride],
    tf: PixelMetricTransform,
    report: OverrideMergeReport,
    *,
    min_added_area_m2: float = 0.25,
    image_bgr: np.ndarray | None = None,
    config: VenueConfig | None = None,
    ocr_engine: OCREngine | None = None,
) -> list[LabeledUnit]:
    """Append manually outlined missed stores/kiosks from ``added_units``."""
    if not added_entries:
        return units

    next_id = max((u.instance_id for u in units), default=0) + 1
    for entry in added_entries:
        poly_m = Polygon([tf.px_to_m(x, y) for x, y in entry.polygon_px])
        cleaned = _clean_polygonal(poly_m)
        if cleaned.is_empty or float(cleaned.area) < min_added_area_m2:
            msg = (
                f"Ignoring added_unit '{entry.name or '(unnamed)'}' with area "
                f"{float(cleaned.area):.3f} m^2 (< {min_added_area_m2} m^2)"
            )
            logger.warning(msg)
            report.warnings.append(msg)
            continue

        area_m2 = round(float(cleaned.area), 2)
        rep = cleaned.representative_point()
        lx_m, ly_m = round(float(rep.x), 3), round(float(rep.y), 3)
        lx_px, ly_px = tf.m_to_px(lx_m, ly_m)

        if entry.category in _VALID_UNIT_KINDS:
            unit_kind: UnitKind = entry.category  # type: ignore[assignment]
        else:
            unit_kind = "kiosk" if area_m2 <= 30.0 else "inline"

        clean_name = entry.name.strip() if entry.name and entry.name.strip() else None

        # Deduplicate across restarts: if an active unit matches this polygon (IoU >= 0.85),
        # update it in place instead of appending a duplicate.
        existing_idx: int | None = None
        for idx, existing in enumerate(units):
            if existing.ignored or existing.geometry_m.is_empty:
                continue
            inter_area = float(existing.geometry_m.intersection(cleaned).area)
            if inter_area <= 0.0:
                continue
            union_area = float(existing.geometry_m.union(cleaned).area)
            if union_area > 0.0 and (inter_area / union_area) >= 0.85:
                existing_idx = idx
                break

        if existing_idx is not None:
            existing = units[existing_idx]
            existing.geometry_m = cleaned
            existing.area_m2 = area_m2
            existing.label_point_m = (lx_m, ly_m)
            existing.label_point_px = (round(lx_px, 1), round(ly_px, 1))
            existing.kind = unit_kind
            existing.category = entry.category
            if clean_name is not None:
                existing.name = clean_name
                if entry.aliases:
                    existing.aliases = list(entry.aliases)
                existing.confidence = 1.0
                existing.source = "manual_override"
                existing.review_status = "verified"
            report.hitl_override_count += 1
            continue

        if clean_name is not None:
            new_unit = LabeledUnit(
                instance_id=next_id,
                kind=unit_kind,
                category=entry.category,
                parent_instance_id=None,
                area_m2=area_m2,
                geometry_m=cleaned,
                label_point_m=(lx_m, ly_m),
                label_point_px=(round(lx_px, 1), round(ly_px, 1)),
                name=clean_name,
                aliases=list(entry.aliases),
                confidence=1.0,
                source="manual_override",
                review_status="verified",
                ocr_rotation_deg=None,
                raw_ocr_candidates=[],
                ignored=False,
            )
        else:
            new_unit = LabeledUnit(
                instance_id=next_id,
                kind=unit_kind,
                category=entry.category,
                parent_instance_id=None,
                area_m2=area_m2,
                geometry_m=cleaned,
                label_point_m=(lx_m, ly_m),
                label_point_px=(round(lx_px, 1), round(ly_px, 1)),
                name=None,
                aliases=list(entry.aliases),
                confidence=0.0,
                source="unlabeled",
                review_status="missing",
                ocr_rotation_deg=None,
                raw_ocr_candidates=[],
                ignored=False,
            )
            if image_bgr is not None and config is not None and ocr_engine is not None:
                labeled = label_single_unit(new_unit, units, image_bgr, config, ocr_engine, tf)
                labeled.aliases = list(entry.aliases)
                new_unit = labeled

        units.append(new_unit)
        next_id += 1
        report.added_count += 1
        report.hitl_override_count += 1

    return units


def _apply_marker_overrides(
    markers: list[MarkerCandidate],
    entries: list[MarkerOverride],
    *,
    section_name: str,
    default_kind: MarkerKind,
    match_radius_px: float,
    report: OverrideMergeReport,
) -> list[MarkerCandidate]:
    result = [replace(m) for m in markers]
    for entry in entries:
        ax, ay = entry.anchor_px
        best_idx: int | None = None
        best_dist = match_radius_px + 1e-9
        for idx, cand in enumerate(result):
            dist = math.hypot(cand.x_px - ax, cand.y_px - ay)
            if dist < best_dist:
                best_dist = dist
                best_idx = idx

        if entry.ignore:
            if best_idx is None:
                msg = f"Unmatched {section_name} ignore override at {entry.anchor_px}"
                logger.warning(msg)
                report.warnings.append(msg)
                continue
            result.pop(best_idx)
            report.ignored_count += 1
            report.hitl_override_count += 1
            continue

        resolved_kind: MarkerKind = (
            entry.category  # type: ignore[assignment]
            if entry.category in _VALID_MARKER_KINDS
            else default_kind
        )
        if best_idx is not None:
            cand = result[best_idx]
            if entry.name is not None:
                cand.label_hint = entry.name
            if entry.category in _VALID_MARKER_KINDS:
                cand.kind = entry.category  # type: ignore[assignment]
            cand.confidence = 1.0
            report.hitl_override_count += 1
        elif entry.name is not None:
            result.append(
                MarkerCandidate(
                    x_px=round(ax, 1),
                    y_px=round(ay, 1),
                    kind=resolved_kind,
                    confidence=1.0,
                    label_hint=entry.name,
                )
            )
            report.hitl_override_count += 1
        else:
            msg = f"Unmatched {section_name} override without name at {entry.anchor_px}"
            logger.warning(msg)
            report.warnings.append(msg)

    return result


def apply_overrides(
    stage3_output: Stage3Output,
    overrides: VenueOverrides,
    *,
    fallback_radius_m: float | None = None,
    marker_match_radius_px: float = 28.0,
    image_bgr: np.ndarray | None = None,
    config: VenueConfig | None = None,
    ocr_engine: OCREngine | None = None,
) -> tuple[Stage3Output, OverrideMergeReport]:
    """Apply spatial-keyed ``VenueOverrides`` onto a copy of ``Stage3Output``."""
    height, width = stage3_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=stage3_output.meters_per_pixel,
    )
    report = OverrideMergeReport()
    level_id = stage3_output.level_id

    units = [
        replace(
            u,
            aliases=list(u.aliases),
            raw_ocr_candidates=list(u.raw_ocr_candidates),
        )
        for u in stage3_output.units
    ]

    level_unit_entries = [
        e for e in overrides.units if e.level_id is None or e.level_id == level_id
    ]
    merge_entries = [e for e in level_unit_entries if e.merge_into is not None]
    edit_entries = [e for e in level_unit_entries if e.merge_into is None]

    # Phase A: merge fragmented polygons first.
    _apply_unit_merges(units, merge_entries, tf, fallback_radius_m, report)

    # Phase A.5: fill/remove unwanted interior logo/artifact holes before splits.
    fill_hole_entries = [
        e for e in overrides.fill_holes if e.level_id is None or e.level_id == level_id
    ]
    _apply_hole_fills(units, fill_hole_entries, tf, report)

    # Phase B: split merged polygons using drawn wall polylines (+ selective re-OCR).
    split_entries = [
        e for e in overrides.split_lines if e.level_id is None or e.level_id == level_id
    ]
    units = _apply_unit_splits(
        units,
        split_entries,
        tf,
        report,
        image_bgr=image_bgr,
        config=config,
        ocr_engine=ocr_engine,
    )

    # Phase B.5: append manually outlined missed stores/kiosks.
    added_entries = [
        e for e in overrides.added_units if e.level_id is None or e.level_id == level_id
    ]
    units = _apply_added_units(
        units,
        added_entries,
        tf,
        report,
        image_bgr=image_bgr,
        config=config,
        ocr_engine=ocr_engine,
    )

    # Phase C: apply ignore / name / category / aliases overrides on active units.
    for entry in edit_entries:
        unit = resolve_unit_anchor(
            entry.anchor_px,
            units,
            tf,
            fallback_radius_m=fallback_radius_m,
        )
        if unit is None:
            msg = f"Unmatched unit override anchor={entry.anchor_px} (name={entry.name!r})"
            logger.warning(msg)
            report.warnings.append(msg)
            continue

        if entry.ignore:
            unit.ignored = True
            report.ignored_count += 1
            report.hitl_override_count += 1
            continue

        if entry.name is not None:
            unit.name = entry.name
        if entry.category is not None:
            unit.category = entry.category
        if entry.aliases:
            unit.aliases = list(entry.aliases)
        unit.source = "manual_override"
        unit.confidence = 1.0
        unit.review_status = "verified"
        report.hitl_override_count += 1

    # Phase D: apply amenity and entrance marker overrides.
    amenity_entries = [
        e for e in overrides.amenities if e.level_id is None or e.level_id == level_id
    ]
    entrance_entries = [
        e for e in overrides.entrances if e.level_id is None or e.level_id == level_id
    ]
    pois = _apply_marker_overrides(
        stage3_output.pois,
        amenity_entries,
        section_name="amenity",
        default_kind="unknown",
        match_radius_px=marker_match_radius_px,
        report=report,
    )
    entrances = _apply_marker_overrides(
        stage3_output.entrances,
        entrance_entries,
        section_name="entrance",
        default_kind="entrance",
        match_radius_px=marker_match_radius_px,
        report=report,
    )

    merged_output = Stage3Output(
        venue_id=stage3_output.venue_id,
        level_id=stage3_output.level_id,
        source_image_shape=stage3_output.source_image_shape,
        meters_per_pixel=stage3_output.meters_per_pixel,
        bounds_m=stage3_output.bounds_m,
        units=units,
        corridor_geometry_m=stage3_output.corridor_geometry_m,
        entrances=entrances,
        pois=pois,
        hitl_override_count=stage3_output.hitl_override_count + report.hitl_override_count,
        ignored_count=stage3_output.ignored_count + report.ignored_count,
        merged_count=stage3_output.merged_count + report.merged_count,
        split_count=stage3_output.split_count + report.split_count,
    )
    return merged_output, report
