"""Stage 5: IMDF-inspired GeoJSON + routing_graph.json static bundle exporter.

Compiles Stages 1–4 interim outputs into a deterministic, schema-compliant static
bundle under ``data/processed/<venue>/`` (docs/schema.md §3, viewer/src/types/schema.ts),
plus aggregated pipeline metrics in ``metrics.json``.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import networkx as nx
import shapely
from shapely.geometry import MultiPolygon, Polygon, box, mapping
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from maplift.config import DEFAULT_DATA_DIR, REPO_ROOT, VenueConfig, load_venue_config
from maplift.models import GraphEdge, GraphNode, LevelManifestEntry, RoutingGraph, VenueManifest
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output, load_stage3_interim
from maplift.stages.stage4_graph import Stage4Output, load_stage4_interim

logger = logging.getLogger(__name__)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

BUNDLE_FILENAMES: dict[str, str] = {
    "venue": "venue.geojson",
    "building": "building.geojson",
    "level": "level.geojson",
    "unit": "unit.geojson",
    "opening": "opening.geojson",
    "amenity": "amenity.geojson",
    "routing_graph": "routing_graph.json",
}


@dataclass(slots=True)
class Stage5Output:
    """Summary of exported Stage 5 static spatial bundle and metrics."""

    venue_id: str
    bundle_dir: Path
    files: dict[str, Path]
    bundle_size_kb: float
    metrics: dict[str, Any]
    unit_count: int = 0
    opening_count: int = 0
    amenity_count: int = 0
    graph_node_count: int = 0
    graph_edge_count: int = 0
    warnings: list[str] = field(default_factory=list)


def _slugify(text: str | None, fallback: str) -> str:
    """Convert display text to a lowercase ASCII slug."""
    if not text:
        return fallback
    slug = _NON_ALNUM_RE.sub("-", text.lower()).strip("-")
    if len(slug) > 48:
        slug = slug[:48].rstrip("-")
    return slug or fallback


def _unique_id(base: str, seen: set[str]) -> str:
    """Return ``base`` if unused, else append ``-2``, ``-3``, ... until unique."""
    if base not in seen:
        seen.add(base)
        return base
    suffix = 2
    while f"{base}-{suffix}" in seen:
        suffix += 1
    candidate = f"{base}-{suffix}"
    seen.add(candidate)
    return candidate


def _extract_polygons(geom: BaseGeometry, *, min_area: float = 1e-4) -> list[Polygon]:
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > min_area else []
    polys: list[Polygon] = []
    if hasattr(geom, "geoms"):
        for part in geom.geoms:
            polys.extend(_extract_polygons(part, min_area=min_area))
    return polys


def _clean_polygonal_for_export(geom: BaseGeometry) -> Polygon | MultiPolygon:
    """Normalize geometry to a valid, CCW-oriented Polygon or MultiPolygon."""
    if geom.is_empty:
        return Polygon()
    snapped = shapely.set_precision(geom, 0.001)
    repaired = shapely.make_valid(snapped)
    polys = [orient(p, sign=1.0) for p in _extract_polygons(repaired, min_area=1e-4)]
    if not polys:
        return Polygon()
    if len(polys) == 1:
        return polys[0]
    return MultiPolygon(polys)


def _round_coords(obj: Any, ndigits: int = 3) -> Any:
    """Recursively round float coordinates inside GeoJSON mapping dicts."""
    if isinstance(obj, float):
        return round(obj, ndigits)
    if isinstance(obj, (list, tuple)):
        return [_round_coords(item, ndigits) for item in obj]
    if isinstance(obj, dict):
        return {k: _round_coords(v, ndigits) for k, v in obj.items()}
    return obj


def _to_multipolygon_geojson(geom: BaseGeometry) -> dict[str, Any]:
    """Serialize any polygonal geometry strictly as a GeoJSON MultiPolygon."""
    cleaned = _clean_polygonal_for_export(geom)
    if cleaned.is_empty:
        return {"type": "MultiPolygon", "coordinates": []}
    if isinstance(cleaned, Polygon):
        cleaned = MultiPolygon([cleaned])
    return _round_coords(mapping(cleaned))


def _unit_height_m(unit: LabeledUnit, ceiling_height_m: float) -> float:
    """Return architectural 3D extrusion height for a unit category."""
    if unit.kind == "kiosk" or unit.category == "kiosk":
        return round(min(1.6, ceiling_height_m), 2)
    if unit.kind == "anchor" or unit.category == "anchor":
        return round(min(4.2, ceiling_height_m), 2)
    return round(min(3.2, ceiling_height_m), 2)


def _expand_bounds(
    bounds: list[float] | None,
    new_bounds: tuple[float, float, float, float],
) -> list[float]:
    min_x, min_y, max_x, max_y = new_bounds
    if bounds is None:
        return [min_x, min_y, max_x, max_y]
    return [
        min(bounds[0], min_x),
        min(bounds[1], min_y),
        max(bounds[2], max_x),
        max(bounds[3], max_y),
    ]


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _load_optional_interim_metrics(
    venue_id: str,
    level_id: str,
    suffix: str,
    *,
    data_dir: Path,
) -> dict[str, int | float] | None:
    path = data_dir / "interim" / venue_id / f"{level_id}_{suffix}"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        metrics = payload.get("metrics")
        if isinstance(metrics, dict):
            return metrics
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _aggregate_metrics(
    config: VenueConfig,
    level_stage3: dict[str, Stage3Output],
    level_stage4: dict[str, Stage4Output],
    *,
    bundle_size_kb: float,
    connected_unit_count: int,
    total_active_units: int,
    stage1_metrics_by_level: dict[str, dict[str, int | float]] | None,
    stage2_metrics_by_level: dict[str, dict[str, int | float]] | None,
) -> dict[str, Any]:
    """Aggregate Stage 1–5 metrics matching docs/schema.md §3.4."""
    s1_totals = {
        "units_extracted": 0,
        "anchors": 0,
        "inline_units": 0,
        "kiosks": 0,
        "entrance_candidates": 0,
        "poi_candidates": 0,
        "corridor_area_px": 0,
    }
    if stage1_metrics_by_level:
        for m in stage1_metrics_by_level.values():
            for key in s1_totals:
                s1_totals[key] += int(m.get(key, 0))

    raw_vertices = 0
    simplified_vertices = 0
    if stage2_metrics_by_level:
        for m in stage2_metrics_by_level.values():
            raw_vertices += int(m.get("raw_vertices", 0))
            simplified_vertices += int(m.get("simplified_vertices", 0))
    vertex_reduction_pct = (
        round(100.0 * (raw_vertices - simplified_vertices) / raw_vertices, 1)
        if raw_vertices > 0
        else 0.0
    )

    auto_count = 0
    review_count = 0
    missing_count = 0
    hitl_override_count = 0
    ignored_count = 0
    merged_count = 0
    for s3 in level_stage3.values():
        for u in s3.units:
            if u.ignored:
                continue
            if u.review_status in ("confident", "verified"):
                auto_count += 1
            elif u.review_status == "needs_review":
                review_count += 1
            else:
                missing_count += 1
        hitl_override_count += s3.hitl_override_count
        ignored_count += s3.ignored_count
        merged_count += s3.merged_count

    s3_total = auto_count + review_count + missing_count
    auto_pct = round(100.0 * auto_count / s3_total, 1) if s3_total else 0.0
    review_pct = round(100.0 * review_count / s3_total, 1) if s3_total else 0.0
    missing_pct = round(100.0 * missing_count / s3_total, 1) if s3_total else 0.0

    skeleton_nodes = sum(s4.skeleton_nodes for s4 in level_stage4.values())
    skeleton_edges = sum(s4.skeleton_edges for s4 in level_stage4.values())
    spurs_pruned = sum(s4.spurs_pruned for s4 in level_stage4.values())
    coverage_pct = (
        round(100.0 * connected_unit_count / total_active_units, 1)
        if total_active_units > 0
        else 0.0
    )

    return {
        "schema_version": config.schema_version,
        "venue_id": config.venue_id,
        "stage1": s1_totals,
        "stage2": {
            "raw_vertices": raw_vertices,
            "simplified_vertices": simplified_vertices,
            "vertex_reduction_pct": vertex_reduction_pct,
        },
        "stage3": {
            "auto_labeled_pct": auto_pct,
            "needs_review_pct": review_pct,
            "missing_pct": missing_pct,
            "hitl_override_count": hitl_override_count,
            "ignored_count": ignored_count,
            "merged_count": merged_count,
        },
        "stage4": {
            "skeleton_nodes": skeleton_nodes,
            "skeleton_edges": skeleton_edges,
            "spurs_pruned": spurs_pruned,
            "connected_unit_coverage_pct": coverage_pct,
        },
        "stage5": {
            "bundle_size_kb": bundle_size_kb,
        },
    }


def export_venue_bundle(
    config: VenueConfig,
    level_stage3: dict[str, Stage3Output],
    level_stage4: dict[str, Stage4Output],
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    stage1_metrics_by_level: dict[str, dict[str, int | float]] | None = None,
    stage2_metrics_by_level: dict[str, dict[str, int | float]] | None = None,
) -> Stage5Output:
    """Export all IMDF-inspired GeoJSON layers, ``routing_graph.json``, ``manifest.json``, and ``metrics.json``."""
    ordered_levels = sorted(config.levels, key=lambda lv: (lv.ordinal, lv.level_id))
    multi_level = len(ordered_levels) > 1
    seen_feature_ids: set[str] = set()
    warnings: list[str] = []

    venue_id_slug = _unique_id(config.venue_id, seen_feature_ids)
    building_id = _unique_id(f"{config.venue_id}-main", seen_feature_ids)

    level_features: list[dict[str, Any]] = []
    unit_features: list[dict[str, Any]] = []
    opening_features: list[dict[str, Any]] = []
    amenity_features: list[dict[str, Any]] = []
    graph_nodes: list[GraphNode] = []
    graph_edges: list[GraphEdge] = []
    level_manifest_entries: list[LevelManifestEntry] = []
    building_geoms: list[BaseGeometry] = []

    overall_bounds: list[float] | None = None
    total_active_units = 0
    connected_unit_keys: set[tuple[str, int]] = set()

    for level in ordered_levels:
        s3 = level_stage3[level.level_id]
        s4 = level_stage4[level.level_id]
        level_prefix = f"{_slugify(level.short_name, 'lvl')}-" if multi_level else ""

        seen_feature_ids.add(level.level_id)
        level_manifest_entries.append(
            LevelManifestEntry(
                id=level.level_id,
                name=level.name,
                short_name=level.short_name,
                ordinal=level.ordinal,
                elevation_m=level.elevation_m,
                ceiling_height_m=level.ceiling_height_m,
            )
        )

        # 1. Assign deterministic slug IDs to all active units before building features.
        active_units = sorted(
            (u for u in s3.units if not u.ignored and not u.geometry_m.is_empty),
            key=lambda u: u.instance_id,
        )
        total_active_units += len(active_units)

        unit_id_map: dict[int, str] = {}
        unit_geom_map: dict[int, Polygon | MultiPolygon] = {}
        level_bounds: list[float] | None = _expand_bounds(None, s3.bounds_m)

        for unit in active_units:
            cleaned_geom = _clean_polygonal_for_export(unit.geometry_m)
            if cleaned_geom.is_empty:
                warnings.append(
                    f"Unit #{unit.instance_id} ({unit.name or 'unnamed'}) became empty after "
                    "export geometry cleanup; skipped"
                )
                continue
            slug = _slugify(unit.name, str(unit.instance_id))
            unit_slug = _unique_id(f"unit-{level_prefix}{slug}", seen_feature_ids)
            unit_id_map[unit.instance_id] = unit_slug
            unit_geom_map[unit.instance_id] = cleaned_geom
            level_bounds = _expand_bounds(level_bounds, cleaned_geom.bounds)
            building_geoms.append(cleaned_geom)

        for unit in active_units:
            if unit.instance_id not in unit_id_map:
                continue
            unit_slug = unit_id_map[unit.instance_id]
            cleaned_geom = unit_geom_map[unit.instance_id]
            parent_slug: str | None = None
            if (
                unit.parent_instance_id is not None
                and unit.parent_instance_id != unit.instance_id
                and unit.parent_instance_id in unit_id_map
            ):
                parent_slug = unit_id_map[unit.parent_instance_id]

            rep = cleaned_geom.representative_point()
            unit_features.append(
                {
                    "type": "Feature",
                    "geometry": _round_coords(mapping(cleaned_geom)),
                    "properties": {
                        "id": unit_slug,
                        "feature_type": "unit",
                        "level_id": level.level_id,
                        "ordinal": level.ordinal,
                        "category": unit.category,
                        "name": unit.name,
                        "aliases": list(unit.aliases),
                        "parent_unit_id": parent_slug,
                        "height_m": _unit_height_m(unit, level.ceiling_height_m),
                        "confidence": round(float(unit.confidence), 3),
                        "source": unit.source,
                        "review_status": unit.review_status,
                        "label_point": [round(float(rep.x), 3), round(float(rep.y), 3)],
                    },
                }
            )

        # 2. Filter routing graph to its primary connected component for clean viewer handoff.
        nx_g = nx.Graph()
        raw_nodes_by_id: dict[str, GraphNode] = {}
        for node in s4.routing_graph.nodes:
            nx_g.add_node(node.id)
            raw_nodes_by_id[node.id] = node
        for edge in s4.routing_graph.edges:
            if edge.source in raw_nodes_by_id and edge.target in raw_nodes_by_id:
                nx_g.add_edge(edge.source, edge.target)

        primary_nodes: set[str] = set()
        if nx_g.number_of_nodes() > 0:
            primary_nodes = max(nx.connected_components(nx_g), key=len)
            dropped_count = nx_g.number_of_nodes() - len(primary_nodes)
            if dropped_count > 0:
                warnings.append(
                    f"Level '{level.level_id}': dropped {dropped_count} node(s) from stray "
                    "non-primary corridor pocket(s) during export"
                )

        node_id_map: dict[str, str] = {
            nid: f"{level_prefix}{nid}" for nid in sorted(primary_nodes)
        }
        node_ref_map: dict[str, str] = {}

        # 3. Export snapped openings belonging to the primary connected component.
        door_counters: dict[int, int] = {}
        entrance_idx = 0
        for op in s4.openings:
            if op.graph_node_id is None or op.graph_node_id not in primary_nodes:
                if op.graph_node_id is not None:
                    warnings.append(
                        f"Level '{level.level_id}': dropped disconnected opening '{op.opening_id}'"
                    )
                continue

            mapped_node_id = node_id_map[op.graph_node_id]
            unit_slug = None
            if op.category == "door" and op.unit_instance_id is not None:
                if op.unit_instance_id not in unit_id_map:
                    continue
                unit_slug = unit_id_map[op.unit_instance_id]
                door_counters[op.unit_instance_id] = door_counters.get(op.unit_instance_id, 0) + 1
                door_num = door_counters[op.unit_instance_id]
                stem = unit_slug.removeprefix("unit-")
                op_slug = _unique_id(f"open-{stem}-{door_num}", seen_feature_ids)
                connected_unit_keys.add((level.level_id, op.unit_instance_id))
            else:
                entrance_idx += 1
                ent_slug = _slugify(op.name, f"entrance-{entrance_idx}")
                op_slug = _unique_id(f"open-{level_prefix}{ent_slug}", seen_feature_ids)

            node_ref_map[mapped_node_id] = op_slug
            level_bounds = _expand_bounds(level_bounds, (op.x_m, op.y_m, op.x_m, op.y_m))
            opening_features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [round(op.x_m, 3), round(op.y_m, 3)],
                    },
                    "properties": {
                        "id": op_slug,
                        "feature_type": "opening",
                        "level_id": level.level_id,
                        "ordinal": level.ordinal,
                        "category": op.category,
                        "name": op.name,
                        "aliases": list(op.aliases),
                        "unit_id": unit_slug,
                        "graph_node_id": mapped_node_id,
                    },
                }
            )

        # 4. Export snapped amenities belonging to the primary connected component.
        amenity_idx = 0
        for am in s4.amenities:
            if am.graph_node_id is None or am.graph_node_id not in primary_nodes:
                if am.graph_node_id is not None:
                    warnings.append(
                        f"Level '{level.level_id}': dropped disconnected amenity '{am.amenity_id}'"
                    )
                continue

            amenity_idx += 1
            mapped_node_id = node_id_map[am.graph_node_id]
            am_slug_base = _slugify(am.name or am.kind, f"poi-{amenity_idx}")
            am_slug = _unique_id(f"amen-{level_prefix}{am_slug_base}", seen_feature_ids)
            node_ref_map[mapped_node_id] = am_slug
            level_bounds = _expand_bounds(level_bounds, (am.x_m, am.y_m, am.x_m, am.y_m))
            amenity_features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [round(am.x_m, 3), round(am.y_m, 3)],
                    },
                    "properties": {
                        "id": am_slug,
                        "feature_type": "amenity",
                        "level_id": level.level_id,
                        "ordinal": level.ordinal,
                        "category": am.kind,
                        "name": am.name,
                        "aliases": [],
                        "accessible": am.kind != "stairs",
                        "graph_node_id": mapped_node_id,
                    },
                }
            )

        # 5. Export graph nodes & edges with rewritten ref_ids.
        for raw_nid in sorted(primary_nodes):
            raw_node = raw_nodes_by_id[raw_nid]
            mapped_id = node_id_map[raw_nid]
            nx_x = round(float(raw_node.x), 3)
            nx_y = round(float(raw_node.y), 3)
            level_bounds = _expand_bounds(level_bounds, (nx_x, nx_y, nx_x, nx_y))
            graph_nodes.append(
                GraphNode(
                    id=mapped_id,
                    level_id=level.level_id,
                    ordinal=level.ordinal,
                    x=nx_x,
                    y=nx_y,
                    kind=raw_node.kind,
                    connector_type=raw_node.connector_type,
                    ref_id=node_ref_map.get(mapped_id),
                )
            )

        for raw_edge in s4.routing_graph.edges:
            if raw_edge.source not in primary_nodes or raw_edge.target not in primary_nodes:
                continue
            src = node_id_map[raw_edge.source]
            dst = node_id_map[raw_edge.target]
            if src == dst:
                continue
            graph_edges.append(
                GraphEdge(
                    source=min(src, dst),
                    target=max(src, dst),
                    weight_m=round(float(raw_edge.weight_m), 3),
                    kind=raw_edge.kind,
                    accessible=bool(raw_edge.accessible),
                )
            )

        # 6. Export level footprint and walkable_area (strictly MultiPolygon).
        walkable_cleaned = _clean_polygonal_for_export(s3.corridor_geometry_m)
        if not walkable_cleaned.is_empty:
            level_bounds = _expand_bounds(level_bounds, walkable_cleaned.bounds)
            building_geoms.append(walkable_cleaned)

        rounded_level_bounds = (
            round(level_bounds[0], 3),
            round(level_bounds[1], 3),
            round(level_bounds[2], 3),
            round(level_bounds[3], 3),
        )
        level_poly = orient(box(*rounded_level_bounds), sign=1.0)
        overall_bounds = _expand_bounds(overall_bounds, rounded_level_bounds)

        level_features.append(
            {
                "type": "Feature",
                "geometry": _round_coords(mapping(level_poly)),
                "properties": {
                    "id": level.level_id,
                    "feature_type": "level",
                    "building_id": building_id,
                    "category": "floor",
                    "name": level.name,
                    "short_name": level.short_name,
                    "ordinal": level.ordinal,
                    "elevation_m": level.elevation_m,
                    "ceiling_height_m": level.ceiling_height_m,
                    "walkable_area": _to_multipolygon_geojson(walkable_cleaned),
                },
            }
        )

    if overall_bounds is None:
        overall_bounds = [0.0, 0.0, 1.0, 1.0]
    bounds_tuple = (
        round(overall_bounds[0], 3),
        round(overall_bounds[1], 3),
        round(overall_bounds[2], 3),
        round(overall_bounds[3], 3),
    )

    venue_poly = orient(box(*bounds_tuple), sign=1.0)
    building_poly = (
        _clean_polygonal_for_export(unary_union(building_geoms))
        if building_geoms
        else venue_poly
    )
    if building_poly.is_empty:
        building_poly = venue_poly

    venue_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": _round_coords(mapping(venue_poly)),
                "properties": {
                    "id": venue_id_slug,
                    "feature_type": "venue",
                    "category": "mall",
                    "name": config.name,
                    "aliases": [],
                },
            }
        ],
    }
    building_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": _round_coords(mapping(building_poly)),
                "properties": {
                    "id": building_id,
                    "feature_type": "building",
                    "venue_id": venue_id_slug,
                    "category": "building",
                    "name": config.name,
                    "aliases": [],
                },
            }
        ],
    }
    level_fc = {"type": "FeatureCollection", "features": level_features}
    unit_fc = {"type": "FeatureCollection", "features": unit_features}
    opening_fc = {"type": "FeatureCollection", "features": opening_features}
    amenity_fc = {"type": "FeatureCollection", "features": amenity_features}

    routing_graph = RoutingGraph(
        schema_version=config.schema_version,
        venue_id=config.venue_id,
        units_of_measure="meters",
        nodes=graph_nodes,
        edges=sorted(graph_edges, key=lambda e: (e.source, e.target, e.kind)),
    )
    manifest = VenueManifest(
        schema_version=config.schema_version,
        venue_id=config.venue_id,
        name=config.name,
        units_of_measure="meters",
        meters_per_pixel=config.meters_per_pixel,
        walking_speed_mps=config.stage4.walking_speed_mps,
        bounds_m=bounds_tuple,
        geo_anchor=config.geo_anchor,
        levels=level_manifest_entries,
        files=dict(BUNDLE_FILENAMES),
    )

    bundle_dir = data_dir / "processed" / config.venue_id
    bundle_dir.mkdir(parents=True, exist_ok=True)

    file_paths: dict[str, Path] = {
        "manifest": bundle_dir / "manifest.json",
        "venue": bundle_dir / BUNDLE_FILENAMES["venue"],
        "building": bundle_dir / BUNDLE_FILENAMES["building"],
        "level": bundle_dir / BUNDLE_FILENAMES["level"],
        "unit": bundle_dir / BUNDLE_FILENAMES["unit"],
        "opening": bundle_dir / BUNDLE_FILENAMES["opening"],
        "amenity": bundle_dir / BUNDLE_FILENAMES["amenity"],
        "routing_graph": bundle_dir / BUNDLE_FILENAMES["routing_graph"],
    }

    _write_json(file_paths["manifest"], manifest.model_dump(mode="json"))
    _write_json(file_paths["venue"], venue_fc)
    _write_json(file_paths["building"], building_fc)
    _write_json(file_paths["level"], level_fc)
    _write_json(file_paths["unit"], unit_fc)
    _write_json(file_paths["opening"], opening_fc)
    _write_json(file_paths["amenity"], amenity_fc)
    _write_json(file_paths["routing_graph"], routing_graph.model_dump(mode="json"))

    total_bytes = sum(path.stat().st_size for path in file_paths.values())
    bundle_size_kb = round(total_bytes / 1024.0, 1)

    metrics = _aggregate_metrics(
        config,
        level_stage3,
        level_stage4,
        bundle_size_kb=bundle_size_kb,
        connected_unit_count=len(connected_unit_keys),
        total_active_units=total_active_units,
        stage1_metrics_by_level=stage1_metrics_by_level,
        stage2_metrics_by_level=stage2_metrics_by_level,
    )
    metrics_path = bundle_dir / "metrics.json"
    _write_json(metrics_path, metrics)
    file_paths["metrics"] = metrics_path

    for msg in warnings:
        logger.warning(msg)

    return Stage5Output(
        venue_id=config.venue_id,
        bundle_dir=bundle_dir,
        files=file_paths,
        bundle_size_kb=bundle_size_kb,
        metrics=metrics,
        unit_count=len(unit_features),
        opening_count=len(opening_features),
        amenity_count=len(amenity_features),
        graph_node_count=len(graph_nodes),
        graph_edge_count=len(graph_edges),
        warnings=warnings,
    )


def run_stage5(
    venue: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
    render_debug: bool = True,
) -> Stage5Output:
    """Run Stage 5 export from persisted Stage 1–4 interim outputs and emit ``05_routing_validation.png``."""
    from maplift.adapters import load_image_bgr
    from maplift.debug import render_stage5_debug
    from maplift.validate import validate_venue_bundle

    config = load_venue_config(venue, data_dir=data_dir)
    level_stage3: dict[str, Stage3Output] = {}
    level_stage4: dict[str, Stage4Output] = {}
    s1_metrics: dict[str, dict[str, int | float]] = {}
    s2_metrics: dict[str, dict[str, int | float]] = {}

    for level in config.levels:
        level_stage3[level.level_id] = load_stage3_interim(
            config.venue_id, level.level_id, data_dir=data_dir
        )
        level_stage4[level.level_id] = load_stage4_interim(
            config.venue_id, level.level_id, data_dir=data_dir
        )
        m1 = _load_optional_interim_metrics(
            config.venue_id, level.level_id, "stage1_meta.json", data_dir=data_dir
        )
        if m1 is not None:
            s1_metrics[level.level_id] = m1
        m2 = _load_optional_interim_metrics(
            config.venue_id, level.level_id, "stage2.json", data_dir=data_dir
        )
        if m2 is not None:
            s2_metrics[level.level_id] = m2

    output = export_venue_bundle(
        config,
        level_stage3,
        level_stage4,
        data_dir=data_dir,
        stage1_metrics_by_level=s1_metrics,
        stage2_metrics_by_level=s2_metrics,
    )

    if render_debug:
        report = validate_venue_bundle(output.bundle_dir)
        multi_level = len(config.levels) > 1
        for level in config.levels:
            image_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
            render_stage5_debug(
                output.bundle_dir,
                image_bgr,
                level_id=level.level_id,
                data_dir=data_dir,
                multi_level=multi_level,
                validation_report=report,
            )

    return output
