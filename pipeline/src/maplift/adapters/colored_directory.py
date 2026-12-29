"""Stage 1 extractor for flat color-coded directory maps (e.g., Orchard Park Mall).

Algorithm overview (see docs/cv-pipeline.md §2.1 & docs/DECISIONS.md D-09 / D-10):
1. Alpha-composite RGBA inputs onto solid white.
2. Discover dominant color swatches via deterministic LAB K-Means clustering.
3. Classify cluster roles using border location, luminance, chroma, and erosion survival
   (no hardcoded RGB values). Automatically detects a distinct off-white interior corridor
   cluster when present, falling back to pure-white corridor extraction otherwise.
4. Separate touching units via LAB cluster-median residual seam carving (splitting thin
   ~1px dark/grey dividers between beige shops and darker slate dividers between anchors),
   fill interior text/logo holes, and reclaim thin seam pixels via constrained nearest-seed
   distance transform (zero overlaps, zero hallway expansion).
5. Seal entrance gaps via bounded morphological closing (+ optional config ``seal_lines``)
   and flood-fill from image borders to exclude the outdoor parking lot and wide cutouts.
6. Detect indoor circular amenity icon candidates (excluding outdoor ``P`` icons) and
   perimeter entrance triangle candidates.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt

from maplift.adapters.base import Stage1Adapter, register_adapter, validate_stage1_output
from maplift.config import VenueConfig
from maplift.models import MarkerCandidate, Stage1Output, UnitInstanceMeta, UnitKind


@dataclass(slots=True)
class _ClusterStats:
    cluster_id: int
    center_lab: np.ndarray
    area_px: int
    border_frac: float
    erode_survival: float
    mean_l: float
    chroma: float


def load_image_bgr(path: Path) -> np.ndarray:
    """Load an image as 3-channel BGR, compositing RGBA transparency onto solid white."""
    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise FileNotFoundError(f"Could not read image: {path}")
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        alpha = img[:, :, 3].astype(np.float32)[:, :, None] / 255.0
        rgb = img[:, :, :3].astype(np.float32) * alpha + 255.0 * (1.0 - alpha)
        return np.clip(rgb, 0, 255).astype(np.uint8)
    return img[:, :, :3].copy()


def _discover_palette(
    image_bgr: np.ndarray,
    num_clusters: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Run deterministic LAB K-Means and return (lab_float, labels, centers_lab, quantized_bgr)."""
    height, width = image_bgr.shape[:2]
    lab_u8 = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    lab_f = lab_u8.astype(np.float32)

    flat = lab_f.reshape(-1, 3)
    stride = 4 if flat.shape[0] > 4000 else 1
    sample = flat[::stride]
    k = min(num_clusters, max(2, len(np.unique(sample, axis=0))))

    cv2.setRNGSeed(42)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, _, centers = cv2.kmeans(sample, k, None, criteria, 5, cv2.KMEANS_PP_CENTERS)

    # Assign in chunks to keep peak memory small on large maps.
    labels_flat = np.empty(flat.shape[0], dtype=np.uint8)
    chunk_size = 200_000
    for start in range(0, flat.shape[0], chunk_size):
        end = min(start + chunk_size, flat.shape[0])
        dists = np.linalg.norm(flat[start:end, None, :] - centers[None, :, :], axis=2)
        labels_flat[start:end] = np.argmin(dists, axis=1).astype(np.uint8)

    labels = labels_flat.reshape(height, width)
    centers_u8 = np.clip(np.round(centers), 0, 255).astype(np.uint8)
    centers_bgr = cv2.cvtColor(centers_u8.reshape(1, -1, 3), cv2.COLOR_LAB2BGR)[0]
    quantized_bgr = centers_bgr[labels]
    return lab_f, labels, centers, quantized_bgr


def _classify_clusters(
    labels: np.ndarray,
    centers_lab: np.ndarray,
) -> tuple[int, int | None, list[int], int | None, list[_ClusterStats]]:
    """Assign semantic roles to LAB clusters using location, luminance, chroma, and solidity."""
    height, width = labels.shape
    border_mask = np.zeros((height, width), dtype=bool)
    border_mask[0, :] = True
    border_mask[-1, :] = True
    border_mask[:, 0] = True
    border_mask[:, -1] = True

    erode_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    stats: list[_ClusterStats] = []
    for k in range(centers_lab.shape[0]):
        mask = (labels == k).astype(np.uint8) * 255
        area = int(np.count_nonzero(mask))
        border_frac = float(np.mean(mask[border_mask] > 0)) if area > 0 else 0.0
        eroded = cv2.erode(mask, erode_kernel)
        survival = float(np.count_nonzero(eroded)) / max(area, 1)
        c = centers_lab[k]
        chroma = float(np.hypot(c[1] - 128.0, c[2] - 128.0))
        stats.append(
            _ClusterStats(
                cluster_id=k,
                center_lab=c,
                area_px=area,
                border_frac=border_frac,
                erode_survival=survival,
                mean_l=float(c[0]),
                chroma=chroma,
            )
        )

    solid = [s for s in stats if s.erode_survival >= 0.35 and s.area_px > 0]
    if not solid:
        solid = sorted(stats, key=lambda s: s.area_px, reverse=True)[:2]

    # Background is the solid cluster dominating the outer image border (tie-break: brightest).
    bg_stat = max(solid, key=lambda s: (round(s.border_frac, 3), s.mean_l))
    bg_k = bg_stat.cluster_id

    # Optional distinct off-white interior corridor fill (e.g., Orchard Park BGR 243,242,242).
    corridor_candidates = [
        s
        for s in solid
        if s.cluster_id != bg_k and s.mean_l >= 232.0 and s.chroma <= 10.0 and s.border_frac < 0.1
    ]
    corridor_k: int | None = None
    if corridor_candidates:
        corridor_k = max(corridor_candidates, key=lambda s: s.area_px).cluster_id

    unit_ks = [
        s.cluster_id
        for s in solid
        if s.cluster_id != bg_k and s.cluster_id != corridor_k and s.mean_l < 235.0
    ]

    # Dark non-solid cluster (strokes, text, icons, entrance triangles).
    non_solid = [s for s in stats if s.cluster_id != bg_k and s.cluster_id not in unit_ks]
    dark_candidates = [s for s in non_solid if s.mean_l < 70.0 and s.cluster_id != corridor_k]
    dark_k = min(dark_candidates, key=lambda s: s.mean_l).cluster_id if dark_candidates else None

    return bg_k, corridor_k, unit_ks, dark_k, stats


def _extract_naive_instances(
    labels: np.ndarray,
    unit_ks: list[int],
    min_unit_area_px: int,
) -> np.ndarray:
    """Naive connected components without seam carving (kept strictly for debug comparisons)."""
    naive = np.zeros(labels.shape, dtype=np.int32)
    next_id = 1
    for k in unit_ks:
        mask = (labels == k).astype(np.uint8)
        num, cc, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
        for comp_id in range(1, num):
            if int(stats[comp_id, cv2.CC_STAT_AREA]) >= min_unit_area_px:
                naive[cc == comp_id] = next_id
                next_id += 1
    return naive


def _fill_component_holes(comp_mask: np.ndarray) -> np.ndarray:
    """Fill all interior holes (text/logos) inside a single binary component mask."""
    h, w = comp_mask.shape
    padded = np.zeros((h + 2, w + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = comp_mask
    flood = padded.copy()
    ff_mask = np.zeros((h + 4, w + 4), dtype=np.uint8)
    cv2.floodFill(flood, ff_mask, (0, 0), 255)
    holes = cv2.bitwise_not(flood)
    filled = padded | holes
    return filled[1:-1, 1:-1]


def _extract_seam_carved_instances(
    lab_f: np.ndarray,
    labels: np.ndarray,
    unit_ks: list[int],
    bg_k: int,
    corridor_k: int | None,
    min_unit_area_px: int,
    lab_tolerance: float,
) -> tuple[np.ndarray, dict[int, int]]:
    """Split touching units via LAB cluster-median seam carving and reclaim thin seam pixels.

    Returns ``(unit_instances, instance_cluster_map)``.
    """
    height, width = labels.shape
    raw_components: list[tuple[int, int, tuple[int, int, int, int], np.ndarray]] = []
    # Keep track of pure fill mask so we don't accidentally swallow a nested distinct unit.
    all_pure = np.zeros((height, width), dtype=bool)

    for k in unit_ks:
        cluster_mask = labels == k
        if not np.any(cluster_mask):
            continue
        median_lab = np.median(lab_f[cluster_mask], axis=0)
        lab_dist = np.linalg.norm(lab_f - median_lab[None, None, :], axis=2)
        pure_fill = (cluster_mask & (lab_dist <= lab_tolerance)).astype(np.uint8)

        num, cc, stats, _ = cv2.connectedComponentsWithStats(pure_fill, connectivity=4)
        for comp_id in range(1, num):
            area = int(stats[comp_id, cv2.CC_STAT_AREA])
            if area < min_unit_area_px:
                continue
            x = int(stats[comp_id, cv2.CC_STAT_LEFT])
            y = int(stats[comp_id, cv2.CC_STAT_TOP])
            w = int(stats[comp_id, cv2.CC_STAT_WIDTH])
            h = int(stats[comp_id, cv2.CC_STAT_HEIGHT])
            comp_sub = ((cc[y : y + h, x : x + w] == comp_id).astype(np.uint8)) * 255
            # Only protect surviving units so tiny specks inside closed logo letters
            # (e.g., O, e, L, B, R) do not block hole filling.
            all_pure[y : y + h, x : x + w] |= comp_sub > 0
            raw_components.append((area, k, (x, y, w, h), comp_sub))

    # Paint largest first so smaller nested units (e.g., inset kiosks inside anchors) survive.
    raw_components.sort(key=lambda item: item[0], reverse=True)
    unit_instances = np.zeros((height, width), dtype=np.int32)
    instance_cluster: dict[int, int] = {}

    next_id = 1
    for _area, k, (x, y, w, h), comp_sub in raw_components:
        filled_sub = _fill_component_holes(comp_sub) > 0
        roi = unit_instances[y : y + h, x : x + w]
        # Claim pure core pixels unconditionally; claim hole-filled pixels only where unassigned
        # and not belonging to another component's pure fill.
        core_mask = comp_sub > 0
        pure_roi = all_pure[y : y + h, x : x + w]
        fill_only = filled_sub & ~core_mask & ~pure_roi & (roi == 0)
        roi[core_mask | fill_only] = next_id
        instance_cluster[next_id] = k
        next_id += 1

    # Constrained nearest-seed reclamation of thin carved seam pixels (<= 2px).
    # Never expand into background white or the distinct off-white corridor cluster.
    if np.any(unit_instances > 0):
        disallowed = labels == bg_k
        if corridor_k is not None:
            disallowed |= labels == corridor_k
        reclaim_allowed = (unit_instances == 0) & ~disallowed
        dist, indices = distance_transform_edt(unit_instances == 0, return_indices=True)
        reclaim_mask = reclaim_allowed & (dist <= 2.2)
        unit_instances[reclaim_mask] = unit_instances[
            indices[0][reclaim_mask],
            indices[1][reclaim_mask],
        ]

    # Absorb tiny same-color islands enclosed inside a much larger parent unit
    # (e.g., hollow centers of stylized anchor logo letters like Sport Chek's "O" or Leon's).
    unique_ids, counts = np.unique(unit_instances[unit_instances > 0], return_counts=True)
    area_map = {int(uid): int(cnt) for uid, cnt in zip(unique_ids, counts, strict=True)}
    ring_kernel = np.ones((3, 3), dtype=np.uint8)
    absorbed_parents: set[int] = set()
    any_absorbed = False

    for uid, area in sorted(area_map.items(), key=lambda item: item[1]):
        if area > 800:
            continue
        ys, xs = np.where(unit_instances == uid)
        if ys.size == 0:
            continue
        y0 = max(0, int(ys.min()) - 4)
        y1 = min(height, int(ys.max()) + 5)
        x0 = max(0, int(xs.min()) - 4)
        x1 = min(width, int(xs.max()) + 5)
        inst_roi = unit_instances[y0:y1, x0:x1]
        self_mask = (inst_roi == uid).astype(np.uint8)
        ring = (cv2.dilate(self_mask, ring_kernel) > 0) & (self_mask == 0)
        other_labels = inst_roi[ring]
        other_labels = other_labels[other_labels > 0]
        if other_labels.size == 0:
            continue
        vals, cnts = np.unique(other_labels, return_counts=True)
        best_idx = int(np.argmax(cnts))
        parent_id = int(vals[best_idx])
        parent_area = area_map.get(parent_id, 0)
        if (
            parent_id != uid
            and (cnts[best_idx] / other_labels.size) >= 0.75
            and instance_cluster.get(parent_id) == instance_cluster.get(uid)
            and area <= 0.10 * parent_area
        ):
            unit_instances[unit_instances == uid] = parent_id
            area_map[parent_id] = parent_area + area
            instance_cluster.pop(uid, None)
            absorbed_parents.add(parent_id)
            any_absorbed = True

    if any_absorbed:
        # Heal any remaining enclosed ink ring left inside parent units after island absorption.
        for parent_id in absorbed_parents:
            ys, xs = np.where(unit_instances == parent_id)
            if ys.size == 0:
                continue
            y0 = max(0, int(ys.min()) - 2)
            y1 = min(height, int(ys.max()) + 3)
            x0 = max(0, int(xs.min()) - 2)
            x1 = min(width, int(xs.max()) + 3)
            parent_roi = unit_instances[y0:y1, x0:x1]
            parent_bin = ((parent_roi == parent_id).astype(np.uint8)) * 255
            filled = _fill_component_holes(parent_bin) > 0
            parent_roi[filled & (parent_roi == 0)] = parent_id

        # Remap surviving positive IDs to contiguous 1..N preserving relative order.
        old_ids = sorted(int(uid) for uid in np.unique(unit_instances) if uid > 0)
        remap = np.zeros(int(unit_instances.max()) + 1, dtype=np.int32)
        new_cluster: dict[int, int] = {}
        for new_id, old_id in enumerate(old_ids, start=1):
            remap[old_id] = new_id
            new_cluster[new_id] = instance_cluster[old_id]
        unit_instances = remap[unit_instances]
        instance_cluster = new_cluster

    return unit_instances, instance_cluster


def _isolate_corridors(
    unit_instances: np.ndarray,
    labels: np.ndarray,
    bg_k: int,
    corridor_k: int | None,
    config: VenueConfig,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Close entrance gaps, flood-fill exterior parking lot, and return indoor corridor mask.

    Returns ``(corridor_mask, exterior_mask, closed_footprint)``.
    """
    height, width = unit_instances.shape
    min_corridor_area = max(config.stage1.min_unit_area_px * 2, 240)
    footprint = (unit_instances > 0).astype(np.uint8) * 255
    if corridor_k is not None:
        # Filter out tiny anti-aliased off-white fringes around outdoor 'P' icons and triangles
        # so they never seed fake blobs inside closed_footprint.
        corr_cc_in = (labels == corridor_k).astype(np.uint8)
        num_f, cc_f, stats_f, _ = cv2.connectedComponentsWithStats(corr_cc_in, connectivity=4)
        for fid in range(1, num_f):
            if int(stats_f[fid, cv2.CC_STAT_AREA]) >= min_corridor_area:
                footprint[cc_f == fid] = 255

    # Optional manual escape-hatch seal lines from config.yaml.
    for p1, p2 in config.stage1.seal_lines:
        pt1 = (round(p1[0]), round(p1[1]))
        pt2 = (round(p2[0]), round(p2[1]))
        cv2.line(footprint, pt1, pt2, 255, thickness=3)

    gap = config.stage1.entrance_gap_max_px
    kernel_size = gap if gap % 2 == 1 else gap + 1
    close_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    closed_footprint = cv2.morphologyEx(footprint, cv2.MORPH_CLOSE, close_kernel)

    # Flood-fill all exterior pixels reachable from the image border.
    inv_closed = cv2.bitwise_not(closed_footprint)
    padded = np.full((height + 2, width + 2), 255, dtype=np.uint8)
    padded[1:-1, 1:-1] = inv_closed
    ff_mask = np.zeros((height + 4, width + 4), dtype=np.uint8)
    cv2.floodFill(padded, ff_mask, (0, 0), 128)
    exterior_mask = padded[1:-1, 1:-1] == 128

    if corridor_k is not None:
        raw_corridor = (labels == corridor_k) & ~exterior_mask & (unit_instances == 0)
    else:
        raw_corridor = (labels == bg_k) & ~exterior_mask & (unit_instances == 0)

    # Fill tiny enclosed non-unit holes (e.g., dark amenity icons / floating kiosk labels)
    # inside the indoor corridor mask so the corridor surface stays continuous.
    max_hole_area = max(600, round(0.0006 * height * width))
    corridor_u8 = raw_corridor.astype(np.uint8) * 255
    hole_candidates = (~raw_corridor & (unit_instances == 0) & ~exterior_mask).astype(np.uint8)
    num_h, cc_h, stats_h, _ = cv2.connectedComponentsWithStats(hole_candidates, connectivity=8)
    for hid in range(1, num_h):
        if int(stats_h[hid, cv2.CC_STAT_AREA]) <= max_hole_area:
            corridor_u8[cc_h == hid] = 255

    # Keep only substantial connected corridor regions (drop stray enclosed specks).
    num_c, cc_c, stats_c, _ = cv2.connectedComponentsWithStats(
        (corridor_u8 > 0).astype(np.uint8),
        connectivity=4,
    )
    corridor_mask = np.zeros((height, width), dtype=np.uint8)
    for cid in range(1, num_c):
        if int(stats_c[cid, cv2.CC_STAT_AREA]) >= min_corridor_area:
            corridor_mask[cc_c == cid] = 255

    return corridor_mask, exterior_mask, closed_footprint


def _classify_units_and_parents(
    unit_instances: np.ndarray,
    instance_cluster: dict[int, int],
    centers_lab: np.ndarray,
    corridor_mask: np.ndarray,
    meters_per_pixel: float,
) -> dict[int, UnitInstanceMeta]:
    """Classify separated units into anchor/kiosk/inline using metric area and detect parents."""
    height, width = unit_instances.shape
    ring_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    corridor_bool = corridor_mask > 0
    m2_per_px = meters_per_pixel * meters_per_pixel

    unique_ids, counts = np.unique(unit_instances, return_counts=True)
    area_map = {
        int(uid): int(cnt) for uid, cnt in zip(unique_ids, counts, strict=True) if int(uid) > 0
    }
    dark_unit_l = min(
        (float(centers_lab[k][0]) for k in set(instance_cluster.values())),
        default=128.0,
    )

    metadata: dict[int, UnitInstanceMeta] = {}
    for uid, area in sorted(area_map.items()):
        # Inspect a tight padded bounding box around each unit for fast neighbor queries.
        ys, xs = np.where(unit_instances == uid)
        y0 = max(0, int(ys.min()) - 4)
        y1 = min(height, int(ys.max()) + 5)
        x0 = max(0, int(xs.min()) - 4)
        x1 = min(width, int(xs.max()) + 5)

        inst_roi = unit_instances[y0:y1, x0:x1]
        self_mask = (inst_roi == uid).astype(np.uint8)
        dilated = cv2.dilate(self_mask, ring_kernel)
        ring = (dilated > 0) & (self_mask == 0)
        ring_total = int(np.count_nonzero(ring))

        parent_id: int | None = None
        if ring_total > 0:
            ring_labels = inst_roi[ring]
            other_labels = ring_labels[ring_labels > 0]
            if other_labels.size > 0:
                vals, cnts = np.unique(other_labels, return_counts=True)
                best_idx = int(np.argmax(cnts))
                cand_id = int(vals[best_idx])
                if area_map.get(cand_id, 0) > area and (cnts[best_idx] / ring_total) >= 0.75:
                    parent_id = cand_id

            corridor_frac = float(np.count_nonzero(corridor_bool[y0:y1, x0:x1][ring])) / ring_total
        else:
            corridor_frac = 0.0

        k = instance_cluster.get(uid, -1)
        is_dark_cluster = k >= 0 and float(centers_lab[k][0]) <= dark_unit_l + 15.0

        area_m2 = area * m2_per_px
        kind: UnitKind
        if area_m2 >= 900.0 or (is_dark_cluster and area_m2 >= 600.0):
            kind = "anchor"
        elif area_m2 <= 185.0 and corridor_frac >= 0.65:
            kind = "kiosk"
        else:
            kind = "inline"

        metadata[uid] = UnitInstanceMeta(
            instance_id=uid,
            kind=kind,
            area_px=area,
            parent_instance_id=parent_id,
        )

    return metadata


def _detect_markers(
    labels: np.ndarray,
    dark_k: int | None,
    exterior_mask: np.ndarray,
    closed_footprint: np.ndarray,
    corridor_mask: np.ndarray,
) -> tuple[list[MarkerCandidate], list[MarkerCandidate]]:
    """Detect candidate perimeter entrance triangles and indoor circular amenity icons."""
    if dark_k is None:
        return [], []

    dark_mask = (labels == dark_k).astype(np.uint8)
    dist_to_footprint = distance_transform_edt(closed_footprint == 0)
    dist_to_corridor = distance_transform_edt(corridor_mask == 0)
    num, _, stats, centroids = cv2.connectedComponentsWithStats(dark_mask, connectivity=8)

    entrances: list[MarkerCandidate] = []
    pois: list[MarkerCandidate] = []
    height, width = labels.shape
    img_area = height * width
    max_dim = max(height, width)

    poi_area_max = max(350, round(0.00035 * img_area))
    poi_corridor_dist_max = max(12.0, 0.012 * max_dim)
    entrance_area_max = max(80, round(0.00008 * img_area))
    entrance_footprint_dist_max = max(35.0, 0.032 * max_dim)

    for comp_id in range(1, num):
        area = int(stats[comp_id, cv2.CC_STAT_AREA])
        w = int(stats[comp_id, cv2.CC_STAT_WIDTH])
        h = int(stats[comp_id, cv2.CC_STAT_HEIGHT])
        cx, cy = float(centroids[comp_id][0]), float(centroids[comp_id][1])
        ix = min(max(round(cx), 0), width - 1)
        iy = min(max(round(cy), 0), height - 1)
        aspect = w / max(h, 1)
        fill = area / max(w * h, 1)

        # Indoor circular POI icons (restroom, info, food court, ATM). Checking proximity to
        # the real indoor corridor_mask guarantees outdoor 'P' parking circles are ignored.
        if (
            90 <= area <= poi_area_max
            and 12 <= w <= 36
            and 12 <= h <= 36
            and 0.78 <= aspect <= 1.28
            and 0.45 <= fill <= 0.85
            and not exterior_mask[iy, ix]
            and float(dist_to_corridor[iy, ix]) <= poi_corridor_dist_max
        ):
            pois.append(
                MarkerCandidate(
                    x_px=round(cx, 1),
                    y_px=round(cy, 1),
                    kind="unknown",
                    confidence=0.75,
                )
            )
            continue

        # Small dark perimeter entrance triangles just outside/touching the building footprint.
        if (
            25 <= area <= entrance_area_max
            and 6 <= w <= 22
            and 6 <= h <= 22
            and 0.55 <= aspect <= 1.75
            and 0.42 <= fill <= 0.72
            and float(dist_to_footprint[iy, ix]) <= entrance_footprint_dist_max
            and exterior_mask[iy, ix]
        ):
            entrances.append(
                MarkerCandidate(
                    x_px=round(cx, 1),
                    y_px=round(cy, 1),
                    kind="entrance",
                    confidence=0.70,
                )
            )

    return entrances, pois


@register_adapter
class ColoredDirectoryAdapter(Stage1Adapter):
    """Stage 1 adapter for flat color-coded mall/directory floorplan images."""

    name: ClassVar[str] = "colored_directory"

    def extract(self, image_bgr: np.ndarray, config: VenueConfig, level_id: str) -> Stage1Output:
        _ = config.get_level(level_id)
        if image_bgr.ndim != 3 or image_bgr.shape[2] != 3:
            raise ValueError(f"Expected 3-channel BGR image, got shape {image_bgr.shape}")

        height, width = image_bgr.shape[:2]
        lab_f, palette_labels, centers_lab, quantized_bgr = _discover_palette(
            image_bgr,
            config.stage1.palette_clusters,
        )
        bg_k, corridor_k, unit_ks, dark_k, _stats = _classify_clusters(palette_labels, centers_lab)

        naive_instances = _extract_naive_instances(
            palette_labels,
            unit_ks,
            config.stage1.min_unit_area_px,
        )
        unit_instances, instance_cluster = _extract_seam_carved_instances(
            lab_f=lab_f,
            labels=palette_labels,
            unit_ks=unit_ks,
            bg_k=bg_k,
            corridor_k=corridor_k,
            min_unit_area_px=config.stage1.min_unit_area_px,
            lab_tolerance=config.stage1.unit_fill_lab_tolerance,
        )
        corridor_mask, exterior_mask, closed_footprint = _isolate_corridors(
            unit_instances=unit_instances,
            labels=palette_labels,
            bg_k=bg_k,
            corridor_k=corridor_k,
            config=config,
        )
        unit_metadata = _classify_units_and_parents(
            unit_instances=unit_instances,
            instance_cluster=instance_cluster,
            centers_lab=centers_lab,
            corridor_mask=corridor_mask,
            meters_per_pixel=config.meters_per_pixel,
        )
        entrances, pois = _detect_markers(
            labels=palette_labels,
            dark_k=dark_k,
            exterior_mask=exterior_mask,
            closed_footprint=closed_footprint,
            corridor_mask=corridor_mask,
        )

        output = Stage1Output(
            source_image_shape=(height, width),
            unit_instances=unit_instances,
            unit_metadata=unit_metadata,
            corridor_mask=corridor_mask,
            entrances=entrances,
            pois=pois,
            debug_layers={
                "palette_clusters": quantized_bgr,
                "naive_unit_instances": naive_instances,
                "exterior_mask": exterior_mask.astype(np.uint8) * 255,
                "closed_footprint": closed_footprint,
            },
        )
        validate_stage1_output(output)
        return output
