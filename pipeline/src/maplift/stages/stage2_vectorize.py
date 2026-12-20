"""Stage 2: Raster-to-vector polygonization, 0°/45°/90° angle snapping, and metric scaling.

Converts Stage 1 pixel masks into clean, valid Shapely polygons in local meters
(``1 unit = 1 meter``, ``+X`` right / ``+Y`` up) while preserving angled wings
such as Orchard Park Mall's ~45° southwest corridor (docs/cv-pipeline.md §3).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from maplift.config import DEFAULT_DATA_DIR, REPO_ROOT, VenueConfig, load_venue_config
from maplift.models import MarkerCandidate, Stage1Output, UnitKind
from maplift.stages.stage1_extract import load_stage1_interim

Polygonal = Polygon | MultiPolygon


@dataclass(slots=True)
class PixelMetricTransform:
    """Reversible transform between raw image pixels (+Y down) and local meters (+Y up)."""

    image_height: int
    image_width: int
    meters_per_pixel: float

    def px_to_m(self, x_px: float, y_px: float) -> tuple[float, float]:
        return (
            x_px * self.meters_per_pixel,
            (self.image_height - y_px) * self.meters_per_pixel,
        )

    def m_to_px(self, x_m: float, y_m: float) -> tuple[float, float]:
        return (
            x_m / self.meters_per_pixel,
            self.image_height - (y_m / self.meters_per_pixel),
        )

    def polygon_px_to_m(self, geom: Polygonal) -> Polygonal:
        scaled = shapely.transform(
            geom,
            lambda coords: np.column_stack(
                (
                    coords[:, 0] * self.meters_per_pixel,
                    (self.image_height - coords[:, 1]) * self.meters_per_pixel,
                )
            ),
        )
        return _orient_polygonal(scaled)


@dataclass(slots=True)
class VectorizedUnit:
    """Cleaned vector polygon for a single separated unit in local meters."""

    instance_id: int
    kind: UnitKind
    parent_instance_id: int | None
    area_m2: float
    geometry_m: Polygonal
    label_point_m: tuple[float, float]
    label_point_px: tuple[float, float]
    raw_vertices: int
    simplified_vertices: int


@dataclass(slots=True)
class Stage2Output:
    """Complete Stage 2 output for a single floor level."""

    venue_id: str
    level_id: str
    source_image_shape: tuple[int, int]  # (height, width)
    meters_per_pixel: float
    bounds_m: tuple[float, float, float, float]
    units: list[VectorizedUnit]
    corridor_geometry_m: Polygonal
    entrances: list[MarkerCandidate]
    pois: list[MarkerCandidate]
    raw_vertices: int
    simplified_vertices: int
    dropped_slivers: int


def _count_vertices(geom: Polygonal | Any) -> int:
    """Count exterior + hole vertices (excluding repeated closing vertex) for polygonal geoms."""
    if geom.is_empty:
        return 0
    if isinstance(geom, Polygon):
        count = max(len(geom.exterior.coords) - 1, 0)
        for ring in geom.interiors:
            count += max(len(ring.coords) - 1, 0)
        return count
    if isinstance(geom, MultiPolygon):
        return sum(_count_vertices(part) for part in geom.geoms)
    return 0


def _extract_polygonal(geom: Any) -> Polygonal:
    """Extract only Polygon/MultiPolygon parts from any Shapely geometry."""
    if geom.is_empty:
        return Polygon()
    if isinstance(geom, Polygon):
        return geom
    if isinstance(geom, MultiPolygon):
        return geom
    polys: list[Polygon] = []
    if hasattr(geom, "geoms"):
        for part in geom.geoms:
            extracted = _extract_polygonal(part)
            if isinstance(extracted, Polygon) and not extracted.is_empty:
                polys.append(extracted)
            elif isinstance(extracted, MultiPolygon):
                polys.extend(p for p in extracted.geoms if not p.is_empty)
    if not polys:
        return Polygon()
    if len(polys) == 1:
        return polys[0]
    return MultiPolygon(polys)


def _orient_polygonal(geom: Polygonal) -> Polygonal:
    """Ensure CCW exterior rings and CW interior holes."""
    if geom.is_empty:
        return geom
    if isinstance(geom, Polygon):
        return orient(geom, sign=1.0)
    return MultiPolygon([orient(part, sign=1.0) for part in geom.geoms if not part.is_empty])


def _clean_polygonal(geom: Any, grid_size_m: float = 0.05) -> Polygonal:
    """Snap to a metric precision grid, repair self-intersections, and normalize winding."""
    if geom.is_empty:
        return Polygon()
    repaired = shapely.make_valid(geom)
    snapped = shapely.set_precision(repaired, grid_size=grid_size_m)
    validated = shapely.make_valid(snapped)
    polys = _extract_polygonal(validated)
    return _orient_polygonal(polys)


def _nearest_canonical_axis(
    angle_deg: float,
    axes_deg: list[float],
    tolerance_deg: float,
) -> float | None:
    """Return nearest axis in [0, 180) if within ``tolerance_deg``, else ``None``."""
    mod_angle = angle_deg % 180.0
    best_axis: float | None = None
    best_diff = tolerance_deg + 1e-9
    for axis in axes_deg:
        norm_axis = axis % 180.0
        diff = abs(mod_angle - norm_axis)
        diff = min(diff, 180.0 - diff)
        if diff < best_diff:
            best_diff = diff
            best_axis = norm_axis
    return best_axis


def _intersect_lines(
    p1: np.ndarray,
    d1: np.ndarray,
    p2: np.ndarray,
    d2: np.ndarray,
) -> np.ndarray | None:
    """Intersect infinite 2D lines ``p1 + t*d1`` and ``p2 + u*d2``."""
    denom = float(d1[0] * d2[1] - d1[1] * d2[0])
    if abs(denom) < 0.15:
        return None
    diff = p2 - p1
    t = float(diff[0] * d2[1] - diff[1] * d2[0]) / denom
    return p1 + t * d1


def _simplify_and_snap_ring(
    contour: np.ndarray,
    *,
    epsilon_px: float,
    axes_deg: list[float],
    tolerance_deg: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Simplify a contour with Douglas-Peucker and snap segments to canonical axes.

    Returns ``(snapped_ring_xy, unsnapped_simplified_xy)``.
    """
    approx = cv2.approxPolyDP(contour, epsilon=epsilon_px, closed=True)
    pts = approx.reshape(-1, 2).astype(np.float64)
    if len(pts) < 3:
        pts = contour.reshape(-1, 2).astype(np.float64)
    if len(pts) < 3:
        return pts, pts

    n = len(pts)
    lines: list[tuple[np.ndarray, np.ndarray, float | None, float]] = []
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        vec = b - a
        length = float(np.hypot(vec[0], vec[1]))
        if length < 1e-6:
            continue
        angle = math.degrees(math.atan2(vec[1], vec[0]))
        axis = _nearest_canonical_axis(angle, axes_deg, tolerance_deg)
        if axis is not None:
            rad = math.radians(axis)
            direction = np.array([math.cos(rad), math.sin(rad)], dtype=np.float64)
            anchor = 0.5 * (a + b)
        else:
            direction = vec / length
            anchor = a
        lines.append((anchor, direction, axis, length))

    if len(lines) < 3:
        return pts, pts

    # Merge consecutive collinear segments snapped to the same canonical axis.
    merged: list[tuple[np.ndarray, np.ndarray, float | None, float]] = []
    collinear_tol = max(1.5, 1.5 * epsilon_px)
    for item in lines:
        anchor, direction, axis, length = item
        if merged and axis is not None and merged[-1][2] == axis:
            prev_anchor, prev_dir, _prev_axis, prev_len = merged[-1]
            # Perpendicular distance between parallel lines.
            delta = anchor - prev_anchor
            perp = abs(float(delta[0] * prev_dir[1] - delta[1] * prev_dir[0]))
            if perp <= collinear_tol:
                total_len = prev_len + length
                new_anchor = (prev_anchor * prev_len + anchor * length) / total_len
                merged[-1] = (new_anchor, prev_dir, axis, total_len)
                continue
        merged.append(item)

    if len(merged) >= 3 and merged[0][2] is not None and merged[0][2] == merged[-1][2]:
        a0, d0, ax0, l0 = merged[0]
        al, _dl, _axl, ll = merged[-1]
        delta = a0 - al
        perp = abs(float(delta[0] * d0[1] - delta[1] * d0[0]))
        if perp <= collinear_tol:
            total = l0 + ll
            merged[0] = ((a0 * l0 + al * ll) / total, d0, ax0, total)
            merged.pop()

    if len(merged) < 3:
        return pts, pts

    # Reconstruct corners via line-line intersection with near-parallel & overshoot guards.
    max_shift = max(6.0, 3.0 * epsilon_px)
    snapped_pts: list[np.ndarray] = []
    m = len(merged)
    for i in range(m):
        p_prev, d_prev, _ax_prev, _l_prev = merged[i - 1]
        p_curr, d_curr, _ax_curr, _l_curr = merged[i]
        fallback = 0.5 * (p_prev + p_curr) if m != n else pts[i]
        inter = _intersect_lines(p_prev, d_prev, p_curr, d_curr)
        if inter is None or float(np.linalg.norm(inter - fallback)) > max_shift:
            snapped_pts.append(fallback)
        else:
            snapped_pts.append(inter)

    return np.asarray(snapped_pts, dtype=np.float64), pts


def _ring_to_valid_polygon(
    shell_contour: np.ndarray,
    hole_contours: list[np.ndarray],
    *,
    epsilon_px: float,
    axes_deg: list[float],
    tolerance_deg: float,
) -> Polygonal:
    """Build a valid pixel-space Shapely polygon from outer contour + child holes."""
    snapped_shell, raw_shell = _simplify_and_snap_ring(
        shell_contour,
        epsilon_px=epsilon_px,
        axes_deg=axes_deg,
        tolerance_deg=tolerance_deg,
    )
    snapped_holes: list[np.ndarray] = []
    raw_holes: list[np.ndarray] = []
    for hole in hole_contours:
        sh, rh = _simplify_and_snap_ring(
            hole,
            epsilon_px=epsilon_px,
            axes_deg=axes_deg,
            tolerance_deg=tolerance_deg,
        )
        if len(sh) >= 3:
            snapped_holes.append(sh)
        if len(rh) >= 3:
            raw_holes.append(rh)

    ref_poly = _extract_polygonal(shapely.make_valid(Polygon(raw_shell, raw_holes)))
    if len(snapped_shell) < 3:
        return ref_poly

    cand_poly = _extract_polygonal(shapely.make_valid(Polygon(snapped_shell, snapped_holes)))
    if cand_poly.is_empty:
        return ref_poly

    # Guard against angle snapping distorting small/complex contours excessively.
    if ref_poly.area > 0 and abs(cand_poly.area - ref_poly.area) / ref_poly.area > 0.15:
        return ref_poly
    return cand_poly


def _vectorize_binary_mask_px(
    mask_u8: np.ndarray,
    *,
    epsilon_px: float,
    axes_deg: list[float],
    tolerance_deg: float,
) -> tuple[Polygonal, int]:
    """Extract, simplify, and angle-snap all polygons (with holes) from a binary uint8 mask.

    Returns ``(geometry_px, raw_vertex_count)``.
    """
    contours, hierarchy = cv2.findContours(mask_u8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if not contours or hierarchy is None:
        return Polygon(), 0

    hier = hierarchy[0]
    raw_vertices = sum(len(c) for c in contours)
    polys: list[Polygonal] = []

    for idx, contour in enumerate(contours):
        if int(hier[idx][3]) != -1:
            continue  # Child hole; handled with its parent exterior contour.
        if len(contour) < 3:
            continue
        holes: list[np.ndarray] = []
        child_idx = int(hier[idx][2])
        while child_idx != -1:
            if len(contours[child_idx]) >= 3:
                holes.append(contours[child_idx])
            child_idx = int(hier[child_idx][0])
        poly = _ring_to_valid_polygon(
            contour,
            holes,
            epsilon_px=epsilon_px,
            axes_deg=axes_deg,
            tolerance_deg=tolerance_deg,
        )
        if not poly.is_empty:
            polys.append(poly)

    if not polys:
        return Polygon(), raw_vertices
    merged = unary_union(polys) if len(polys) > 1 else polys[0]
    return _extract_polygonal(merged), raw_vertices


def vectorize_stage1(
    stage1_output: Stage1Output,
    config: VenueConfig,
    level_id: str,
) -> Stage2Output:
    """Run Stage 2 vectorization and metric scaling on a ``Stage1Output``."""
    _ = config.get_level(level_id)
    height, width = stage1_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=config.meters_per_pixel,
    )
    eps = config.stage2.simplify_epsilon_px
    axes = config.stage2.angle_snap_axes_deg
    tol = config.stage2.angle_snap_tolerance_deg
    min_area = config.stage2.min_polygon_area_m2

    units: list[VectorizedUnit] = []
    total_raw = 0
    total_simplified = 0
    dropped_slivers = 0

    for uid, meta in sorted(stage1_output.unit_metadata.items()):
        unit_mask = ((stage1_output.unit_instances == uid).astype(np.uint8)) * 255
        if not np.any(unit_mask):
            dropped_slivers += 1
            continue

        geom_px, raw_v = _vectorize_binary_mask_px(
            unit_mask,
            epsilon_px=eps,
            axes_deg=axes,
            tolerance_deg=tol,
        )
        if geom_px.is_empty:
            dropped_slivers += 1
            continue

        geom_m = _clean_polygonal(tf.polygon_px_to_m(geom_px))
        if geom_m.is_empty or geom_m.area < min_area:
            dropped_slivers += 1
            continue

        rep = geom_m.representative_point()
        label_m = (round(float(rep.x), 3), round(float(rep.y), 3))
        lx_px, ly_px = tf.m_to_px(label_m[0], label_m[1])
        label_px = (round(lx_px, 1), round(ly_px, 1))
        simp_v = _count_vertices(geom_m)

        total_raw += raw_v
        total_simplified += simp_v
        units.append(
            VectorizedUnit(
                instance_id=uid,
                kind=meta.kind,
                parent_instance_id=meta.parent_instance_id,
                area_m2=round(float(geom_m.area), 2),
                geometry_m=geom_m,
                label_point_m=label_m,
                label_point_px=label_px,
                raw_vertices=raw_v,
                simplified_vertices=simp_v,
            )
        )

    corridor_px, corr_raw = _vectorize_binary_mask_px(
        stage1_output.corridor_mask,
        epsilon_px=eps,
        axes_deg=axes,
        tolerance_deg=tol,
    )
    corridor_m = _clean_polygonal(tf.polygon_px_to_m(corridor_px)) if not corridor_px.is_empty else Polygon()
    corr_simp = _count_vertices(corridor_m)
    total_raw += corr_raw
    total_simplified += corr_simp

    bounds_m = (
        0.0,
        0.0,
        round(width * config.meters_per_pixel, 2),
        round(height * config.meters_per_pixel, 2),
    )

    return Stage2Output(
        venue_id=config.venue_id,
        level_id=level_id,
        source_image_shape=(height, width),
        meters_per_pixel=config.meters_per_pixel,
        bounds_m=bounds_m,
        units=units,
        corridor_geometry_m=corridor_m,
        entrances=list(stage1_output.entrances),
        pois=list(stage1_output.pois),
        raw_vertices=total_raw,
        simplified_vertices=total_simplified,
        dropped_slivers=dropped_slivers,
    )


def compute_stage2_metrics(output: Stage2Output) -> dict[str, int | float]:
    """Compute Stage 2 metrics matching docs/schema.md §3.4."""
    reduction = (
        (1.0 - (output.simplified_vertices / output.raw_vertices)) * 100.0
        if output.raw_vertices > 0
        else 0.0
    )
    return {
        "raw_vertices": output.raw_vertices,
        "simplified_vertices": output.simplified_vertices,
        "vertex_reduction_pct": round(reduction, 1),
    }


def save_stage2_interim(
    output: Stage2Output,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """Persist Stage 2 vector polygons and metrics to ``data/interim/<venue>/``."""
    out_dir = data_dir / "interim" / output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{output.level_id}_stage2.json"

    payload = {
        "venue_id": output.venue_id,
        "level_id": output.level_id,
        "source_image_shape": list(output.source_image_shape),
        "meters_per_pixel": output.meters_per_pixel,
        "bounds_m": list(output.bounds_m),
        "dropped_slivers": output.dropped_slivers,
        "corridor_geometry_m": mapping(output.corridor_geometry_m)
        if not output.corridor_geometry_m.is_empty
        else None,
        "units": [
            {
                "instance_id": u.instance_id,
                "kind": u.kind,
                "parent_instance_id": u.parent_instance_id,
                "area_m2": u.area_m2,
                "geometry_m": mapping(u.geometry_m),
                "label_point_m": list(u.label_point_m),
                "label_point_px": list(u.label_point_px),
                "raw_vertices": u.raw_vertices,
                "simplified_vertices": u.simplified_vertices,
            }
            for u in output.units
        ],
        "entrances": [asdict(m) for m in output.entrances],
        "pois": [asdict(m) for m in output.pois],
        "metrics": compute_stage2_metrics(output),
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def load_stage2_interim(
    venue_id: str,
    level_id: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Stage2Output:
    """Load persisted Stage 2 output from ``data/interim/<venue>/``."""
    in_path = data_dir / "interim" / venue_id / f"{level_id}_stage2.json"
    if not in_path.is_file():
        raise FileNotFoundError(
            f"Stage 2 interim output not found for '{venue_id}/{level_id}' at {in_path}. "
            f"Run 'uv run maplift stage2 {venue_id}' first."
        )

    payload = json.loads(in_path.read_text(encoding="utf-8"))
    corridor_raw = payload.get("corridor_geometry_m")
    corridor_geom = _extract_polygonal(shape(corridor_raw)) if corridor_raw else Polygon()

    units = [
        VectorizedUnit(
            instance_id=int(u["instance_id"]),
            kind=u["kind"],
            parent_instance_id=u["parent_instance_id"],
            area_m2=float(u["area_m2"]),
            geometry_m=_extract_polygonal(shape(u["geometry_m"])),
            label_point_m=(float(u["label_point_m"][0]), float(u["label_point_m"][1])),
            label_point_px=(float(u["label_point_px"][0]), float(u["label_point_px"][1])),
            raw_vertices=int(u["raw_vertices"]),
            simplified_vertices=int(u["simplified_vertices"]),
        )
        for u in payload["units"]
    ]
    metrics = payload["metrics"]
    return Stage2Output(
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
        raw_vertices=int(metrics["raw_vertices"]),
        simplified_vertices=int(metrics["simplified_vertices"]),
        dropped_slivers=int(payload.get("dropped_slivers", 0)),
    )


def run_stage2(
    venue: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
    render_debug: bool = True,
) -> dict[str, tuple[Stage2Output, Path]]:
    """Run Stage 2 vectorization for all configured levels of ``venue``."""
    from maplift.adapters import load_image_bgr
    from maplift.debug import render_stage2_debug

    config = load_venue_config(venue, data_dir=data_dir)
    multi_level = len(config.levels) > 1
    results: dict[str, tuple[Stage2Output, Path]] = {}
    for level in config.levels:
        stage1_out = load_stage1_interim(config.venue_id, level.level_id, data_dir=data_dir)
        stage2_out = vectorize_stage1(stage1_out, config, level.level_id)
        out_path = save_stage2_interim(stage2_out, data_dir=data_dir)
        if render_debug:
            source_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
            render_stage2_debug(
                stage2_out,
                source_bgr,
                data_dir=data_dir,
                multi_level=multi_level,
            )
        results[level.level_id] = (stage2_out, out_path)
    return results
