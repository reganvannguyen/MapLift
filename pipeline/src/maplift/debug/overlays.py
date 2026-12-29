"""Reusable visual debug overlay renderers for MapLift pipeline stages.

Every overlay prepends a fixed ``HEADER_HEIGHT`` banner above the 1:1 map canvas so every
pixel beneath the banner aligns pixel-for-pixel with the raw source floorplan image.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from shapely.geometry import MultiPolygon, Polygon

from maplift.config import DEFAULT_DATA_DIR
from maplift.models import MarkerCandidate, Stage1Output

if TYPE_CHECKING:
    from maplift.stages.stage2_vectorize import PixelMetricTransform, Stage2Output
    from maplift.stages.stage3_labels import Stage3Output
    from maplift.stages.stage4_graph import Stage4Output

HEADER_HEIGHT = 76
CORRIDOR_TINT_BGR = (235, 215, 180)
CORRIDOR_STROKE_BGR = (180, 145, 95)

UNIT_KIND_STYLES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    # kind -> (stroke_bgr, fill_bgr)
    "anchor": ((155, 95, 40), (195, 150, 105)),
    "inline": ((85, 135, 35), (145, 190, 95)),
    "kiosk": ((20, 125, 220), (85, 175, 240)),
    "room": ((150, 80, 120), (195, 145, 175)),
}

REVIEW_STATUS_STYLES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    # review_status -> (stroke_bgr, fill_bgr)
    "confident": ((45, 145, 55), (90, 195, 100)),
    "needs_review": ((20, 140, 225), (80, 185, 245)),
    "missing": ((50, 55, 205), (95, 105, 235)),
    "verified": ((195, 110, 30), (225, 165, 90)),
}


def debug_filename(level_id: str, base_name: str, *, multi_level: bool) -> str:
    """Return canonical debug PNG filename (prefixed by level_id for multi-floor venues)."""
    return f"{level_id}_{base_name}" if multi_level else base_name


def colorize_instance_map(label_map: np.ndarray, *, seed: int = 7) -> np.ndarray:
    """Map an ``int32`` instance label array into distinct deterministic BGR colors."""
    rng = np.random.default_rng(seed)
    max_id = int(label_map.max()) if label_map.size > 0 else 0
    palette = np.zeros((max_id + 1, 3), dtype=np.uint8)
    palette[0] = (246, 246, 246)
    for uid in range(1, max_id + 1):
        hue = int((uid * 47) % 180)
        sat = int(rng.integers(110, 210))
        val = int(rng.integers(155, 238))
        palette[uid] = cv2.cvtColor(np.uint8([[[hue, sat, val]]]), cv2.COLOR_HSV2BGR)[0, 0]
    return palette[label_map]


def blend_mask_tint(
    canvas: np.ndarray,
    mask: np.ndarray,
    color_bgr: tuple[int, int, int],
    alpha: float = 0.45,
) -> np.ndarray:
    """Alpha-blend a solid BGR tint over truthy pixels of ``mask`` and return a new array."""
    out = canvas.copy()
    mask_bool = mask > 0
    if not np.any(mask_bool):
        return out
    color = np.asarray(color_bgr, dtype=np.float32)
    blended = out[mask_bool].astype(np.float32) * (1.0 - alpha) + color * alpha
    out[mask_bool] = np.clip(np.round(blended), 0, 255).astype(np.uint8)
    return out


def add_header_banner(
    image: np.ndarray,
    title: str,
    subtitle: str = "",
    legend_items: list[tuple[str, tuple[int, int, int]]] | None = None,
) -> np.ndarray:
    """Prepend a crisp white header banner with title, subtitle, and optional color legend."""
    height, width = image.shape[:2]
    canvas = np.full((height + HEADER_HEIGHT, width, 3), 255, dtype=np.uint8)
    canvas[HEADER_HEIGHT:, :] = image
    cv2.line(canvas, (0, HEADER_HEIGHT - 1), (width, HEADER_HEIGHT - 1), (212, 216, 222), 1)

    font = cv2.FONT_HERSHEY_SIMPLEX
    title_scale = 0.78 if width >= 1100 else 0.62
    cv2.putText(canvas, title, (24, 31), font, title_scale, (25, 32, 44), 2, cv2.LINE_AA)
    if subtitle:
        sub_scale = 0.50 if width >= 1100 else 0.42
        cv2.putText(canvas, subtitle, (24, 57), font, sub_scale, (85, 95, 110), 1, cv2.LINE_AA)

    if legend_items and width >= 700:
        cursor_x = width - 24
        for label, color_bgr in reversed(legend_items):
            (tw, _th), _ = cv2.getTextSize(label, font, 0.46, 1)
            text_x = cursor_x - tw
            box_x1 = text_x - 20
            box_x2 = box_x1 + 13
            cv2.putText(canvas, label, (text_x, 42), font, 0.46, (50, 60, 72), 1, cv2.LINE_AA)
            cv2.rectangle(canvas, (box_x1, 30), (box_x2, 43), color_bgr, thickness=-1)
            cv2.rectangle(canvas, (box_x1, 30), (box_x2, 43), (80, 90, 100), thickness=1)
            cursor_x = box_x1 - 22

    return canvas


def draw_markers(
    canvas: np.ndarray,
    entrances: list[MarkerCandidate],
    pois: list[MarkerCandidate],
) -> None:
    """Draw crisp indoor POI circles and perimeter entrance diamonds in place."""
    max_dim = max(canvas.shape[:2])
    radius = max(5, min(10, round(0.0055 * max_dim)))
    stroke = 2 if radius <= 7 else 3

    for poi in pois:
        cx, cy = round(poi.x_px), round(poi.y_px)
        cv2.circle(canvas, (cx, cy), radius, (20, 20, 20), thickness=stroke, lineType=cv2.LINE_AA)
        cv2.circle(
            canvas,
            (cx, cy),
            max(2, radius // 3),
            (255, 255, 255),
            thickness=-1,
            lineType=cv2.LINE_AA,
        )

    for ent in entrances:
        cx, cy = round(ent.x_px), round(ent.y_px)
        pts = np.array(
            [[cx, cy - radius], [cx + radius, cy], [cx, cy + radius], [cx - radius, cy]],
            dtype=np.int32,
        )
        cv2.polylines(
            canvas,
            [pts],
            isClosed=True,
            color=(215, 75, 20),
            thickness=stroke,
            lineType=cv2.LINE_AA,
        )


def _ring_m_to_px_array(
    coords: list[tuple[float, float]] | list[tuple[float, ...]],
    tf: PixelMetricTransform,
) -> np.ndarray:
    pts = [tf.m_to_px(float(x), float(y)) for x, y, *_ in coords]
    return np.rint(np.asarray(pts, dtype=np.float64)).astype(np.int32)


def draw_polygonal_px(
    canvas: np.ndarray,
    geom_m: Polygon | MultiPolygon,
    tf: PixelMetricTransform,
    *,
    stroke_bgr: tuple[int, int, int],
    fill_bgr: tuple[int, int, int] | None = None,
    fill_alpha: float = 0.18,
    thickness: int = 2,
) -> None:
    """Draw a metric Shapely Polygon/MultiPolygon (with holes) onto a pixel BGR canvas."""
    if geom_m.is_empty:
        return
    parts = [geom_m] if isinstance(geom_m, Polygon) else list(geom_m.geoms)
    height, width = canvas.shape[:2]

    if fill_bgr is not None and fill_alpha > 0:
        fill_mask = np.zeros((height, width), dtype=np.uint8)
        for poly in parts:
            if poly.is_empty:
                continue
            ext = _ring_m_to_px_array(list(poly.exterior.coords), tf)
            cv2.fillPoly(fill_mask, [ext], 255)
            for hole in poly.interiors:
                hole_pts = _ring_m_to_px_array(list(hole.coords), tf)
                cv2.fillPoly(fill_mask, [hole_pts], 0)
        canvas[:] = blend_mask_tint(canvas, fill_mask, fill_bgr, alpha=fill_alpha)

    for poly in parts:
        if poly.is_empty:
            continue
        ext = _ring_m_to_px_array(list(poly.exterior.coords), tf)
        cv2.polylines(canvas, [ext], isClosed=True, color=stroke_bgr, thickness=thickness, lineType=cv2.LINE_AA)
        for hole in poly.interiors:
            hole_pts = _ring_m_to_px_array(list(hole.coords), tf)
            cv2.polylines(
                canvas,
                [hole_pts],
                isClosed=True,
                color=stroke_bgr,
                thickness=max(1, thickness - 1),
                lineType=cv2.LINE_AA,
            )


def render_stage1_debug(
    stage1_output: Stage1Output,
    *,
    venue_id: str,
    level_id: str,
    data_dir: Path = DEFAULT_DATA_DIR,
    multi_level: bool = False,
) -> tuple[Path, Path]:
    """Render Stage 1 debug PNGs into ``data/debug/<venue>/``."""
    out_dir = data_dir / "debug" / venue_id
    out_dir.mkdir(parents=True, exist_ok=True)

    height, width = stage1_output.source_image_shape
    palette_raw = stage1_output.debug_layers.get("palette_clusters")
    if palette_raw is None:
        palette_raw = colorize_instance_map(stage1_output.unit_instances)

    palette_img = add_header_banner(
        palette_raw,
        title=f"Stage 1: LAB Palette Clusters - {venue_id} ({level_id})",
        subtitle=f"Resolution: {width}x{height} px | Quantized LAB K-Means swatches",
    )
    palette_path = out_dir / debug_filename(
        level_id,
        "01_palette_clusters.png",
        multi_level=multi_level,
    )
    cv2.imwrite(str(palette_path), palette_img)

    inst_canvas = colorize_instance_map(stage1_output.unit_instances)
    inst_canvas = blend_mask_tint(inst_canvas, stage1_output.corridor_mask, CORRIDOR_TINT_BGR, 0.58)
    draw_markers(inst_canvas, stage1_output.entrances, stage1_output.pois)

    anchors = sum(1 for m in stage1_output.unit_metadata.values() if m.kind == "anchor")
    inline = sum(1 for m in stage1_output.unit_metadata.values() if m.kind == "inline")
    kiosks = sum(1 for m in stage1_output.unit_metadata.values() if m.kind == "kiosk")
    corridor_px = int(np.count_nonzero(stage1_output.corridor_mask))
    subtitle = (
        f"{len(stage1_output.unit_metadata)} units "
        f"({anchors} anchors, {inline} inline, {kiosks} kiosks) | "
        f"corridor: {corridor_px:,} px | "
        f"{len(stage1_output.entrances)} entrances, {len(stage1_output.pois)} POIs"
    )
    legend = [
        ("Corridor", CORRIDOR_TINT_BGR),
        ("POI icon", (20, 20, 20)),
        ("Entrance", (215, 75, 20)),
    ]
    inst_img = add_header_banner(
        inst_canvas,
        title=f"Stage 1: Unit Instances & Corridor Mask - {venue_id} ({level_id})",
        subtitle=subtitle,
        legend_items=legend,
    )
    inst_path = out_dir / debug_filename(
        level_id,
        "01_instances_and_corridor.png",
        multi_level=multi_level,
    )
    cv2.imwrite(str(inst_path), inst_img)
    return palette_path, inst_path


def render_stage2_debug(
    stage2_output: Stage2Output,
    source_image_bgr: np.ndarray,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    multi_level: bool = False,
) -> Path:
    """Render Stage 2 vector polygons overlaid on a lightened copy of the raw floorplan."""
    from maplift.stages.stage2_vectorize import PixelMetricTransform, compute_stage2_metrics

    out_dir = data_dir / "debug" / stage2_output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)

    height, width = stage2_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=stage2_output.meters_per_pixel,
    )

    # Fade the original raster lightly so vector edges pop while staying verifiable pixel-for-pixel.
    canvas = np.clip(
        source_image_bgr.astype(np.float32) * 0.35 + 255.0 * 0.65,
        0,
        255,
    ).astype(np.uint8)

    if not stage2_output.corridor_geometry_m.is_empty:
        draw_polygonal_px(
            canvas,
            stage2_output.corridor_geometry_m,
            tf,
            stroke_bgr=CORRIDOR_STROKE_BGR,
            fill_bgr=CORRIDOR_TINT_BGR,
            fill_alpha=0.28,
            thickness=1,
        )

    for unit in stage2_output.units:
        stroke_bgr, fill_bgr = UNIT_KIND_STYLES.get(unit.kind, UNIT_KIND_STYLES["inline"])
        draw_polygonal_px(
            canvas,
            unit.geometry_m,
            tf,
            stroke_bgr=stroke_bgr,
            fill_bgr=fill_bgr,
            fill_alpha=0.16,
            thickness=2,
        )
        lx, ly = round(unit.label_point_px[0]), round(unit.label_point_px[1])
        cv2.circle(canvas, (lx, ly), 3, stroke_bgr, thickness=-1, lineType=cv2.LINE_AA)

    metrics = compute_stage2_metrics(stage2_output)
    subtitle = (
        f"{len(stage2_output.units)} units | "
        f"vertices: {metrics['raw_vertices']:,} -> {metrics['simplified_vertices']:,} "
        f"({metrics['vertex_reduction_pct']}% reduction) | "
        f"bounds: {stage2_output.bounds_m[2]}x{stage2_output.bounds_m[3]} m"
    )
    legend = [
        ("Anchor", UNIT_KIND_STYLES["anchor"][0]),
        ("Inline", UNIT_KIND_STYLES["inline"][0]),
        ("Kiosk", UNIT_KIND_STYLES["kiosk"][0]),
        ("Corridor", CORRIDOR_STROKE_BGR),
    ]
    out_img = add_header_banner(
        canvas,
        title=f"Stage 2: 0/45/90 Vector Polygons - {stage2_output.venue_id} ({stage2_output.level_id})",
        subtitle=subtitle,
        legend_items=legend,
    )
    out_path = out_dir / debug_filename(
        stage2_output.level_id,
        "02_vector_polygons.png",
        multi_level=multi_level,
    )
    cv2.imwrite(str(out_path), out_img)
    return out_path


def render_stage3_debug(
    stage3_output: Stage3Output,
    source_image_bgr: np.ndarray,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    multi_level: bool = False,
) -> Path:
    """Render Stage 3 OCR review-status overlay into ``data/debug/<venue>/``."""
    from maplift.stages.stage2_vectorize import PixelMetricTransform
    from maplift.stages.stage3_labels import compute_stage3_metrics

    out_dir = data_dir / "debug" / stage3_output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)

    height, width = stage3_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=stage3_output.meters_per_pixel,
    )
    canvas = np.clip(
        source_image_bgr.astype(np.float32) * 0.25 + 255.0 * 0.75,
        0,
        255,
    ).astype(np.uint8)

    font = cv2.FONT_HERSHEY_SIMPLEX
    for unit in stage3_output.units:
        if unit.ignored:
            continue
        stroke_bgr, fill_bgr = REVIEW_STATUS_STYLES.get(
            unit.review_status,
            REVIEW_STATUS_STYLES["missing"],
        )
        draw_polygonal_px(
            canvas,
            unit.geometry_m,
            tf,
            stroke_bgr=stroke_bgr,
            fill_bgr=fill_bgr,
            fill_alpha=0.22,
            thickness=2,
        )
        if unit.name:
            label = unit.name if len(unit.name) <= 16 else f"{unit.name[:14]}.."
            font_scale = 0.36 if unit.area_m2 >= 250 else 0.28
            (tw, th), _ = cv2.getTextSize(label, font, font_scale, 1)
            lx = max(2, min(width - tw - 2, round(unit.label_point_px[0]) - tw // 2))
            ly = max(th + 2, min(height - 2, round(unit.label_point_px[1]) + th // 2))
            cv2.putText(canvas, label, (lx, ly), font, font_scale, (25, 25, 25), 2, cv2.LINE_AA)
            cv2.putText(canvas, label, (lx, ly), font, font_scale, (255, 255, 255), 1, cv2.LINE_AA)

    metrics = compute_stage3_metrics(stage3_output)
    subtitle = (
        f"confident: {metrics['auto_labeled_pct']}% | "
        f"needs review: {metrics['needs_review_pct']}% | "
        f"missing: {metrics['missing_pct']}% | "
        f"HITL overrides: {metrics['hitl_override_count']}"
    )
    legend = [
        ("Confident", REVIEW_STATUS_STYLES["confident"][0]),
        ("Review", REVIEW_STATUS_STYLES["needs_review"][0]),
        ("Missing", REVIEW_STATUS_STYLES["missing"][0]),
        ("Verified", REVIEW_STATUS_STYLES["verified"][0]),
    ]
    out_img = add_header_banner(
        canvas,
        title=f"Stage 3: Local OCR Confidence - {stage3_output.venue_id} ({stage3_output.level_id})",
        subtitle=subtitle,
        legend_items=legend,
    )
    out_path = out_dir / debug_filename(
        stage3_output.level_id,
        "03_ocr_review_overlay.png",
        multi_level=multi_level,
    )
    cv2.imwrite(str(out_path), out_img)
    return out_path


def render_stage4_debug(
    stage4_output: Stage4Output,
    stage3_output: Stage3Output,
    source_image_bgr: np.ndarray,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    multi_level: bool = False,
) -> Path:
    """Render Stage 4 skeleton, doorways, snap connectors, and exterior-only flags."""
    from maplift.stages.stage2_vectorize import PixelMetricTransform
    from maplift.stages.stage4_graph import compute_stage4_metrics

    out_dir = data_dir / "debug" / stage4_output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)

    height, width = stage4_output.source_image_shape
    tf = PixelMetricTransform(
        image_height=height,
        image_width=width,
        meters_per_pixel=stage4_output.meters_per_pixel,
    )
    canvas = np.clip(
        source_image_bgr.astype(np.float32) * 0.25 + 255.0 * 0.75,
        0,
        255,
    ).astype(np.uint8)

    exterior_ids = set(stage4_output.exterior_only_unit_ids)
    for unit in stage3_output.units:
        if unit.ignored:
            continue
        if unit.instance_id in exterior_ids:
            draw_polygonal_px(
                canvas,
                unit.geometry_m,
                tf,
                stroke_bgr=(50, 45, 205),
                fill_bgr=(115, 105, 235),
                fill_alpha=0.28,
                thickness=2,
            )
        else:
            draw_polygonal_px(
                canvas,
                unit.geometry_m,
                tf,
                stroke_bgr=(155, 162, 170),
                fill_bgr=(215, 220, 226),
                fill_alpha=0.14,
                thickness=1,
            )

    nodes_by_id = {n.id: n for n in stage4_output.routing_graph.nodes}
    node_px: dict[str, tuple[int, int]] = {}
    for nid, node in nodes_by_id.items():
        px, py = tf.m_to_px(node.x, node.y)
        node_px[nid] = (round(px), round(py))

    # Draw corridor skeleton edges first, then door connector snap lines on top.
    corridor_color = (185, 130, 20)
    connector_color = (20, 145, 240)
    door_color = (45, 165, 55)
    entrance_color = (215, 75, 20)
    amenity_color = (185, 60, 155)
    disconnected_color = (30, 30, 220)

    for edge in stage4_output.routing_graph.edges:
        if edge.kind != "corridor":
            continue
        p1 = node_px.get(edge.source)
        p2 = node_px.get(edge.target)
        if p1 is not None and p2 is not None:
            cv2.line(canvas, p1, p2, corridor_color, 2, cv2.LINE_AA)

    for edge in stage4_output.routing_graph.edges:
        if edge.kind == "corridor":
            continue
        p1 = node_px.get(edge.source)
        p2 = node_px.get(edge.target)
        if p1 is not None and p2 is not None:
            cv2.line(canvas, p1, p2, connector_color, 2, cv2.LINE_AA)

    max_dim = max(height, width)
    marker_r = max(4, min(7, round(0.004 * max_dim)))
    disconnected = set(stage4_output.disconnected_node_ids)

    for nid, node in nodes_by_id.items():
        cx, cy = node_px[nid]
        if node.kind == "corridor":
            cv2.circle(canvas, (cx, cy), 2, corridor_color, thickness=-1, lineType=cv2.LINE_AA)
        elif node.kind == "opening":
            cv2.circle(canvas, (cx, cy), marker_r - 1, door_color, thickness=-1, lineType=cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), marker_r - 1, (255, 255, 255), thickness=1, lineType=cv2.LINE_AA)
        elif node.kind == "entrance":
            pts = np.array(
                [[cx, cy - marker_r], [cx + marker_r, cy], [cx, cy + marker_r], [cx - marker_r, cy]],
                dtype=np.int32,
            )
            cv2.fillPoly(canvas, [pts], entrance_color, lineType=cv2.LINE_AA)
            cv2.polylines(canvas, [pts], isClosed=True, color=(255, 255, 255), thickness=1, lineType=cv2.LINE_AA)
        elif node.kind == "amenity":
            r = marker_r - 1
            cv2.rectangle(canvas, (cx - r, cy - r), (cx + r, cy + r), amenity_color, thickness=-1)
            cv2.rectangle(canvas, (cx - r, cy - r), (cx + r, cy + r), (255, 255, 255), thickness=1)

        if nid in disconnected:
            cv2.circle(canvas, (cx, cy), marker_r + 3, disconnected_color, thickness=2, lineType=cv2.LINE_AA)

    metrics = compute_stage4_metrics(stage4_output)
    subtitle = (
        f"skeleton: {metrics['skeleton_nodes']} nodes, {metrics['skeleton_edges']} edges | "
        f"spurs pruned: {metrics['spurs_pruned']} | "
        f"coverage: {metrics['connected_unit_coverage_pct']}% | "
        f"exterior-only: {len(stage4_output.exterior_only_unit_ids)}"
    )
    legend = [
        ("Skeleton", corridor_color),
        ("Snap", connector_color),
        ("Door", door_color),
        ("Entrance", entrance_color),
        ("Amenity", amenity_color),
        ("Exterior-only", (50, 45, 205)),
    ]
    out_img = add_header_banner(
        canvas,
        title=f"Stage 4: Skeleton & Doorways - {stage4_output.venue_id} ({stage4_output.level_id})",
        subtitle=subtitle,
        legend_items=legend,
    )
    out_path = out_dir / debug_filename(
        stage4_output.level_id,
        "04_skeleton_and_doors.png",
        multi_level=multi_level,
    )
    cv2.imwrite(str(out_path), out_img)
    return out_path
