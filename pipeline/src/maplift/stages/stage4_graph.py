"""Stage 4: Corridor skeletonization, spur pruning, doorway snapping, and routing graph.

Turns Stage 1's binary ``corridor_mask`` and Stage 3's labeled/overridden units,
entrances, and POIs into a connected, metric-weighted ``RoutingGraph`` (NetworkX)
with automatic doorway placement, perpendicular edge-projection snapping, and
exterior-only unit flagging (docs/cv-pipeline.md §5, docs/schema.md §3.3).
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import cv2
import networkx as nx
import numpy as np
import sknw
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, nearest_points, unary_union
from skimage.morphology import skeletonize

from maplift.config import DEFAULT_DATA_DIR, REPO_ROOT, VenueConfig, load_venue_config
from maplift.models import GraphEdge, GraphNode, MarkerKind, RoutingGraph
from maplift.stages.stage1_extract import load_stage1_interim
from maplift.stages.stage2_vectorize import PixelMetricTransform, Polygonal
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output, load_stage3_interim

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class OpeningCandidate:
    """Computed unit doorway or exterior building entrance in local meters."""

    opening_id: str
    level_id: str
    ordinal: int
    category: Literal["door", "entrance"]
    name: str | None
    aliases: list[str]
    unit_instance_id: int | None
    x_m: float
    y_m: float
    graph_node_id: str | None = None
    snap_dist_m: float | None = None


@dataclass(slots=True)
class SnappedAmenity:
    """Indoor POI amenity snapped onto the corridor routing graph."""

    amenity_id: str
    level_id: str
    ordinal: int
    kind: MarkerKind
    name: str | None
    x_m: float
    y_m: float
    graph_node_id: str | None = None
    snap_dist_m: float | None = None


@dataclass(slots=True)
class Stage4Output:
    """Complete Stage 4 routing graph output for a single floor level."""

    venue_id: str
    level_id: str
    ordinal: int
    source_image_shape: tuple[int, int]  # (height, width)
    meters_per_pixel: float
    bounds_m: tuple[float, float, float, float]
    routing_graph: RoutingGraph
    openings: list[OpeningCandidate] = field(default_factory=list)
    amenities: list[SnappedAmenity] = field(default_factory=list)
    exterior_only_unit_ids: list[int] = field(default_factory=list)
    disconnected_node_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skeleton_nodes: int = 0
    skeleton_edges: int = 0
    spurs_pruned: int = 0
    connected_unit_coverage_pct: float = 0.0


def _rasterize_units_mask(
    active_units: Sequence[LabeledUnit],
    tf: PixelMetricTransform,
    height: int,
    width: int,
) -> np.ndarray:
    """Rasterize active unit polygons into a uint8 HxW mask (0/255)."""
    mask = np.zeros((height, width), dtype=np.uint8)
    for unit in active_units:
        if unit.ignored or unit.geometry_m.is_empty:
            continue
        parts = (
            [unit.geometry_m]
            if isinstance(unit.geometry_m, Polygon)
            else list(unit.geometry_m.geoms)
        )
        for poly in parts:
            if poly.is_empty:
                continue
            ext_pts = [tf.m_to_px(float(x), float(y)) for x, y, *_ in poly.exterior.coords]
            ext_arr = np.rint(np.asarray(ext_pts, dtype=np.float64)).astype(np.int32)
            cv2.fillPoly(mask, [ext_arr], 255)
            for hole in poly.interiors:
                hole_pts = [tf.m_to_px(float(x), float(y)) for x, y, *_ in hole.coords]
                hole_arr = np.rint(np.asarray(hole_pts, dtype=np.float64)).astype(np.int32)
                cv2.fillPoly(mask, [hole_arr], 0)
    return mask


def clean_corridor_mask(
    corridor_mask: np.ndarray,
    active_units: Sequence[LabeledUnit],
    tf: PixelMetricTransform,
    *,
    max_hole_area_px: int = 400,
    max_door_snap_dist_m: float = 8.0,
    markers_px: Sequence[tuple[float, float]] = (),
) -> np.ndarray:
    """Remove pinholes, non-unit icon holes, and thin border strips without pinching hallways."""
    mask = np.where(corridor_mask > 0, 255, 0).astype(np.uint8)
    if not np.any(mask):
        return mask

    h, w = mask.shape[:2]
    unit_mask = _rasterize_units_mask(active_units, tf, h, w)

    # 1. Fill small interior holes that do not overlap any active unit polygon.
    inv = (mask == 0).astype(np.uint8)
    num_h, labels_h, stats_h, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    for label_id in range(1, num_h):
        x = int(stats_h[label_id, cv2.CC_STAT_LEFT])
        y = int(stats_h[label_id, cv2.CC_STAT_TOP])
        bw = int(stats_h[label_id, cv2.CC_STAT_WIDTH])
        bh = int(stats_h[label_id, cv2.CC_STAT_HEIGHT])
        area = int(stats_h[label_id, cv2.CC_STAT_AREA])
        touches_border = x == 0 or y == 0 or (x + bw) >= w or (y + bh) >= h
        if touches_border or area > max_hole_area_px:
            continue
        hole_bool = labels_h == label_id
        if not np.any(unit_mask[hole_bool] > 0):
            mask[hole_bool] = 255

    # 2. Gentle morphological closing (3x3 ellipse) and non-pinching opening (3x3 ellipse).
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k3)
    num_before, _ = cv2.connectedComponents((closed > 0).astype(np.uint8), connectivity=8)

    opened = cv2.morphologyEx(closed, cv2.MORPH_OPEN, k3)
    if np.any(opened):
        num_after, _ = cv2.connectedComponents((opened > 0).astype(np.uint8), connectivity=8)
        if num_after <= num_before:
            mask = opened
        else:
            mask = closed
    else:
        mask = closed

    # 3. Drop degenerate image-border strip artifacts while keeping real disconnected wings.
    num_fg, labels_fg, stats_fg, _ = cv2.connectedComponentsWithStats(
        (mask > 0).astype(np.uint8), connectivity=8
    )
    if num_fg > 2:
        areas = [int(stats_fg[i, cv2.CC_STAT_AREA]) for i in range(1, num_fg)]
        largest_area = max(areas)
        marker_pts_m = [Point(tf.px_to_m(mx, my)) for mx, my in markers_px]
        valid_units = [u for u in active_units if not u.ignored and not u.geometry_m.is_empty]

        keep_mask = np.zeros_like(mask)
        for label_id in range(1, num_fg):
            x = int(stats_fg[label_id, cv2.CC_STAT_LEFT])
            y = int(stats_fg[label_id, cv2.CC_STAT_TOP])
            bw = int(stats_fg[label_id, cv2.CC_STAT_WIDTH])
            bh = int(stats_fg[label_id, cv2.CC_STAT_HEIGHT])
            area = int(stats_fg[label_id, cv2.CC_STAT_AREA])

            if area == largest_area:
                keep_mask[labels_fg == label_id] = 255
                continue

            touches_near_border = x <= 5 or y <= 5 or (x + bw) >= (w - 5) or (y + bh) >= (h - 5)
            min_dim = min(bw, bh)
            max_dim = max(bw, bh)
            is_thin_border_strip = (
                touches_near_border
                and min_dim <= 12
                and (max_dim / max(min_dim, 1)) >= 10.0
            )
            if is_thin_border_strip:
                continue

            if area < 0.01 * largest_area:
                x0_m, y1_m = tf.px_to_m(float(x), float(y))
                x1_m, y0_m = tf.px_to_m(float(x + bw), float(y + bh))
                comp_box = Polygon(
                    [
                        (min(x0_m, x1_m), min(y0_m, y1_m)),
                        (max(x0_m, x1_m), min(y0_m, y1_m)),
                        (max(x0_m, x1_m), max(y0_m, y1_m)),
                        (min(x0_m, x1_m), max(y0_m, y1_m)),
                    ]
                )
                near_unit = any(
                    float(u.geometry_m.distance(comp_box)) <= max_door_snap_dist_m
                    for u in valid_units
                )
                near_marker = any(
                    float(pt.distance(comp_box)) <= max_door_snap_dist_m for pt in marker_pts_m
                )
                if not near_unit and not near_marker:
                    continue

            keep_mask[labels_fg == label_id] = 255

        if np.any(keep_mask):
            mask = keep_mask

    # 4. Non-pinching kiosk carving: carve active kiosks (including Stage 3 added_units)
    # out of the walkable mask so skeleton routes walk around them instead of straight through.
    kiosks = sorted(
        (
            u
            for u in active_units
            if not u.ignored
            and not u.geometry_m.is_empty
            and (u.kind == "kiosk" or u.category == "kiosk")
        ),
        key=lambda u: u.area_m2,
    )
    if kiosks and np.any(mask):
        base_cc, _ = cv2.connectedComponents((mask > 0).astype(np.uint8), connectivity=8)
        for kiosk in kiosks:
            kiosk_mask = _rasterize_units_mask([kiosk], tf, h, w)
            if not np.any((kiosk_mask > 0) & (mask > 0)):
                continue

            candidate = mask.copy()
            candidate[kiosk_mask > 0] = 0
            cand_ok = False
            if np.any(candidate):
                cand_cc, _ = cv2.connectedComponents(
                    (candidate > 0).astype(np.uint8), connectivity=8
                )
                eroded = cv2.erode(candidate, k3)
                eroded_cc = (
                    cv2.connectedComponents((eroded > 0).astype(np.uint8), connectivity=8)[0]
                    if np.any(eroded)
                    else 0
                )
                if cand_cc <= base_cc and np.any(eroded) and eroded_cc <= base_cc:
                    mask = candidate
                    cand_ok = True

            if not cand_ok:
                # Fallback: try carving a slightly inset core so narrow side aisles stay open.
                kiosk_core = cv2.erode(kiosk_mask, k3)
                if np.any(kiosk_core):
                    core_candidate = mask.copy()
                    core_candidate[kiosk_core > 0] = 0
                    if np.any(core_candidate):
                        core_cc, _ = cv2.connectedComponents(
                            (core_candidate > 0).astype(np.uint8), connectivity=8
                        )
                        if core_cc <= base_cc:
                            mask = core_candidate

    return mask


def _polyline_length_m(pts_m: np.ndarray) -> float:
    if len(pts_m) < 2:
        return 0.0
    return float(np.linalg.norm(np.diff(pts_m, axis=0), axis=1).sum())


def _orient_pts_between(
    pts_m: np.ndarray,
    pos_start: tuple[float, float],
    pos_end: tuple[float, float],
) -> np.ndarray:
    """Return a copy of ``pts_m`` oriented from ``pos_start`` to ``pos_end``."""
    out = np.asarray(pts_m, dtype=np.float64).copy()
    if len(out) == 0:
        return np.asarray([pos_start, pos_end], dtype=np.float64)
    if len(out) == 1:
        return np.asarray([pos_start, pos_end], dtype=np.float64)
    d_direct = math.hypot(out[0, 0] - pos_start[0], out[0, 1] - pos_start[1]) + math.hypot(
        out[-1, 0] - pos_end[0], out[-1, 1] - pos_end[1]
    )
    d_rev = math.hypot(out[-1, 0] - pos_start[0], out[-1, 1] - pos_start[1]) + math.hypot(
        out[0, 0] - pos_end[0], out[0, 1] - pos_end[1]
    )
    if d_rev < d_direct:
        out = out[::-1].copy()
    out[0] = pos_start
    out[-1] = pos_end
    return out


def build_skeleton_graph(
    clean_mask: np.ndarray,
    tf: PixelMetricTransform,
) -> nx.MultiGraph:
    """Skeletonize ``clean_mask`` and return a metric ``nx.MultiGraph`` via ``sknw``."""
    binary = clean_mask > 0
    if not np.any(binary):
        return nx.MultiGraph()

    ske = skeletonize(binary)
    if not np.any(ske):
        return nx.MultiGraph()

    raw = sknw.build_sknw(ske, multi=True, iso=False, ring=True, full=True)
    topo = nx.MultiGraph()

    for nid, data in raw.nodes(data=True):
        row = float(data["o"][0])
        col = float(data["o"][1])
        x_m, y_m = tf.px_to_m(col, row)
        topo.add_node(int(nid), pos=(x_m, y_m))

    for u_raw, v_raw, _key, data in raw.edges(data=True, keys=True):
        u = int(u_raw)
        v = int(v_raw)
        pts_rc = np.asarray(data["pts"], dtype=np.float64)
        if pts_rc.ndim == 2 and pts_rc.shape[0] > 0:
            pts_m = np.column_stack(
                (
                    pts_rc[:, 1] * tf.meters_per_pixel,
                    (tf.image_height - pts_rc[:, 0]) * tf.meters_per_pixel,
                )
            )
        else:
            pts_m = np.asarray([topo.nodes[u]["pos"], topo.nodes[v]["pos"]], dtype=np.float64)

        pos_u = topo.nodes[u]["pos"]
        pos_v = topo.nodes[v]["pos"]
        if u != v:
            pts_m = _orient_pts_between(pts_m, pos_u, pos_v)
        else:
            pts_m = np.asarray(pts_m, dtype=np.float64).copy()
            if len(pts_m) >= 2:
                pts_m[0] = pos_u
                pts_m[-1] = pos_u

        weight_m = _polyline_length_m(pts_m)
        topo.add_edge(u, v, pts_m=pts_m, weight_m=weight_m, u_end=u, v_end=v)

    return topo


def _edge_to_geometry(data: dict[str, Any], pos_fallback: tuple[float, float]) -> BaseGeometry:
    pts_m = np.asarray(data.get("pts_m", []), dtype=np.float64)
    if (
        len(pts_m) >= 2
        and float(np.linalg.norm(pts_m - pts_m[0], axis=1).max()) > 1e-6
    ):
        return LineString(pts_m)
    return Point(pos_fallback)


def _topo_graph_geometry(topo_graph: nx.MultiGraph) -> BaseGeometry:
    """Build a unified Shapely geometry representing all skeleton edges."""
    geoms: list[BaseGeometry] = []
    for u, _v, data in topo_graph.edges(data=True):
        geoms.append(_edge_to_geometry(data, topo_graph.nodes[u]["pos"]))
    if not geoms:
        return LineString()
    return unary_union(geoms)


def _contract_degree2_node(topo_graph: nx.MultiGraph, node: int) -> bool:
    """Merge a degree-2 pass-through node between two distinct non-loop edges."""
    if not topo_graph.has_node(node) or topo_graph.degree(node) != 2:
        return False
    incident = list(topo_graph.edges(node, keys=True, data=True))
    if len(incident) != 2:
        return False

    (u1, v1, _k1, d1), (u2, v2, _k2, d2) = incident
    a = v1 if u1 == node else u1
    b = v2 if u2 == node else u2
    # Do not contract self-loops or turn a 2-node loop into a degenerate single-node edge.
    if a == node or b == node or a == b:
        return False

    pos_a = topo_graph.nodes[a]["pos"]
    pos_node = topo_graph.nodes[node]["pos"]
    pos_b = topo_graph.nodes[b]["pos"]

    pts1 = _orient_pts_between(d1["pts_m"], pos_a, pos_node)
    pts2 = _orient_pts_between(d2["pts_m"], pos_node, pos_b)
    merged_pts = np.vstack([pts1[:-1], pts2]) if len(pts1) >= 2 and len(pts2) >= 2 else np.vstack([pts1, pts2])
    merged_weight = float(d1["weight_m"]) + float(d2["weight_m"])

    topo_graph.remove_node(node)
    topo_graph.add_edge(a, b, pts_m=merged_pts, weight_m=merged_weight, u_end=a, v_end=b)
    return True


def prune_skeleton_spurs(
    topo_graph: nx.MultiGraph,
    *,
    min_spur_length_m: float,
    protected_points_m: Sequence[tuple[float, float]] = (),
    max_snap_dist_m: float = 8.0,
) -> tuple[nx.MultiGraph, int]:
    """Iteratively prune short dead-end leaf twigs while protecting real doorway/marker stubs."""
    g = topo_graph.copy()
    spurs_pruned = 0
    if min_spur_length_m <= 0.0 or g.number_of_edges() <= 1:
        return g, 0

    prot_pts = [Point(float(px), float(py)) for px, py in protected_points_m]

    while g.number_of_edges() > 1:
        # Build geometry index for current edges once per pass.
        edge_list: list[tuple[int, int, Any, float, BaseGeometry]] = [
            (u, v, k, float(d["weight_m"]), _edge_to_geometry(d, g.nodes[u]["pos"]))
            for u, v, k, d in g.edges(keys=True, data=True)
        ]

        candidates: list[tuple[float, int, int, Any]] = []
        for node in sorted(g.nodes()):
            if g.degree(node) != 1:
                continue
            incident = list(g.edges(node, keys=True, data=True))
            if len(incident) != 1:
                continue
            u, v, key, data = incident[0]
            if u == v:
                continue
            weight_m = float(data["weight_m"])
            if weight_m < min_spur_length_m:
                parent = v if u == node else u
                candidates.append((weight_m, node, parent, key))

        # Prune shortest twigs first.
        candidates.sort(key=lambda item: (item[0], item[1]))
        removed_any = False

        for _weight_m, leaf, parent, key in candidates:
            if g.number_of_edges() <= 1:
                break
            if not g.has_node(leaf) or g.degree(leaf) != 1:
                continue
            if not g.has_edge(leaf, parent, key):
                continue

            leaf_edge_id = tuple(sorted((leaf, parent))) + (key,)
            leaf_geom = None
            for eu, ev, ek, _ew, eg in edge_list:
                if tuple(sorted((eu, ev))) + (ek,) == leaf_edge_id:
                    leaf_geom = eg
                    break
            if leaf_geom is None:
                continue

            is_protected = False
            for pt in prot_pts:
                d_edge = float(pt.distance(leaf_geom))
                if d_edge > max_snap_dist_m:
                    continue
                d_other = float("inf")
                for eu, ev, ek, _ew, eg in edge_list:
                    if tuple(sorted((eu, ev))) + (ek,) == leaf_edge_id:
                        continue
                    dist = float(pt.distance(eg))
                    d_other = min(d_other, dist)
                if d_edge < d_other and (d_other > max_snap_dist_m or (d_other - d_edge) > 0.5):
                    is_protected = True
                    break

            if is_protected:
                continue

            g.remove_node(leaf)
            spurs_pruned += 1
            removed_any = True
            _contract_degree2_node(g, parent)
            break

        if not removed_any:
            break

    return g, spurs_pruned


def expand_polylines_to_segment_graph(
    topo_graph: nx.MultiGraph,
    *,
    level_id: str,
    ordinal: int,
    simplify_tol_m: float,
) -> nx.Graph:
    """Expand simplified ``sknw`` edge polylines into a simple straight-segment ``nx.Graph``."""
    seg = nx.Graph()
    node_counter = 0

    def next_node_id() -> str:
        nonlocal node_counter
        node_counter += 1
        return f"n-{node_counter:04d}"

    def add_corridor_node(nid: str, x: float, y: float) -> None:
        seg.add_node(
            nid,
            x=round(x, 3),
            y=round(y, 3),
            kind="corridor",
            level_id=level_id,
            ordinal=ordinal,
            connector_type=None,
            ref_id=None,
        )

    topo_to_seg: dict[int, str] = {}
    for tid in sorted(topo_graph.nodes()):
        x_m, y_m = topo_graph.nodes[tid]["pos"]
        sid = next_node_id()
        topo_to_seg[tid] = sid
        add_corridor_node(sid, float(x_m), float(y_m))

    def _add_segment(id_a: str, id_b: str) -> None:
        if id_a == id_b:
            return
        na = seg.nodes[id_a]
        nb = seg.nodes[id_b]
        w_m = math.hypot(float(nb["x"]) - float(na["x"]), float(nb["y"]) - float(na["y"]))
        if w_m < 1e-4:
            return
        if not seg.has_edge(id_a, id_b):
            seg.add_edge(id_a, id_b, weight_m=round(w_m, 3), kind="corridor", accessible=True)

    sorted_edges = sorted(
        topo_graph.edges(keys=True, data=True),
        key=lambda e: (min(e[0], e[1]), max(e[0], e[1]), e[2]),
    )
    for u, v, _key, data in sorted_edges:
        pos_u = topo_graph.nodes[u]["pos"]
        pos_v = topo_graph.nodes[v]["pos"]
        pts_m = np.asarray(data["pts_m"], dtype=np.float64)
        pts_m = _orient_pts_between(pts_m, pos_u, pos_v) if u != v else pts_m.copy()

        if len(pts_m) > 2:
            simplified = LineString(pts_m).simplify(simplify_tol_m, preserve_topology=False)
            coords = [(float(x), float(y)) for x, y in simplified.coords]
        else:
            coords = [(float(p[0]), float(p[1])) for p in pts_m]

        if len(coords) < 2:
            coords = [(float(pos_u[0]), float(pos_u[1])), (float(pos_v[0]), float(pos_v[1]))]
        else:
            coords[0] = (float(pos_u[0]), float(pos_u[1]))
            coords[-1] = (float(pos_v[0]), float(pos_v[1]))

        id_u = topo_to_seg[u]
        id_v = topo_to_seg[v]

        # Ensure self-loops and parallel edges around kiosks keep distinct interior vertices.
        if u == v and len(coords) < 4:
            if len(pts_m) >= 3:
                i1 = max(1, len(pts_m) // 3)
                i2 = min(len(pts_m) - 2, max(i1, (2 * len(pts_m)) // 3))
                if i1 == i2:
                    coords = [
                        (float(pos_u[0]), float(pos_u[1])),
                        (float(pts_m[i1, 0]), float(pts_m[i1, 1])),
                        (float(pos_u[0]), float(pos_u[1])),
                    ]
                else:
                    coords = [
                        (float(pos_u[0]), float(pos_u[1])),
                        (float(pts_m[i1, 0]), float(pts_m[i1, 1])),
                        (float(pts_m[i2, 0]), float(pts_m[i2, 1])),
                        (float(pos_u[0]), float(pos_u[1])),
                    ]
        elif (
            u != v
            and (topo_graph.number_of_edges(u, v) > 1 or seg.has_edge(id_u, id_v))
            and len(coords) < 3
            and len(pts_m) >= 3
        ):
            mid = pts_m[len(pts_m) // 2]
            coords = [
                (float(pos_u[0]), float(pos_u[1])),
                (float(mid[0]), float(mid[1])),
                (float(pos_v[0]), float(pos_v[1])),
            ]

        chain_ids: list[str] = [id_u]
        for x, y in coords[1:-1]:
            mid_id = next_node_id()
            add_corridor_node(mid_id, x, y)
            chain_ids.append(mid_id)
        chain_ids.append(id_v)

        for idx in range(len(chain_ids) - 1):
            _add_segment(chain_ids[idx], chain_ids[idx + 1])

    # Remove any isolated corridor nodes left behind by degenerate zero-length edges.
    isolated = [nid for nid in list(seg.nodes()) if seg.degree(nid) == 0]
    seg.remove_nodes_from(isolated)
    return seg


def _extract_linestrings(geom: BaseGeometry) -> list[LineString]:
    """Extract all non-empty ``LineString`` pieces from any Shapely geometry."""
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0 else []
    if isinstance(geom, MultiLineString):
        merged = linemerge(geom)
        if isinstance(merged, LineString):
            return [merged] if merged.length > 0 else []
        if hasattr(merged, "geoms"):
            return [g for g in merged.geoms if isinstance(g, LineString) and g.length > 0]
        return []
    lines: list[LineString] = []
    if hasattr(geom, "geoms"):
        for part in geom.geoms:
            lines.extend(_extract_linestrings(part))
    return lines


def _split_collinear_runs(line: LineString, angle_break_deg: float = 45.0) -> list[LineString]:
    """Split a polyline wherever consecutive non-tiny segments turn by ``>= angle_break_deg``."""
    coords = list(line.coords)
    if len(coords) < 3:
        return [line] if line.length > 0 else []

    runs: list[LineString] = []
    current: list[tuple[float, float]] = [(float(coords[0][0]), float(coords[0][1]))]
    prev_vec: tuple[float, float] | None = None

    for i in range(len(coords) - 1):
        p0 = (float(coords[i][0]), float(coords[i][1]))
        p1 = (float(coords[i + 1][0]), float(coords[i + 1][1]))
        vx, vy = p1[0] - p0[0], p1[1] - p0[1]
        seg_len = math.hypot(vx, vy)
        if seg_len < 1e-6:
            continue
        unit_vec = (vx / seg_len, vy / seg_len)
        if prev_vec is not None and len(current) >= 2:
            dot = max(-1.0, min(1.0, prev_vec[0] * unit_vec[0] + prev_vec[1] * unit_vec[1]))
            turn_deg = math.degrees(math.acos(dot))
            if turn_deg >= angle_break_deg:
                run_line = LineString(current)
                if run_line.length > 0:
                    runs.append(run_line)
                current = [p0]
        current.append(p1)
        prev_vec = unit_vec

    if len(current) >= 2:
        run_line = LineString(current)
        if run_line.length > 0:
            runs.append(run_line)
    return runs


def _segment_graph_geometry(seg_graph: nx.Graph) -> BaseGeometry:
    lines: list[LineString] = []
    for u, v, data in seg_graph.edges(data=True):
        if data.get("kind") != "corridor":
            continue
        nu = seg_graph.nodes[u]
        nv = seg_graph.nodes[v]
        lines.append(LineString([(nu["x"], nu["y"]), (nv["x"], nv["y"])]))
    if not lines:
        return LineString()
    return unary_union(lines)


def _crosses_other_unit(
    p: Point,
    q: Point,
    unit_id: int,
    shrunken_units: Sequence[tuple[int, BaseGeometry]],
) -> bool:
    connector = LineString([p, q])
    if connector.length <= 1.0:
        return False
    for other_id, other_geom in shrunken_units:
        if other_id == unit_id or other_geom.is_empty:
            continue
        if float(connector.intersection(other_geom).length) > 1.0:
            return True
    return False


def compute_unit_openings(
    active_units: Sequence[LabeledUnit],
    corridor_geometry_m: Polygonal,
    skeleton_geom: BaseGeometry,
    *,
    level_id: str,
    ordinal: int,
    meters_per_pixel: float,
    max_door_snap_dist_m: float,
) -> tuple[list[OpeningCandidate], list[int], list[str]]:
    """Place unit doorways according to unit kind (inline, kiosk, anchor) and flag exterior-only."""
    openings: list[OpeningCandidate] = []
    exterior_only_unit_ids: list[int] = []
    warnings: list[str] = []

    adj_tol_m = max(1.0, 4.0 * meters_per_pixel)
    buffered_corridor = (
        corridor_geometry_m.buffer(adj_tol_m) if not corridor_geometry_m.is_empty else Polygon()
    )
    shrunken_units: list[tuple[int, BaseGeometry]] = [
        (u.instance_id, u.geometry_m.buffer(-0.25))
        for u in active_units
        if (
            not u.ignored
            and not u.geometry_m.is_empty
            and u.kind != "kiosk"
            and u.category != "kiosk"
        )
    ]

    for unit in active_units:
        if unit.ignored or unit.geometry_m.is_empty:
            continue

        label = unit.name or "unnamed"
        if skeleton_geom.is_empty:
            exterior_only_unit_ids.append(unit.instance_id)
            warnings.append(
                f"Unit #{unit.instance_id} ({label}) has no corridor skeleton; "
                "flagged as exterior_only"
            )
            continue

        dist_to_skel = float(unit.geometry_m.distance(skeleton_geom))
        dist_to_corr = (
            float(unit.geometry_m.distance(corridor_geometry_m))
            if not corridor_geometry_m.is_empty
            else dist_to_skel
        )
        effective_dist = dist_to_corr if not corridor_geometry_m.is_empty else dist_to_skel

        if effective_dist > max_door_snap_dist_m:
            exterior_only_unit_ids.append(unit.instance_id)
            warnings.append(
                f"Unit #{unit.instance_id} ({label}) has no indoor corridor within "
                f"{max_door_snap_dist_m:.1f} m (dist={effective_dist:.1f} m); "
                "flagged as exterior_only"
            )
            continue

        is_kiosk = unit.kind == "kiosk" or unit.category == "kiosk"
        is_anchor = unit.kind == "anchor" or unit.category == "anchor"
        boundary = unit.geometry_m.boundary

        candidate_pts: list[Point] = []
        if is_kiosk:
            pt = nearest_points(boundary, skeleton_geom)[0]
            candidate_pts.append(pt)
        elif is_anchor:
            parts = (
                _extract_linestrings(boundary.intersection(buffered_corridor))
                if not buffered_corridor.is_empty
                else []
            )
            # Gather (length, part_idx, run_line) candidates across distinct corridor faces.
            run_candidates: list[tuple[float, int, LineString]] = []
            for part_idx, part in enumerate(parts):
                runs = _split_collinear_runs(part, angle_break_deg=45.0)
                if not runs:
                    continue
                runs_sorted = sorted(runs, key=lambda r: r.length, reverse=True)
                if runs_sorted[0].length >= 2.0:
                    run_candidates.append((float(runs_sorted[0].length), part_idx, runs_sorted[0]))
                for extra_run in runs_sorted[1:]:
                    if extra_run.length >= 12.0:
                        run_candidates.append((float(extra_run.length), part_idx, extra_run))

            run_candidates.sort(key=lambda item: item[0], reverse=True)
            accepted: list[tuple[int, Point]] = []
            for _length, part_idx, run_line in run_candidates:
                if len(accepted) >= 4:
                    break
                mid = run_line.interpolate(0.5, normalized=True)
                too_close = False
                for acc_part_idx, acc_pt in accepted:
                    min_spacing = 15.0 if acc_part_idx == part_idx else 8.0
                    if float(mid.distance(acc_pt)) < min_spacing:
                        too_close = True
                        break
                if not too_close:
                    accepted.append((part_idx, mid))

            if accepted:
                candidate_pts = [pt for _pidx, pt in accepted]
            elif parts:
                longest_part = max(parts, key=lambda line: line.length)
                candidate_pts = [longest_part.interpolate(0.5, normalized=True)]
            else:
                candidate_pts = [nearest_points(boundary, skeleton_geom)[0]]
        else:
            # Inline or room unit: midpoint of the longest corridor-facing wall.
            parts = (
                _extract_linestrings(boundary.intersection(buffered_corridor))
                if not buffered_corridor.is_empty
                else []
            )
            all_runs: list[LineString] = []
            for part in parts:
                all_runs.extend(_split_collinear_runs(part, angle_break_deg=45.0))
            if all_runs:
                longest = max(all_runs, key=lambda r: r.length)
                candidate_pts = [longest.interpolate(0.5, normalized=True)]
            else:
                candidate_pts = [nearest_points(boundary, skeleton_geom)[0]]

        snap_limit = (
            max(max_door_snap_dist_m, 20.0)
            if (not corridor_geometry_m.is_empty and dist_to_corr <= adj_tol_m)
            else max_door_snap_dist_m
        )
        valid_pts: list[Point] = []
        for cand_pt in candidate_pts:
            skel_pt = nearest_points(cand_pt, skeleton_geom)[1]
            dist = float(cand_pt.distance(skel_pt))
            if dist > snap_limit:
                continue
            if _crosses_other_unit(cand_pt, skel_pt, unit.instance_id, shrunken_units):
                continue
            valid_pts.append(cand_pt)

        # If a wall midpoint was blocked by a corner or neighbor, try nearest unobstructed point.
        if not valid_pts and not is_kiosk:
            fallback_pt = nearest_points(boundary, skeleton_geom)[0]
            fallback_skel = nearest_points(fallback_pt, skeleton_geom)[1]
            fallback_dist = float(fallback_pt.distance(fallback_skel))
            if fallback_dist <= snap_limit and not _crosses_other_unit(
                fallback_pt, fallback_skel, unit.instance_id, shrunken_units
            ):
                valid_pts.append(fallback_pt)

        if not valid_pts:
            exterior_only_unit_ids.append(unit.instance_id)
            warnings.append(
                f"Unit #{unit.instance_id} ({label}) could not connect to a corridor skeleton "
                "without exceeding snap limit or crossing another unit; flagged as exterior_only"
            )
            continue

        for idx, pt in enumerate(valid_pts, start=1):
            openings.append(
                OpeningCandidate(
                    opening_id=f"open-u{unit.instance_id}-{idx}",
                    level_id=level_id,
                    ordinal=ordinal,
                    category="door",
                    name=None,
                    aliases=[],
                    unit_instance_id=unit.instance_id,
                    x_m=round(float(pt.x), 3),
                    y_m=round(float(pt.y), 3),
                )
            )

    return openings, exterior_only_unit_ids, warnings


def _project_point_onto_segment(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> tuple[float, float, float]:
    """Return ``(qx, qy, dist)`` for perpendicular projection of ``(px, py)`` onto AB."""
    dx = bx - ax
    dy = by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return ax, ay, math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    qx = ax + t * dx
    qy = ay + t * dy
    return qx, qy, math.hypot(px - qx, py - qy)


def _next_unique_node_id(seg_graph: nx.Graph, state: dict[str, int]) -> str:
    while True:
        state["counter"] += 1
        candidate = f"n-{state['counter']:04d}"
        if not seg_graph.has_node(candidate):
            return candidate


def _snap_point_to_corridor_graph(
    seg_graph: nx.Graph,
    px: float,
    py: float,
    *,
    feature_node_kind: Literal["opening", "entrance", "amenity"],
    ref_id: str,
    level_id: str,
    ordinal: int,
    max_dist_m: float | None,
    id_state: dict[str, int],
    endpoint_snap_tol_m: float = 0.15,
) -> tuple[str | None, float | None]:
    """Project ``(px, py)`` onto nearest corridor edge, split edge if needed, and attach node."""
    best_dist = float("inf")
    best_edge: tuple[str, str] | None = None
    best_proj: tuple[float, float] = (0.0, 0.0)

    for u, v, data in seg_graph.edges(data=True):
        if data.get("kind") != "corridor":
            continue
        nu = seg_graph.nodes[u]
        nv = seg_graph.nodes[v]
        qx, qy, dist = _project_point_onto_segment(
            px,
            py,
            float(nu["x"]),
            float(nu["y"]),
            float(nv["x"]),
            float(nv["y"]),
        )
        if dist < best_dist:
            best_dist = dist
            best_edge = (u, v)
            best_proj = (qx, qy)

    if best_edge is None:
        return None, None
    if max_dist_m is not None and best_dist > max_dist_m:
        return None, round(best_dist, 3)

    u, v = best_edge
    qx, qy = best_proj
    nu = seg_graph.nodes[u]
    nv = seg_graph.nodes[v]

    if math.hypot(qx - float(nu["x"]), qy - float(nu["y"])) <= endpoint_snap_tol_m:
        attach_id = u
    elif math.hypot(qx - float(nv["x"]), qy - float(nv["y"])) <= endpoint_snap_tol_m:
        attach_id = v
    else:
        attach_id = _next_unique_node_id(seg_graph, id_state)
        seg_graph.add_node(
            attach_id,
            x=round(qx, 3),
            y=round(qy, 3),
            kind="corridor",
            level_id=level_id,
            ordinal=ordinal,
            connector_type=None,
            ref_id=None,
        )
        w_u = math.hypot(qx - float(nu["x"]), qy - float(nu["y"]))
        w_v = math.hypot(float(nv["x"]) - qx, float(nv["y"]) - qy)
        seg_graph.remove_edge(u, v)
        seg_graph.add_edge(u, attach_id, weight_m=round(w_u, 3), kind="corridor", accessible=True)
        seg_graph.add_edge(attach_id, v, weight_m=round(w_v, 3), kind="corridor", accessible=True)

    feature_node_id = _next_unique_node_id(seg_graph, id_state)
    seg_graph.add_node(
        feature_node_id,
        x=round(px, 3),
        y=round(py, 3),
        kind=feature_node_kind,
        level_id=level_id,
        ordinal=ordinal,
        connector_type=None,
        ref_id=ref_id,
    )
    seg_graph.add_edge(
        feature_node_id,
        attach_id,
        weight_m=round(best_dist, 3),
        kind="door_connector",
        accessible=True,
    )
    return feature_node_id, round(best_dist, 3)


def _compute_protected_points_m(
    active_units: Sequence[LabeledUnit],
    entrances: Sequence[tuple[float, float]],
    pois: Sequence[tuple[float, float]],
    topo_geom: BaseGeometry,
    *,
    max_door_snap_dist_m: float,
) -> list[tuple[float, float]]:
    """Collect candidate feature anchor points used to protect short leaf skeleton stubs."""
    protected: list[tuple[float, float]] = []
    if topo_geom.is_empty:
        return protected

    for px, py in entrances:
        if float(Point(px, py).distance(topo_geom)) <= max_door_snap_dist_m:
            protected.append((px, py))
    for px, py in pois:
        if float(Point(px, py).distance(topo_geom)) <= max_door_snap_dist_m:
            protected.append((px, py))
    for unit in active_units:
        if unit.ignored or unit.geometry_m.is_empty:
            continue
        if float(unit.geometry_m.distance(topo_geom)) <= max_door_snap_dist_m:
            pt = nearest_points(unit.geometry_m.boundary, topo_geom)[0]
            protected.append((float(pt.x), float(pt.y)))
    return protected


def compute_stage4_metrics(output: Stage4Output) -> dict[str, int | float]:
    """Compute Stage 4 metrics matching docs/schema.md §3.4."""
    return {
        "skeleton_nodes": output.skeleton_nodes,
        "skeleton_edges": output.skeleton_edges,
        "spurs_pruned": output.spurs_pruned,
        "connected_unit_coverage_pct": output.connected_unit_coverage_pct,
    }


def build_stage4_graph(
    corridor_mask: np.ndarray,
    stage3_output: Stage3Output,
    config: VenueConfig,
    *,
    ordinal: int = 0,
) -> Stage4Output:
    """Run the full Stage 4 routing graph compiler for a single floor level."""
    height, width = stage3_output.source_image_shape
    mpp = stage3_output.meters_per_pixel
    tf = PixelMetricTransform(image_height=height, image_width=width, meters_per_pixel=mpp)
    s4_cfg = config.stage4

    active_units = [u for u in stage3_output.units if not u.ignored and not u.geometry_m.is_empty]
    marker_px = [(m.x_px, m.y_px) for m in stage3_output.entrances] + [
        (m.x_px, m.y_px) for m in stage3_output.pois
    ]

    # 1. Clean corridor mask without pinching narrow hallways.
    clean_mask = clean_corridor_mask(
        corridor_mask,
        active_units,
        tf,
        max_door_snap_dist_m=s4_cfg.max_door_snap_dist_m,
        markers_px=marker_px,
    )

    # 2. Skeletonize and build metric topological MultiGraph.
    topo_raw = build_skeleton_graph(clean_mask, tf)

    # 3. Collect protected feature points and prune short corner twigs.
    ent_pts_m = [tf.px_to_m(m.x_px, m.y_px) for m in stage3_output.entrances]
    poi_pts_m = [tf.px_to_m(m.x_px, m.y_px) for m in stage3_output.pois]
    raw_skel_geom = _topo_graph_geometry(topo_raw)
    protected_pts = _compute_protected_points_m(
        active_units,
        ent_pts_m,
        poi_pts_m,
        raw_skel_geom,
        max_door_snap_dist_m=s4_cfg.max_door_snap_dist_m,
    )
    topo_pruned, spurs_pruned = prune_skeleton_spurs(
        topo_raw,
        min_spur_length_m=s4_cfg.min_spur_length_m,
        protected_points_m=protected_pts,
        max_snap_dist_m=s4_cfg.max_door_snap_dist_m,
    )

    # 4. Simplify surviving polylines into a straight-segment simple nx.Graph.
    simplify_tol_m = max(0.4, 1.5 * mpp)
    seg_graph = expand_polylines_to_segment_graph(
        topo_pruned,
        level_id=stage3_output.level_id,
        ordinal=ordinal,
        simplify_tol_m=simplify_tol_m,
    )
    skeleton_nodes = seg_graph.number_of_nodes()
    skeleton_edges = seg_graph.number_of_edges()

    # 5. Compute unit doorway candidates & flag exterior-only units.
    skeleton_geom = _segment_graph_geometry(seg_graph)
    unit_openings, exterior_only_ids, warnings = compute_unit_openings(
        active_units,
        stage3_output.corridor_geometry_m,
        skeleton_geom,
        level_id=stage3_output.level_id,
        ordinal=ordinal,
        meters_per_pixel=mpp,
        max_door_snap_dist_m=s4_cfg.max_door_snap_dist_m,
    )

    # 6. Snap unit doorways, entrances, and amenities perpendicularly onto corridor edges.
    id_state = {"counter": skeleton_nodes}
    all_openings: list[OpeningCandidate] = []
    snapped_amenities: list[SnappedAmenity] = []

    for opening in unit_openings:
        nid, dist = _snap_point_to_corridor_graph(
            seg_graph,
            opening.x_m,
            opening.y_m,
            feature_node_kind="opening",
            ref_id=opening.opening_id,
            level_id=stage3_output.level_id,
            ordinal=ordinal,
            max_dist_m=None,
            id_state=id_state,
        )
        opening.graph_node_id = nid
        opening.snap_dist_m = dist
        all_openings.append(opening)

    corr_geom = stage3_output.corridor_geometry_m
    non_kiosk_shrunken: list[tuple[int, BaseGeometry]] = [
        (u.instance_id, u.geometry_m.buffer(-0.25))
        for u in active_units
        if u.kind != "kiosk" and u.category != "kiosk"
    ]
    for idx, marker in enumerate(stage3_output.entrances, start=1):
        xm, ym = tf.px_to_m(marker.x_px, marker.y_px)
        opening = OpeningCandidate(
            opening_id=f"open-ent-{idx}",
            level_id=stage3_output.level_id,
            ordinal=ordinal,
            category="entrance",
            name=marker.label_hint,
            aliases=[],
            unit_instance_id=None,
            x_m=round(xm, 3),
            y_m=round(ym, 3),
        )
        ent_pt = Point(xm, ym)
        dist_to_corr = float(ent_pt.distance(corr_geom)) if not corr_geom.is_empty else float("inf")
        ent_snap_limit = s4_cfg.max_door_snap_dist_m
        if not corr_geom.is_empty and dist_to_corr <= s4_cfg.max_door_snap_dist_m:
            # Allow reaching the hallway centerline from a perimeter entrance triangle
            # just outside a wide vestibule opening, provided no unit blocks the path.
            ent_snap_limit = max(s4_cfg.max_door_snap_dist_m, s4_cfg.max_door_snap_dist_m + 6.0)
        if not skeleton_geom.is_empty and not corr_geom.is_empty:
            skel_pt = nearest_points(ent_pt, skeleton_geom)[1]
            if _crosses_other_unit(ent_pt, skel_pt, -1, non_kiosk_shrunken):
                ent_snap_limit = -1.0
        nid, dist = _snap_point_to_corridor_graph(
            seg_graph,
            xm,
            ym,
            feature_node_kind="entrance",
            ref_id=opening.opening_id,
            level_id=stage3_output.level_id,
            ordinal=ordinal,
            max_dist_m=ent_snap_limit,
            id_state=id_state,
        )
        if nid is None:
            warnings.append(
                f"Entrance #{idx} ({marker.label_hint or 'unnamed'}) at "
                f"({marker.x_px:.1f}, {marker.y_px:.1f}) px is farther than "
                f"{s4_cfg.max_door_snap_dist_m:.1f} m from corridor skeleton "
                f"(dist={dist} m); left unsnapped"
            )
        opening.graph_node_id = nid
        opening.snap_dist_m = dist
        all_openings.append(opening)

    for idx, marker in enumerate(stage3_output.pois, start=1):
        xm, ym = tf.px_to_m(marker.x_px, marker.y_px)
        amenity = SnappedAmenity(
            amenity_id=f"amen-{idx}",
            level_id=stage3_output.level_id,
            ordinal=ordinal,
            kind=marker.kind,
            name=marker.label_hint,
            x_m=round(xm, 3),
            y_m=round(ym, 3),
        )
        nid, dist = _snap_point_to_corridor_graph(
            seg_graph,
            xm,
            ym,
            feature_node_kind="amenity",
            ref_id=amenity.amenity_id,
            level_id=stage3_output.level_id,
            ordinal=ordinal,
            max_dist_m=s4_cfg.max_door_snap_dist_m,
            id_state=id_state,
        )
        if nid is None:
            warnings.append(
                f"Amenity #{idx} ({marker.kind}) at ({marker.x_px:.1f}, {marker.y_px:.1f}) px "
                f"is farther than {s4_cfg.max_door_snap_dist_m:.1f} m from corridor skeleton "
                f"(dist={dist} m); left unsnapped"
            )
        amenity.graph_node_id = nid
        amenity.snap_dist_m = dist
        snapped_amenities.append(amenity)

    # 7. Validate connectivity against the primary connected component.
    disconnected_node_ids: list[str] = []
    primary_nodes: set[str] = set()
    if seg_graph.number_of_nodes() > 0:
        components = list(nx.connected_components(seg_graph))
        primary_nodes = max(components, key=len)
        for nid in sorted(seg_graph.nodes()):
            kind = seg_graph.nodes[nid].get("kind")
            if kind in ("opening", "entrance", "amenity") and nid not in primary_nodes:
                disconnected_node_ids.append(nid)
                ref = seg_graph.nodes[nid].get("ref_id")
                warnings.append(
                    f"Disconnected {kind} node '{nid}' (ref={ref}) is outside the primary "
                    "connected corridor component"
                )

    connected_unit_ids: set[int] = set()
    for op in all_openings:
        if (
            op.category == "door"
            and op.unit_instance_id is not None
            and op.graph_node_id is not None
            and op.graph_node_id in primary_nodes
        ):
            connected_unit_ids.add(op.unit_instance_id)

    total_active = len(active_units)
    coverage_pct = round(100.0 * len(connected_unit_ids) / total_active, 1) if total_active else 0.0

    # Convert NetworkX graph into schema-compliant Pydantic RoutingGraph.
    nodes = [
        GraphNode(
            id=nid,
            level_id=str(data["level_id"]),
            ordinal=int(data["ordinal"]),
            x=float(data["x"]),
            y=float(data["y"]),
            kind=data["kind"],
            connector_type=data.get("connector_type"),
            ref_id=data.get("ref_id"),
        )
        for nid, data in sorted(seg_graph.nodes(data=True))
    ]
    edges = [
        GraphEdge(
            source=min(u, v),
            target=max(u, v),
            weight_m=float(data["weight_m"]),
            kind=data["kind"],
            accessible=bool(data.get("accessible", True)),
        )
        for u, v, data in sorted(seg_graph.edges(data=True), key=lambda e: (min(e[0], e[1]), max(e[0], e[1])))
    ]
    routing_graph = RoutingGraph(
        venue_id=stage3_output.venue_id,
        nodes=nodes,
        edges=edges,
    )

    for w_msg in warnings:
        logger.warning(w_msg)

    return Stage4Output(
        venue_id=stage3_output.venue_id,
        level_id=stage3_output.level_id,
        ordinal=ordinal,
        source_image_shape=stage3_output.source_image_shape,
        meters_per_pixel=mpp,
        bounds_m=stage3_output.bounds_m,
        routing_graph=routing_graph,
        openings=all_openings,
        amenities=snapped_amenities,
        exterior_only_unit_ids=exterior_only_ids,
        disconnected_node_ids=disconnected_node_ids,
        warnings=warnings,
        skeleton_nodes=skeleton_nodes,
        skeleton_edges=skeleton_edges,
        spurs_pruned=spurs_pruned,
        connected_unit_coverage_pct=coverage_pct,
    )


def save_stage4_interim(
    output: Stage4Output,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """Persist Stage 4 routing graph, openings, amenities, and metrics to ``data/interim/``."""
    out_dir = data_dir / "interim" / output.venue_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{output.level_id}_stage4.json"

    payload = {
        "venue_id": output.venue_id,
        "level_id": output.level_id,
        "ordinal": output.ordinal,
        "source_image_shape": list(output.source_image_shape),
        "meters_per_pixel": output.meters_per_pixel,
        "bounds_m": list(output.bounds_m),
        "routing_graph": output.routing_graph.model_dump(mode="json"),
        "openings": [asdict(op) for op in output.openings],
        "amenities": [asdict(am) for am in output.amenities],
        "exterior_only_unit_ids": output.exterior_only_unit_ids,
        "disconnected_node_ids": output.disconnected_node_ids,
        "warnings": output.warnings,
        "skeleton_nodes": output.skeleton_nodes,
        "skeleton_edges": output.skeleton_edges,
        "spurs_pruned": output.spurs_pruned,
        "connected_unit_coverage_pct": output.connected_unit_coverage_pct,
        "metrics": compute_stage4_metrics(output),
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def load_stage4_interim(
    venue_id: str,
    level_id: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Stage4Output:
    """Load persisted Stage 4 output from ``data/interim/<venue>/``."""
    in_path = data_dir / "interim" / venue_id / f"{level_id}_stage4.json"
    if not in_path.is_file():
        raise FileNotFoundError(
            f"Stage 4 interim output not found for '{venue_id}/{level_id}' at {in_path}. "
            f"Run 'uv run maplift stage4 {venue_id}' first."
        )

    payload = json.loads(in_path.read_text(encoding="utf-8"))
    return Stage4Output(
        venue_id=payload["venue_id"],
        level_id=payload["level_id"],
        ordinal=int(payload.get("ordinal", 0)),
        source_image_shape=(
            int(payload["source_image_shape"][0]),
            int(payload["source_image_shape"][1]),
        ),
        meters_per_pixel=float(payload["meters_per_pixel"]),
        bounds_m=tuple(float(v) for v in payload["bounds_m"]),  # type: ignore[assignment]
        routing_graph=RoutingGraph.model_validate(payload["routing_graph"]),
        openings=[OpeningCandidate(**item) for item in payload.get("openings", [])],
        amenities=[SnappedAmenity(**item) for item in payload.get("amenities", [])],
        exterior_only_unit_ids=[int(v) for v in payload.get("exterior_only_unit_ids", [])],
        disconnected_node_ids=list(payload.get("disconnected_node_ids", [])),
        warnings=list(payload.get("warnings", [])),
        skeleton_nodes=int(payload.get("skeleton_nodes", 0)),
        skeleton_edges=int(payload.get("skeleton_edges", 0)),
        spurs_pruned=int(payload.get("spurs_pruned", 0)),
        connected_unit_coverage_pct=float(payload.get("connected_unit_coverage_pct", 0.0)),
    )


def run_stage4(
    venue: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
    render_debug: bool = True,
) -> dict[str, tuple[Stage4Output, Path]]:
    """Run Stage 4 routing graph compilation for all configured levels of ``venue``."""
    from maplift.adapters import load_image_bgr
    from maplift.debug import render_stage4_debug

    config = load_venue_config(venue, data_dir=data_dir)
    multi_level = len(config.levels) > 1
    results: dict[str, tuple[Stage4Output, Path]] = {}

    for level in config.levels:
        stage1_out = load_stage1_interim(config.venue_id, level.level_id, data_dir=data_dir)
        stage3_out = load_stage3_interim(config.venue_id, level.level_id, data_dir=data_dir)
        stage4_out = build_stage4_graph(
            stage1_out.corridor_mask,
            stage3_out,
            config,
            ordinal=level.ordinal,
        )
        out_path = save_stage4_interim(stage4_out, data_dir=data_dir)
        if render_debug:
            image_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
            render_stage4_debug(
                stage4_out,
                stage3_out,
                image_bgr,
                data_dir=data_dir,
                multi_level=multi_level,
            )
        results[level.level_id] = (stage4_out, out_path)

    return results
