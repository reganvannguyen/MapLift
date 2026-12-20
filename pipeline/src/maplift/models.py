"""Shared core data models used across MapLift pipeline stages.

These types mirror the contracts defined in ``docs/architecture.md`` and ``docs/schema.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

UnitKind = Literal["inline", "anchor", "kiosk", "room"]
MarkerKind = Literal[
    "entrance",
    "restroom",
    "food_court",
    "info",
    "atm",
    "stairs",
    "elevator",
    "unknown",
]
ReviewStatus = Literal["confident", "needs_review", "missing", "verified"]
LabelSource = Literal["ocr", "nearby_label", "manual_override", "unlabeled"]
GraphNodeKind = Literal["corridor", "opening", "entrance", "amenity", "vertical_connector"]
ConnectorType = Literal["stairs", "elevator", "escalator"]
GraphEdgeKind = Literal["corridor", "door_connector", "vertical_transition"]


@dataclass(slots=True)
class UnitInstanceMeta:
    """Metadata for a single separated unit instance emitted by Stage 1."""

    instance_id: int
    kind: UnitKind
    area_px: int
    parent_instance_id: int | None = None


@dataclass(slots=True)
class MarkerCandidate:
    """Candidate entrance or indoor amenity icon location in raw image pixel coordinates."""

    x_px: float
    y_px: float
    kind: MarkerKind
    confidence: float
    label_hint: str | None = None


@dataclass(slots=True)
class Stage1Output:
    """Map-style-agnostic output contract returned by every Stage1Adapter."""

    source_image_shape: tuple[int, int]  # (height, width)
    unit_instances: np.ndarray  # int32 HxW label map; 0 = background / non-unit
    unit_metadata: dict[int, UnitInstanceMeta]
    corridor_mask: np.ndarray  # uint8 HxW binary mask (0 or 255)
    entrances: list[MarkerCandidate] = field(default_factory=list)
    pois: list[MarkerCandidate] = field(default_factory=list)
    debug_layers: dict[str, np.ndarray] = field(default_factory=dict)


@dataclass(slots=True)
class OCRCandidate:
    """Single text detection returned by an OCREngine backend."""

    text: str
    confidence: float
    bbox_px: tuple[int, int, int, int]  # (x1, y1, x2, y2) in crop coordinates


class GeoAnchor(BaseModel):
    """Optional real-world WGS84 reference frame for future GPS / WebXR / AR alignment."""

    lat: float
    lon: float
    bearing_deg: float = 0.0


class LevelManifestEntry(BaseModel):
    """Summary metadata for a single floor level inside manifest.json."""

    id: str
    name: str
    short_name: str
    ordinal: int
    elevation_m: float
    ceiling_height_m: float = Field(gt=0)


class GraphNode(BaseModel):
    """Navigable node inside routing_graph.json (local meters)."""

    id: str
    level_id: str
    ordinal: int
    x: float
    y: float
    kind: GraphNodeKind
    connector_type: ConnectorType | None = None
    ref_id: str | None = None


class GraphEdge(BaseModel):
    """Weighted edge connecting two routing graph nodes."""

    source: str
    target: str
    weight_m: float = Field(ge=0)
    kind: GraphEdgeKind
    accessible: bool = True


class RoutingGraph(BaseModel):
    """Pre-computed navigation graph consumed by client-side A* in the web viewer."""

    schema_version: str = "1.0.0"
    venue_id: str
    units_of_measure: Literal["meters"] = "meters"
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


class VenueManifest(BaseModel):
    """Entry-point metadata file (manifest.json) for a processed static venue bundle."""

    schema_version: str = "1.0.0"
    venue_id: str
    name: str
    units_of_measure: Literal["meters"] = "meters"
    meters_per_pixel: float = Field(gt=0)
    walking_speed_mps: float = Field(gt=0, default=1.35)
    bounds_m: tuple[float, float, float, float]
    geo_anchor: GeoAnchor | None = None
    levels: list[LevelManifestEntry] = Field(default_factory=list)
    files: dict[str, str] = Field(default_factory=dict)
