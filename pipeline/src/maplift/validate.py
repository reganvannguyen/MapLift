"""Spatial bundle validator enforcing all invariants in docs/schema.md §4."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import networkx as nx
from pydantic import ValidationError
from shapely.errors import ShapelyError
from shapely.geometry import shape

from maplift.config import DEFAULT_DATA_DIR
from maplift.models import RoutingGraph, VenueManifest

_BOUNDS_TOL_M = 0.02
_REQUIRED_FILE_KEYS = (
    "venue",
    "building",
    "level",
    "unit",
    "opening",
    "amenity",
    "routing_graph",
)


@dataclass(slots=True)
class ValidationReport:
    """Structured validation result returned by ``validate_venue_bundle``."""

    venue_id: str
    bundle_dir: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: dict[str, int | float] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def _coords_all_finite(coords: Any) -> bool:
    if isinstance(coords, (int, float)):
        return math.isfinite(float(coords))
    if isinstance(coords, (list, tuple)):
        return all(_coords_all_finite(item) for item in coords)
    return False


def _load_json_file(path: Path, label: str, errors: list[str]) -> dict[str, Any] | None:
    if not path.is_file():
        errors.append(f"Missing required bundle file '{label}': {path}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"Failed to parse JSON in '{label}' ({path}): {exc}")
        return None
    if not isinstance(data, dict):
        errors.append(f"Expected JSON object at root of '{label}' ({path})")
        return None
    return data


def _validate_polygon_geometry(
    geom_dict: Any,
    *,
    label: str,
    bounds: tuple[float, float, float, float] | None,
    errors: list[str],
    allow_empty: bool = False,
) -> bool:
    if not isinstance(geom_dict, dict):
        errors.append(f"{label}: geometry must be a GeoJSON object")
        return False
    gtype = geom_dict.get("type")
    if gtype not in ("Polygon", "MultiPolygon"):
        errors.append(f"{label}: expected Polygon or MultiPolygon, got {gtype!r}")
        return False
    coords = geom_dict.get("coordinates")
    if not _coords_all_finite(coords):
        errors.append(f"{label}: geometry contains non-finite coordinates")
        return False
    try:
        geom = shape(geom_dict)
    except (ValueError, TypeError, ShapelyError) as exc:
        errors.append(f"{label}: failed to construct Shapely geometry ({exc})")
        return False
    if geom.is_empty:
        if allow_empty:
            return True
        errors.append(f"{label}: geometry is empty")
        return False
    if not geom.is_valid:
        errors.append(f"{label}: geometry is invalid (fails Shapely is_valid)")
        return False
    if float(geom.area) <= 0.0:
        errors.append(f"{label}: polygonal geometry must have area > 0")
        return False
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        gx0, gy0, gx1, gy1 = geom.bounds
        if (
            gx0 < bx0 - _BOUNDS_TOL_M
            or gy0 < by0 - _BOUNDS_TOL_M
            or gx1 > bx1 + _BOUNDS_TOL_M
            or gy1 > by1 + _BOUNDS_TOL_M
        ):
            errors.append(
                f"{label}: geometry bounds {[round(gx0, 3), round(gy0, 3), round(gx1, 3), round(gy1, 3)]} "
                f"exceed manifest bounds_m {list(bounds)}"
            )
            return False
    return True


def _validate_point_geometry(
    geom_dict: Any,
    *,
    label: str,
    bounds: tuple[float, float, float, float] | None,
    errors: list[str],
) -> bool:
    if not isinstance(geom_dict, dict) or geom_dict.get("type") != "Point":
        errors.append(f"{label}: expected Point geometry")
        return False
    coords = geom_dict.get("coordinates")
    if (
        not isinstance(coords, (list, tuple))
        or len(coords) < 2
        or not _coords_all_finite(coords[:2])
    ):
        errors.append(f"{label}: point geometry must have finite [x, y] coordinates")
        return False
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        px, py = float(coords[0]), float(coords[1])
        if (
            px < bx0 - _BOUNDS_TOL_M
            or py < by0 - _BOUNDS_TOL_M
            or px > bx1 + _BOUNDS_TOL_M
            or py > by1 + _BOUNDS_TOL_M
        ):
            errors.append(
                f"{label}: point [{round(px, 3)}, {round(py, 3)}] lies outside "
                f"manifest bounds_m {list(bounds)}"
            )
            return False
    return True


def validate_venue_bundle(
    venue: str | Path,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> ValidationReport:
    """Validate a processed static bundle directory against docs/schema.md §4."""
    if isinstance(venue, Path):
        bundle_dir = venue
        venue_label = bundle_dir.name
    else:
        candidate = Path(venue)
        if candidate.is_dir():
            bundle_dir = candidate
            venue_label = bundle_dir.name
        else:
            bundle_dir = data_dir / "processed" / venue
            venue_label = venue

    report = ValidationReport(venue_id=venue_label, bundle_dir=bundle_dir)
    if not bundle_dir.is_dir():
        report.errors.append(f"Processed bundle directory not found: {bundle_dir}")
        report.summary = {"errors": len(report.errors), "warnings": len(report.warnings)}
        return report

    # 1. Manifest, positive scale, and bounds.
    manifest_raw = _load_json_file(bundle_dir / "manifest.json", "manifest.json", report.errors)
    if manifest_raw is None:
        report.summary = {"errors": len(report.errors), "warnings": len(report.warnings)}
        return report

    manifest_bounds: tuple[float, float, float, float] | None = None
    mpp = manifest_raw.get("meters_per_pixel")
    if not isinstance(mpp, (int, float)) or not math.isfinite(float(mpp)) or float(mpp) <= 0.0:
        report.errors.append(f"manifest.json: meters_per_pixel must be > 0, got {mpp!r}")

    raw_bounds = manifest_raw.get("bounds_m")
    if (
        isinstance(raw_bounds, list)
        and len(raw_bounds) == 4
        and _coords_all_finite(raw_bounds)
    ):
        bx0, by0, bx1, by1 = (float(v) for v in raw_bounds)
        if bx1 <= bx0 or by1 <= by0:
            report.errors.append(
                f"manifest.json: bounds_m must satisfy max > min, got {raw_bounds!r}"
            )
        else:
            manifest_bounds = (bx0, by0, bx1, by1)
    else:
        report.errors.append(
            f"manifest.json: bounds_m must be 4 finite numbers, got {raw_bounds!r}"
        )

    manifest_obj: VenueManifest | None = None
    try:
        manifest_obj = VenueManifest.model_validate(manifest_raw)
        report.venue_id = manifest_obj.venue_id
    except ValidationError as exc:
        report.errors.append(f"manifest.json: schema validation failed: {exc}")

    files_map = manifest_raw.get("files") if isinstance(manifest_raw.get("files"), dict) else {}
    loaded: dict[str, dict[str, Any]] = {}
    for key in _REQUIRED_FILE_KEYS:
        rel_name = files_map.get(key)
        if not isinstance(rel_name, str) or not rel_name:
            report.errors.append(f"manifest.json: missing files.{key!r} entry")
            continue
        parsed = _load_json_file(bundle_dir / rel_name, rel_name, report.errors)
        if parsed is not None:
            loaded[key] = parsed

    if len(loaded) < len(_REQUIRED_FILE_KEYS):
        report.summary = {"errors": len(report.errors), "warnings": len(report.warnings)}
        return report

    # 2 & 3. Unique IDs, valid geometries, bounds containment, and cross-file references.
    seen_feature_ids: dict[str, str] = {}
    venue_ids: set[str] = set()
    building_ids: set[str] = set()
    level_ids: set[str] = set()
    unit_ids: set[str] = set()
    opening_ids: set[str] = set()
    amenity_ids: set[str] = set()

    def _register_feature_id(fid: Any, source_name: str, target_set: set[str]) -> str | None:
        if not isinstance(fid, str) or not fid:
            report.errors.append(f"{source_name}: feature missing non-empty string 'id'")
            return None
        if fid in seen_feature_ids:
            report.errors.append(
                f"Duplicate feature id {fid!r} in {source_name} "
                f"(already defined in {seen_feature_ids[fid]})"
            )
            return None
        seen_feature_ids[fid] = source_name
        target_set.add(fid)
        return fid

    def _get_features(key: str) -> list[dict[str, Any]]:
        fc = loaded[key]
        if fc.get("type") != "FeatureCollection" or not isinstance(fc.get("features"), list):
            report.errors.append(f"{key}.geojson: expected GeoJSON FeatureCollection")
            return []
        return fc["features"]

    # Venue
    for idx, feat in enumerate(_get_features("venue")):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "venue.geojson", venue_ids)
        _validate_polygon_geometry(
            feat.get("geometry"),
            label=f"venue[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )

    # Building
    building_features = _get_features("building")
    for idx, feat in enumerate(building_features):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "building.geojson", building_ids)
        vid = props.get("venue_id")
        if vid not in venue_ids:
            report.errors.append(
                f"building[{fid or idx}]: venue_id {vid!r} not found in venue.geojson"
            )
        _validate_polygon_geometry(
            feat.get("geometry"),
            label=f"building[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )

    # Level
    level_features = _get_features("level")
    for idx, feat in enumerate(level_features):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "level.geojson", level_ids)
        bid = props.get("building_id")
        if bid not in building_ids:
            report.errors.append(
                f"level[{fid or idx}]: building_id {bid!r} not found in building.geojson"
            )
        _validate_polygon_geometry(
            feat.get("geometry"),
            label=f"level[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )
        walkable = props.get("walkable_area")
        if not isinstance(walkable, dict) or walkable.get("type") != "MultiPolygon":
            report.errors.append(
                f"level[{fid or idx}]: walkable_area must be a GeoJSON MultiPolygon"
            )
        else:
            _validate_polygon_geometry(
                walkable,
                label=f"level[{fid or idx}].walkable_area",
                bounds=manifest_bounds,
                errors=report.errors,
                allow_empty=True,
            )
            if not walkable.get("coordinates"):
                report.warnings.append(f"level[{fid or idx}]: walkable_area is empty")

    if manifest_obj is not None:
        manifest_level_ids = {lv.id for lv in manifest_obj.levels}
        if manifest_level_ids != level_ids:
            report.errors.append(
                f"manifest.json levels {sorted(manifest_level_ids)} do not match "
                f"level.geojson IDs {sorted(level_ids)}"
            )

    # Routing graph (check raw JSON before Pydantic so corrupted entries produce clear errors).
    graph_raw = loaded["routing_graph"]
    raw_nodes = graph_raw.get("nodes") if isinstance(graph_raw.get("nodes"), list) else []
    raw_edges = graph_raw.get("edges") if isinstance(graph_raw.get("edges"), list) else []

    node_ids: set[str] = set()
    node_kinds: dict[str, str] = {}
    node_refs: list[tuple[str, str, str]] = []
    for idx, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            report.errors.append(f"routing_graph.nodes[{idx}]: expected object")
            continue
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            report.errors.append(f"routing_graph.nodes[{idx}]: missing non-empty string 'id'")
            continue
        if nid in node_ids:
            report.errors.append(f"Duplicate routing_graph node id {nid!r}")
            continue
        node_ids.add(nid)
        nkind = str(node.get("kind", ""))
        node_kinds[nid] = nkind

        lvl_id = node.get("level_id")
        if lvl_id not in level_ids:
            report.errors.append(
                f"routing_graph node {nid!r}: level_id {lvl_id!r} not found in level.geojson"
            )

        nx_x = node.get("x")
        nx_y = node.get("y")
        if not _coords_all_finite([nx_x, nx_y]):
            report.errors.append(f"routing_graph node {nid!r}: non-finite coordinates")
        elif manifest_bounds is not None:
            bx0, by0, bx1, by1 = manifest_bounds
            fx, fy = float(nx_x), float(nx_y)
            if (
                fx < bx0 - _BOUNDS_TOL_M
                or fy < by0 - _BOUNDS_TOL_M
                or fx > bx1 + _BOUNDS_TOL_M
                or fy > by1 + _BOUNDS_TOL_M
            ):
                report.errors.append(
                    f"routing_graph node {nid!r} at [{fx}, {fy}] exceeds "
                    f"manifest bounds_m {list(manifest_bounds)}"
                )

        ref_id = node.get("ref_id")
        if isinstance(ref_id, str) and ref_id:
            node_refs.append((nid, nkind, ref_id))

    # Check 5: Non-negative edge weights + edge endpoints.
    nx_graph = nx.Graph()
    for nid in node_ids:
        nx_graph.add_node(nid)

    for idx, edge in enumerate(raw_edges):
        if not isinstance(edge, dict):
            report.errors.append(f"routing_graph.edges[{idx}]: expected object")
            continue
        src = edge.get("source")
        dst = edge.get("target")
        weight = edge.get("weight_m")
        if src not in node_ids:
            report.errors.append(
                f"routing_graph.edges[{idx}]: source {src!r} not found in nodes"
            )
        if dst not in node_ids:
            report.errors.append(
                f"routing_graph.edges[{idx}]: target {dst!r} not found in nodes"
            )
        if src == dst and src is not None:
            report.errors.append(f"routing_graph.edges[{idx}]: self-loop on node {src!r}")
        if (
            not isinstance(weight, (int, float))
            or not math.isfinite(float(weight))
        ):
            report.errors.append(
                f"routing_graph.edges[{idx}]: weight_m must be finite number, got {weight!r}"
            )
        elif float(weight) < 0.0:
            report.errors.append(
                f"routing_graph.edges[{idx}] ({src}->{dst}): negative weight_m={weight}"
            )
        if src in node_ids and dst in node_ids and src != dst:
            nx_graph.add_edge(src, dst)

    try:
        RoutingGraph.model_validate(graph_raw)
    except ValidationError as exc:
        report.errors.append(f"routing_graph.json: schema validation failed: {exc}")

    # Units (register IDs first so parent_unit_id checks work regardless of order).
    unit_features = _get_features("unit")
    unit_parents: list[tuple[str, str]] = []
    for idx, feat in enumerate(unit_features):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "unit.geojson", unit_ids)
        lvl_id = props.get("level_id")
        if lvl_id not in level_ids:
            report.errors.append(
                f"unit[{fid or idx}]: level_id {lvl_id!r} not found in level.geojson"
            )
        parent_id = props.get("parent_unit_id")
        if fid is not None and parent_id is not None:
            unit_parents.append((fid, str(parent_id)))
        _validate_polygon_geometry(
            feat.get("geometry"),
            label=f"unit[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )

    for uid, pid in unit_parents:
        if pid == uid:
            report.errors.append(f"unit[{uid}]: parent_unit_id cannot reference itself")
        elif pid not in unit_ids:
            report.errors.append(
                f"unit[{uid}]: parent_unit_id {pid!r} not found in unit.geojson"
            )

    # Openings
    opening_features = _get_features("opening")
    units_with_openings: set[str] = set()
    for idx, feat in enumerate(opening_features):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "opening.geojson", opening_ids)
        lvl_id = props.get("level_id")
        if lvl_id not in level_ids:
            report.errors.append(
                f"opening[{fid or idx}]: level_id {lvl_id!r} not found in level.geojson"
            )
        uid = props.get("unit_id")
        if uid is not None:
            if uid not in unit_ids:
                report.errors.append(
                    f"opening[{fid or idx}]: unit_id {uid!r} not found in unit.geojson"
                )
            else:
                units_with_openings.add(uid)
        gnid = props.get("graph_node_id")
        if not isinstance(gnid, str) or not gnid or gnid not in node_ids:
            report.errors.append(
                f"opening[{fid or idx}]: graph_node_id {gnid!r} not found in routing_graph.json"
            )
        _validate_point_geometry(
            feat.get("geometry"),
            label=f"opening[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )

    # Amenities
    amenity_features = _get_features("amenity")
    for idx, feat in enumerate(amenity_features):
        props = feat.get("properties") or {}
        fid = _register_feature_id(props.get("id"), "amenity.geojson", amenity_ids)
        lvl_id = props.get("level_id")
        if lvl_id not in level_ids:
            report.errors.append(
                f"amenity[{fid or idx}]: level_id {lvl_id!r} not found in level.geojson"
            )
        gnid = props.get("graph_node_id")
        if not isinstance(gnid, str) or not gnid or gnid not in node_ids:
            report.errors.append(
                f"amenity[{fid or idx}]: graph_node_id {gnid!r} not found in routing_graph.json"
            )
        _validate_point_geometry(
            feat.get("geometry"),
            label=f"amenity[{fid or idx}]",
            bounds=manifest_bounds,
            errors=report.errors,
        )

    # Validate node ref_id cross-file links.
    for nid, nkind, ref_id in node_refs:
        if nkind in ("opening", "entrance") and ref_id not in opening_ids:
            report.errors.append(
                f"routing_graph node {nid!r} ({nkind}): ref_id {ref_id!r} "
                "not found in opening.geojson"
            )
        elif nkind == "amenity" and ref_id not in amenity_ids:
            report.errors.append(
                f"routing_graph node {nid!r} (amenity): ref_id {ref_id!r} "
                "not found in amenity.geojson"
            )

    # Check 4: Graph reachability.
    if nx_graph.number_of_nodes() > 0:
        primary_nodes = max(nx.connected_components(nx_graph), key=len)
        for nid in sorted(node_ids):
            nkind = node_kinds.get(nid, "")
            if nkind in ("opening", "entrance", "amenity") and nid not in primary_nodes:
                report.errors.append(
                    f"Disconnected {nkind} node {nid!r} is outside the primary "
                    "connected component of routing_graph.json"
                )

    exterior_only_units = sorted(unit_ids - units_with_openings)
    for uid in exterior_only_units:
        report.warnings.append(
            f"Unit '{uid}' has no indoor opening in opening.geojson (exterior-only)"
        )

    report.summary = {
        "levels": len(level_ids),
        "units": len(unit_ids),
        "openings": len(opening_ids),
        "amenities": len(amenity_ids),
        "graph_nodes": len(node_ids),
        "graph_edges": len(raw_edges),
        "exterior_only_units": len(exterior_only_units),
        "errors": len(report.errors),
        "warnings": len(report.warnings),
    }
    return report
