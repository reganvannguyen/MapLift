"""Unit tests for Stage 4 corridor skeletonization, spur pruning, doorway snapping, and graph."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import networkx as nx
import numpy as np
from shapely.geometry import Polygon

from maplift.config import LevelConfig, Stage4Config, VenueConfig
from maplift.debug import HEADER_HEIGHT, render_stage4_debug
from maplift.models import MarkerCandidate
from maplift.stages.stage2_vectorize import PixelMetricTransform
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output
from maplift.stages.stage4_graph import (
    build_skeleton_graph,
    build_stage4_graph,
    clean_corridor_mask,
    compute_stage4_metrics,
    expand_polylines_to_segment_graph,
    load_stage4_interim,
    prune_skeleton_spurs,
    save_stage4_interim,
)


def _make_config(
    *,
    meters_per_pixel: float = 0.5,
    min_spur_length_m: float = 5.0,
    max_door_snap_dist_m: float = 8.0,
) -> VenueConfig:
    return VenueConfig(
        venue_id="test-venue",
        name="Test Mall",
        adapter="colored_directory",
        meters_per_pixel=meters_per_pixel,
        levels=[
            LevelConfig(
                level_id="test-l1",
                name="Level 1",
                short_name="L1",
                ordinal=0,
                elevation_m=0.0,
                ceiling_height_m=4.5,
                image="data/raw/dummy.png",
            )
        ],
        stage4=Stage4Config(
            min_spur_length_m=min_spur_length_m,
            max_door_snap_dist_m=max_door_snap_dist_m,
        ),
    )


def _unit_from_px_box(
    instance_id: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    tf: PixelMetricTransform,
    *,
    kind: str = "inline",
    name: str | None = None,
) -> LabeledUnit:
    # Convert pixel rectangle (y down) into metric polygon (y up).
    p_bl = tf.px_to_m(x0, y1)
    p_tr = tf.px_to_m(x1, y0)
    poly = Polygon(
        [
            (p_bl[0], p_bl[1]),
            (p_tr[0], p_bl[1]),
            (p_tr[0], p_tr[1]),
            (p_bl[0], p_tr[1]),
        ]
    )
    rep = poly.representative_point()
    lx_px, ly_px = tf.m_to_px(float(rep.x), float(rep.y))
    return LabeledUnit(
        instance_id=instance_id,
        kind=kind,  # type: ignore[arg-type]
        category=kind,
        parent_instance_id=None,
        area_m2=round(float(poly.area), 2),
        geometry_m=poly,
        label_point_m=(float(rep.x), float(rep.y)),
        label_point_px=(lx_px, ly_px),
        name=name or f"Unit {instance_id}",
        confidence=0.95,
        source="ocr",
        review_status="confident",
    )


def _mask_to_corridor_poly(mask: np.ndarray, tf: PixelMetricTransform) -> Polygon:
    _ys, xs = np.nonzero(mask > 0)
    if len(xs) == 0:
        return Polygon()
    contours, hierarchy = cv2.findContours(
        (mask > 0).astype(np.uint8),
        cv2.RETR_CCOMP,
        cv2.CHAIN_APPROX_SIMPLE,
    )
    if hierarchy is None:
        return Polygon()
    polys = []
    for idx, cnt in enumerate(contours):
        if hierarchy[0][idx][3] != -1 or len(cnt) < 3:
            continue
        ext = [tf.px_to_m(float(p[0][0]), float(p[0][1])) for p in cnt]
        holes = []
        child = hierarchy[0][idx][2]
        while child != -1:
            if len(contours[child]) >= 3:
                holes.append([tf.px_to_m(float(p[0][0]), float(p[0][1])) for p in contours[child]])
            child = hierarchy[0][child][0]
        p = Polygon(ext, holes).buffer(0)
        if not p.is_empty and p.area > 0:
            polys.append(p)
    from shapely.ops import unary_union

    return unary_union(polys)  # type: ignore[return-value]


def _to_nx_graph(output) -> nx.Graph:
    g = nx.Graph()
    for n in output.routing_graph.nodes:
        g.add_node(n.id, x=n.x, y=n.y, kind=n.kind, ref_id=n.ref_id)
    for e in output.routing_graph.edges:
        g.add_edge(e.source, e.target, weight_m=e.weight_m, kind=e.kind, accessible=e.accessible)
    return g


def test_clean_corridor_mask_fills_pinhole_without_pinching_narrow_hallway() -> None:
    h, w = 80, 120
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)
    mask = np.zeros((h, w), dtype=np.uint8)

    # Wide corridor on left & right joined by a narrow 4px bridge.
    mask[20:60, 10:50] = 255
    mask[38:42, 50:70] = 255  # 4px tall narrow hallway
    mask[20:60, 70:110] = 255

    # Small interior pinhole (not overlapping any unit) -> should be filled.
    mask[30:36, 20:26] = 0

    # Real kiosk cutout overlapping an active unit -> should stay open.
    mask[32:48, 84:96] = 0
    kiosk = _unit_from_px_box(1, 84, 32, 96, 48, tf, kind="kiosk", name="Kiosk")

    cleaned = clean_corridor_mask(mask, [kiosk], tf, max_hole_area_px=100)

    # Pinhole filled.
    assert np.all(cleaned[30:36, 20:26] == 255)
    # Kiosk island preserved.
    assert np.any(cleaned[32:48, 84:96] == 0)
    # Narrow 4px hallway did not pinch shut.
    num_cc, _ = cv2.connectedComponents((cleaned > 0).astype(np.uint8), connectivity=8)
    assert num_cc == 2  # background + 1 connected corridor


def test_skeletonize_and_spur_pruning_preserves_door_and_entrance_branches() -> None:
    h, w = 120, 180
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)

    # Build a synthetic topological graph directly to test exact spur lengths and protection.
    topo = nx.MultiGraph()
    topo.add_node(0, pos=(10.0, 30.0))
    topo.add_node(1, pos=(40.0, 30.0))
    topo.add_node(2, pos=(70.0, 30.0))
    # Short unprotected corner twig (3.0 m < min_spur_length_m=5.0 m).
    topo.add_node(3, pos=(40.0, 33.0))
    # Short protected stub (3.0 m < min_spur_length_m=5.0 m) leading to an entrance.
    topo.add_node(4, pos=(70.0, 33.0))

    def _add(u: int, v: int) -> None:
        pu, pv = topo.nodes[u]["pos"], topo.nodes[v]["pos"]
        pts = np.asarray([pu, pv], dtype=np.float64)
        topo.add_edge(u, v, pts_m=pts, weight_m=math.hypot(pv[0] - pu[0], pv[1] - pu[1]))

    _add(0, 1)
    _add(1, 2)
    _add(1, 3)  # Unprotected corner twig -> must be pruned.
    _add(2, 4)  # Protected by entrance at (70.0, 34.5) -> must survive.

    pruned, spurs_pruned = prune_skeleton_spurs(
        topo,
        min_spur_length_m=5.0,
        protected_points_m=[(70.0, 34.5)],
        max_snap_dist_m=8.0,
    )
    assert spurs_pruned == 1
    assert not pruned.has_node(3)
    assert pruned.has_node(4)

    # Also verify skeletonization preserves +X right / +Y up orientation from pixel mask.
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[50:66, 20:160] = 255  # Horizontal hallway at y_px ~ 58 -> y_m ~ (120-58)*0.5 = 31m
    sk = build_skeleton_graph(mask, tf)
    assert sk.number_of_edges() >= 1
    ys = [d["pos"][1] for _, d in sk.nodes(data=True)]
    assert all(25.0 <= y <= 37.0 for y in ys)
    total_len_m = sum(float(d["weight_m"]) for _, _, d in sk.edges(data=True))
    assert 55.0 <= total_len_m <= 80.0


def test_doorway_placement_inline_kiosk_anchor_and_exterior_only() -> None:
    h, w = 220, 260
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)
    cfg = _make_config(meters_per_pixel=mpp, min_spur_length_m=4.0, max_door_snap_dist_m=8.0)

    # Two parallel horizontal corridors joined on the right by a vertical corridor (U-shaped).
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[40:64, 30:220] = 255  # Top corridor
    mask[150:174, 30:220] = 255  # Bottom corridor
    mask[40:174, 196:220] = 255  # Right vertical corridor connecting them

    # 1. Large anchor filling the inside of the U -> borders top, right, and bottom corridors.
    anchor = _unit_from_px_box(1, 70, 65, 195, 149, tf, kind="anchor", name="Big Anchor")
    # 2. Inline shop along the north wall of the top corridor.
    inline = _unit_from_px_box(2, 90, 14, 140, 39, tf, kind="inline", name="Inline Shop")
    # 3. Kiosk sitting inside the bottom corridor (no mask hole).
    kiosk = _unit_from_px_box(3, 80, 158, 96, 168, tf, kind="kiosk", name="Center Kiosk")
    # 4. Exterior-only unit well behind the inline shop (> 8 m from corridor).
    exterior = _unit_from_px_box(4, 90, 0, 140, 12, tf, kind="inline", name="Exterior Clinic")

    stage3 = Stage3Output(
        venue_id="test-venue",
        level_id="test-l1",
        source_image_shape=(h, w),
        meters_per_pixel=mpp,
        bounds_m=(0.0, 0.0, w * mpp, h * mpp),
        units=[anchor, inline, kiosk, exterior],
        corridor_geometry_m=_mask_to_corridor_poly(mask, tf),
        entrances=[MarkerCandidate(x_px=30.0, y_px=52.0, kind="entrance", confidence=1.0, label_hint="West")],
        pois=[MarkerCandidate(x_px=208.0, y_px=108.0, kind="restroom", confidence=0.95, label_hint="WC")],
    )

    out = build_stage4_graph(mask, stage3, cfg, ordinal=0)

    # Exterior-only unit must be flagged and have no openings.
    assert out.exterior_only_unit_ids == [4]
    assert all(op.unit_instance_id != 4 for op in out.openings)
    assert any("Exterior Clinic" in msg for msg in out.warnings)

    # Large anchor touching multiple corridors must get >= 2 openings.
    anchor_ops = [op for op in out.openings if op.unit_instance_id == 1]
    assert len(anchor_ops) >= 2

    # Inline shop doorway lands near midpoint of its corridor-facing wall (x_px=115, y_px=39).
    inline_ops = [op for op in out.openings if op.unit_instance_id == 2]
    assert len(inline_ops) == 1
    expected_inline_m = tf.px_to_m(115.0, 39.0)
    assert abs(inline_ops[0].x_m - expected_inline_m[0]) <= 1.5
    assert abs(inline_ops[0].y_m - expected_inline_m[1]) <= 1.0

    # Kiosk gets 1 snapped doorway on its perimeter.
    kiosk_ops = [op for op in out.openings if op.unit_instance_id == 3]
    assert len(kiosk_ops) == 1
    assert kiosk_ops[0].graph_node_id is not None

    # All indoor features belong to the single primary connected component.
    g = _to_nx_graph(out)
    assert out.disconnected_node_ids == []
    assert out.connected_unit_coverage_pct == 75.0  # 3 of 4 active units (1 exterior-only)
    feature_nodes = [n.id for n in out.routing_graph.nodes if n.kind != "corridor"]
    for i in range(1, len(feature_nodes)):
        assert nx.has_path(g, feature_nodes[0], feature_nodes[i])


def test_edge_projection_splitting_and_metric_weights() -> None:
    h, w = 100, 200
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)
    cfg = _make_config(meters_per_pixel=mpp, min_spur_length_m=1.0, max_door_snap_dist_m=10.0)

    # Straight horizontal hallway centered at y_px = 50 -> y_m = 25.0 m.
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[42:58, 20:180] = 255

    # One inline shop at the center of the hallway's north edge (x_px=90..110 -> x_m=45..55).
    shop = _unit_from_px_box(1, 90, 24, 110, 41, tf, kind="inline", name="Mid Shop")
    stage3 = Stage3Output(
        venue_id="test-venue",
        level_id="test-l1",
        source_image_shape=(h, w),
        meters_per_pixel=mpp,
        bounds_m=(0.0, 0.0, w * mpp, h * mpp),
        units=[shop],
        corridor_geometry_m=_mask_to_corridor_poly(mask, tf),
        entrances=[],
        pois=[],
    )

    out = build_stage4_graph(mask, stage3, cfg)
    g = _to_nx_graph(out)
    door_op = out.openings[0]
    assert door_op.graph_node_id is not None

    # Find the corridor node attached to the door.
    neighbors = list(g.neighbors(door_op.graph_node_id))
    assert len(neighbors) == 1
    attach = neighbors[0]
    assert g.nodes[attach]["kind"] == "corridor"

    # Door connector weight equals exact Euclidean distance between door and split node.
    dx = g.nodes[door_op.graph_node_id]["x"] - g.nodes[attach]["x"]
    dy = g.nodes[door_op.graph_node_id]["y"] - g.nodes[attach]["y"]
    assert abs(g[door_op.graph_node_id][attach]["weight_m"] - math.hypot(dx, dy)) <= 0.05

    # Corridor edge was split cleanly so sum of weights equals total straight length.
    corridor_nodes_on_attach = [n for n in g.neighbors(attach) if g.nodes[n]["kind"] == "corridor"]
    assert len(corridor_nodes_on_attach) == 2
    n_left, n_right = corridor_nodes_on_attach
    direct_len = math.hypot(
        g.nodes[n_right]["x"] - g.nodes[n_left]["x"],
        g.nodes[n_right]["y"] - g.nodes[n_left]["y"],
    )
    split_sum = g[n_left][attach]["weight_m"] + g[attach][n_right]["weight_m"]
    assert abs(split_sum - direct_len) <= 0.05


def test_connectivity_and_disconnected_island_warning() -> None:
    h, w = 160, 220
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)
    cfg = _make_config(meters_per_pixel=mpp, min_spur_length_m=1.0, max_door_snap_dist_m=8.0)

    mask = np.zeros((h, w), dtype=np.uint8)
    # Main corridor.
    mask[20:44, 20:180] = 255
    # Isolated disconnected corridor pocket with its own store.
    mask[100:124, 20:100] = 255

    unit_main = _unit_from_px_box(1, 50, 45, 90, 68, tf, kind="inline", name="Main Store")
    unit_iso = _unit_from_px_box(2, 40, 125, 80, 148, tf, kind="inline", name="Island Store")

    stage3 = Stage3Output(
        venue_id="test-venue",
        level_id="test-l1",
        source_image_shape=(h, w),
        meters_per_pixel=mpp,
        bounds_m=(0.0, 0.0, w * mpp, h * mpp),
        units=[unit_main, unit_iso],
        corridor_geometry_m=_mask_to_corridor_poly(mask, tf),
        entrances=[],
        pois=[],
    )

    out = build_stage4_graph(mask, stage3, cfg)
    assert len(out.disconnected_node_ids) >= 1
    assert any("Disconnected" in msg for msg in out.warnings)
    assert out.connected_unit_coverage_pct == 50.0


def test_stage4_interim_roundtrip_metrics_and_debug_overlay(tmp_path: Path) -> None:
    h, w = 100, 160
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)
    cfg = _make_config(meters_per_pixel=mpp, min_spur_length_m=2.0)

    # Loop around a central kiosk island to verify multi=True expansion.
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[20:80, 20:140] = 255
    mask[42:58, 65:95] = 0
    kiosk = _unit_from_px_box(1, 65, 42, 95, 58, tf, kind="kiosk", name="Loop Kiosk")

    topo = build_skeleton_graph(mask, tf)
    seg = expand_polylines_to_segment_graph(topo, level_id="test-l1", ordinal=0, simplify_tol_m=0.5)
    assert seg.number_of_edges() >= 2

    stage3 = Stage3Output(
        venue_id="test-venue",
        level_id="test-l1",
        source_image_shape=(h, w),
        meters_per_pixel=mpp,
        bounds_m=(0.0, 0.0, w * mpp, h * mpp),
        units=[kiosk],
        corridor_geometry_m=_mask_to_corridor_poly(mask, tf),
        entrances=[MarkerCandidate(x_px=20.0, y_px=50.0, kind="entrance", confidence=1.0)],
        pois=[MarkerCandidate(x_px=130.0, y_px=50.0, kind="info", confidence=0.9)],
    )
    out = build_stage4_graph(mask, stage3, cfg)

    metrics = compute_stage4_metrics(out)
    assert set(metrics.keys()) == {
        "skeleton_nodes",
        "skeleton_edges",
        "spurs_pruned",
        "connected_unit_coverage_pct",
    }

    saved = save_stage4_interim(out, data_dir=tmp_path)
    assert saved.is_file()
    loaded = load_stage4_interim("test-venue", "test-l1", data_dir=tmp_path)
    assert loaded.skeleton_nodes == out.skeleton_nodes
    assert loaded.skeleton_edges == out.skeleton_edges
    assert loaded.spurs_pruned == out.spurs_pruned
    assert loaded.connected_unit_coverage_pct == out.connected_unit_coverage_pct
    assert len(loaded.routing_graph.nodes) == len(out.routing_graph.nodes)
    assert len(loaded.routing_graph.edges) == len(out.routing_graph.edges)

    fake_bgr = np.full((h, w, 3), 245, dtype=np.uint8)
    dbg_path = render_stage4_debug(out, stage3, fake_bgr, data_dir=tmp_path)
    assert dbg_path.is_file()
    img = cv2.imread(str(dbg_path))
    assert img is not None
    assert img.shape == (h + HEADER_HEIGHT, w, 3)


def test_clean_corridor_mask_carves_added_kiosk_without_pinching() -> None:
    h, w = 120, 180
    mpp = 0.5
    tf = PixelMetricTransform(image_height=h, image_width=w, meters_per_pixel=mpp)

    # Wide corridor with an added center-aisle kiosk sitting directly on top of the mask.
    wide_mask = np.zeros((h, w), dtype=np.uint8)
    wide_mask[25:95, 20:160] = 255
    wide_kiosk = _unit_from_px_box(1, 80, 52, 100, 68, tf, kind="kiosk", name="Center Kiosk")

    cleaned_wide = clean_corridor_mask(wide_mask, [wide_kiosk], tf)
    # Kiosk interior must be carved out so the skeleton routes around it.
    assert np.all(cleaned_wide[55:65, 83:97] == 0)
    cc_wide, _ = cv2.connectedComponents((cleaned_wide > 0).astype(np.uint8), connectivity=8)
    assert cc_wide == 2

    # Verify generated skeleton corridor edges avoid the carved kiosk interior.
    s3 = Stage3Output(
        venue_id="test-venue",
        level_id="test-l1",
        source_image_shape=(h, w),
        meters_per_pixel=mpp,
        bounds_m=(0.0, 0.0, w * mpp, h * mpp),
        units=[wide_kiosk],
        corridor_geometry_m=_mask_to_corridor_poly(wide_mask, tf),
        entrances=[],
        pois=[],
    )
    out = build_stage4_graph(wide_mask, s3, _make_config(meters_per_pixel=mpp, min_spur_length_m=1.0))
    from shapely.geometry import LineString

    nodes = {n.id: n for n in out.routing_graph.nodes}
    shrunk = wide_kiosk.geometry_m.buffer(-0.2)
    for edge in out.routing_graph.edges:
        if edge.kind != "corridor":
            continue
        seg = LineString(
            [(nodes[edge.source].x, nodes[edge.source].y), (nodes[edge.target].x, nodes[edge.target].y)]
        )
        assert not seg.intersects(shrunk)

    # Narrow corridor completely blocked by a kiosk must remain connected (skip carving).
    narrow_mask = np.zeros((h, w), dtype=np.uint8)
    narrow_mask[52:68, 20:160] = 255
    blocking_kiosk = _unit_from_px_box(2, 82, 50, 98, 70, tf, kind="kiosk", name="Blocking Kiosk")
    cleaned_narrow = clean_corridor_mask(narrow_mask, [blocking_kiosk], tf)
    cc_narrow, _ = cv2.connectedComponents((cleaned_narrow > 0).astype(np.uint8), connectivity=8)
    assert cc_narrow == 2
