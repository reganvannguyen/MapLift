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

from shapely.geometry import Point
from shapely.ops import unary_union

from maplift.config import MarkerOverride, PointPx, UnitOverride, VenueOverrides
from maplift.models import MarkerCandidate, MarkerKind
from maplift.stages.stage2_vectorize import PixelMetricTransform, _clean_polygonal
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output

logger = logging.getLogger(__name__)

_VALID_MARKER_KINDS: set[str] = set(get_args(MarkerKind))


@dataclass(slots=True)
class OverrideMergeReport:
    """Summary counters and non-fatal warnings returned by ``apply_overrides``."""

    hitl_override_count: int = 0
    ignored_count: int = 0
    merged_count: int = 0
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

    # Phase A: merge fragmented polygons first so subsequent label edits hit merged targets.
    _apply_unit_merges(units, merge_entries, tf, fallback_radius_m, report)

    # Phase B: apply ignore / name / category / aliases overrides on active units.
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

    # Phase C: apply amenity and entrance marker overrides.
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
    )
    return merged_output, report
