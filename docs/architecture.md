# MapLift Architecture

This document defines the system boundaries, core interfaces, future expansion hooks, and architectural decision records (ADRs) for **MapLift**.

---

## 1. Two-Part Build-Time vs. Runtime Design

MapLift intentionally separates heavy computer vision computation from end-user web rendering:

- **Build Time (Local Computer — `pipeline/`):** Runs OpenCV, `scikit-image`, Shapely, `sknw`, NetworkX, and local ONNX OCR (`rapidocr-onnxruntime`) to compile raw 2D floorplans into verified, lightweight static spatial bundles. Intermediate arrays and debug overlay PNGs stay local (`data/interim/`, `data/debug/`).
- **Runtime (Static Browser App — `viewer/`):** Loads only `data/processed/<venue>/` (`manifest.json`, IMDF-inspired GeoJSON files, and `routing_graph.json`). All search, A* pathfinding, turn-by-turn generation, and 3D rendering happen client-side—zero paid backend, zero live CV inference costs, free static hosting.

---

## 2. Monorepo Boundaries & Data Flow

```mermaid
flowchart TD
    subgraph Inputs["Inputs (Git-tracked)"]
        Raw["data/raw/orchard_park.png"]
        Config["data/configs/<venue>/config.yaml"]
        Overrides["data/configs/<venue>/overrides.yaml"]
    end

    subgraph Pipeline["pipeline/ (Python 3.12 + uv)"]
        S1["Stage 1: Stage1Adapter"]
        S2["Stage 2: Raster-to-Vector Polygonizer"]
        S3["Stage 3: OCREngine + Spatial Override Merge"]
        Review["Local HITL Browser Review UI"]
        S4["Stage 4: Skeletonization & Routing Graph"]
        S5["Stage 5: Exporter & Validator"]
        Debug["data/debug/<venue>/01..05.png"]
    end

    subgraph Outputs["Static Bundle (Git-tracked)"]
        Manifest["manifest.json"]
        Geo["venue / building / level / unit / opening / amenity .geojson"]
        Graph["routing_graph.json"]
    end

    subgraph Viewer["viewer/ (React + Vite + R3F + Tailwind)"]
        Loader["Bundle Loader & Validator"]
        Scene["Architectural 3D Scene (Translucent Walls + Edges)"]
        Router["Client-Side A* & Turn-by-Turn Engine"]
        HUD["Mobile Bottom Sheet / Desktop Sidebar"]
    end

    Raw --> S1
    Config --> S1
    S1 --> S2
    S1 --> Debug
    S2 --> S3
    S2 --> Debug
    Overrides --> S3
    S3 --> Review
    Review -. "Saves spatial overrides" .-> Overrides
    S3 --> S4
    S3 --> Debug
    S4 --> S5
    S4 --> Debug
    S5 --> Manifest
    S5 --> Geo
    S5 --> Graph
    S5 --> Debug
    Manifest --> Loader
    Geo --> Loader
    Graph --> Loader
    Loader --> Scene
    Loader --> Router
    Router --> Scene
    Router --> HUD
    Scene --> HUD
```

---

## 3. Core Pipeline Interfaces

### 3.1 Swappable Stage 1 Extractor (`Stage1Adapter`)

Stage 1 is the **only** stage allowed to know about map-specific visual styles (mall directory fills vs. monochrome campus blueprints). It emits **separated unit instances** so Stages 2–5 remain 100% map-style agnostic.

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
import numpy as np

UnitKind = Literal["inline", "anchor", "kiosk", "room"]

@dataclass(slots=True)
class UnitInstanceMeta:
    instance_id: int
    kind: UnitKind
    area_px: int
    parent_instance_id: int | None = None  # e.g., inset unit inside an anchor

@dataclass(slots=True)
class MarkerCandidate:
    x_px: float
    y_px: float
    kind: Literal["entrance", "restroom", "food_court", "info", "atm", "stairs", "elevator", "unknown"]
    confidence: float
    label_hint: str | None = None

@dataclass(slots=True)
class Stage1Output:
    source_image_shape: tuple[int, int]             # (height, width)
    unit_instances: np.ndarray                      # int32 HxW label map; 0 = background/non-unit
    unit_metadata: dict[int, UnitInstanceMeta]      # keyed by instance_id (> 0)
    corridor_mask: np.ndarray                       # uint8 HxW binary mask (0 or 255)
    entrances: list[MarkerCandidate] = field(default_factory=list)
    pois: list[MarkerCandidate] = field(default_factory=list)
    debug_layers: dict[str, np.ndarray] = field(default_factory=dict)

class Stage1Adapter(ABC):
    """Map-style-specific raster extractor. All downstream stages consume Stage1Output."""

    name: str

    @abstractmethod
    def extract(self, image_bgr: np.ndarray, config: "VenueConfig", level_id: str) -> Stage1Output:
        """Segment separated unit instances, walkable corridors, and marker candidates."""
```

- **V1 implementation:** `ColoredDirectoryAdapter` (for flat color-coded directory maps like Orchard Park Mall).
- **Phase 2 planned implementation:** `EvacuationBlueprintAdapter` (for photographed monochrome campus fire-escape maps).

### 3.2 Swappable Local OCR (`OCREngine`)

Stage 3 consumes text detections through a minimal protocol so the OCR backend can be swapped without touching rotation scoring, confidence gating, or HITL merging.

```python
from dataclasses import dataclass
from typing import Protocol
import numpy as np

@dataclass(slots=True)
class OCRCandidate:
    text: str
    confidence: float
    bbox_px: tuple[int, int, int, int]  # (x1, y1, x2, y2) in crop coordinates

class OCREngine(Protocol):
    name: str

    def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
        """Run local text detection and recognition on a cropped image."""
```

- **V1 default:** `RapidOCREngine` powered by `rapidocr-onnxruntime` (PaddleOCR PP-OCRv4 models over ONNX Runtime).
- **Optional future backends:** Native `paddleocr`, `easyocr`, or a specialized signage model.

---

## 4. Viewer Architecture Overview (`viewer/`)

The frontend is organized into clean, decoupled modules:

- **Bundle Loader (`src/hooks/` & `src/types/`):** Fetches `manifest.json`, GeoJSON feature collections, and `routing_graph.json` for the active `?venue=<slug>` query parameter.
- **Architectural 3D Scene (`src/scene/`):** Converts local metric `[x, y]` GeoJSON polygons into extruded Three.js geometries (`ExtrudeGeometry`) rendered with translucent light architectural materials and crisp dark `EdgesGeometry` line outlines.
- **Routing & Directions Engine (`src/routing/`):** Runs client-side A* over `routing_graph.json`, builds smoothed 3D route curves, computes distance and walking time, and emits geometric landmark-aware turn-by-turn steps (using turn angles + nearest labeled unit polygon).
- **Responsive HUD (`src/components/`):** Mobile-first layout with a floating search bar and collapsible bottom sheet; desktop layout promotes controls into a clean left sidebar. Supports `?embed=1` mode for clean iframe embedding.

---

## 5. Phase 2 (UBCO Multi-Floor) & Future AR Hooks

V1 ships **Orchard Park Mall (single floor)** only, but the following design hooks are built in from day one so future phases extend rather than rewrite the architecture:

| Hook | Built in V1 | Unlocked in Phase 2 / Future AR |
| :--- | :--- | :--- |
| **`Stage1Adapter` contract** | Instance-aware `Stage1Output` driven by `config.yaml` | Drop in `EvacuationBlueprintAdapter` without modifying Stages 2–5 |
| **Level hierarchy** | Every unit, opening, amenity, and graph node carries `level_id` and integer `ordinal` (`0` = ground); `level.geojson` carries `elevation_m` | Multi-floor campus buildings stack cleanly in 3D with floor switching and exploded view |
| **Vertical connectors** | Routing nodes define `kind` (`stairs`, `elevator`) and edges define `accessible: boolean` | Cross-floor A* pathfinding and step-free accessible routing mode |
| **Cross-floor alignment** | `config.yaml` supports per-level metadata and optional `alignment_anchors` placeholder | Register different-scale floor posters via homography on shared stairwells/elevators |
| **Metric frame + `geo_anchor`** | `1 unit = 1 meter` local Cartesian coordinates + optional `geo_anchor` (`lat`, `lon`, `bearing_deg`) | Real-world distance/walk times, GPS fallback, WebXR placement, and AR overlay alignment |
| **Three.js / R3F stack** | Direct Three.js scene graph | Reuse geometries, materials, and routing curves inside future WebXR or camera-assisted storefront/plaque localization |

---

## 6. Architectural Decision Records (ADRs)

> For a quick, scannable study sheet (and ongoing log of CV/viewer trade-offs made during implementation), see [DECISIONS.md](DECISIONS.md).

### ADR-001: Pragmatic IMDF-Inspired GeoJSON in Local Meters vs. Strict WGS84 IMDF
- **Decision:** Model our spatial files after Apple's IMDF hierarchy (`venue`, `building`, `level`, `unit`, `opening`, `amenity`) plus `routing_graph.json`, but store coordinates in **local meters** (`1 unit = 1 meter`) with an optional `geo_anchor` (`lat`, `lon`, `bearing_deg`) instead of enforcing strict WGS84 georeferencing and full Apple IMDF boilerplate (like mandatory `address.geojson` and strict enum registries).
- **Rationale:** Local meters make 3D extrusion math, polygon tolerances, skeleton pruning, and walking-time calculations exact and trivial—without forcing manual lat/lon georeferencing before V1 works—while preserving a clean upgrade path to WGS84/AR later.

### ADR-002: Instance-Aware Stage 1 Output + Per-Map `config.yaml`
- **Decision:** Stage 1 emits an `int32` instance label map (plus per-instance metadata), binary `corridor_mask`, and entrance/POI candidates, guided by a small per-map `config.yaml` (including optional manual `seal_lines`).
- **Rationale:** In `orchard_park.png`, neighboring stores share ~1px borders and would fuse into a single blob under a plain binary `units` mask. Instance separation at Stage 1 also matches how monochrome Phase 2 blueprints separate rooms by wall lines. A lightweight `seal_lines` escape hatch prevents fragile overfitting on tricky exterior cutouts.

### ADR-003: `rapidocr-onnxruntime` (PP-OCRv4) Behind Swappable `OCREngine`
- **Decision:** Use `uv` with Python `3.12` and default to `rapidocr-onnxruntime` (PaddleOCR PP-OCRv4 weights over ONNX Runtime) behind the `OCREngine` protocol.
- **Rationale:** Runs identical PaddleOCR models locally with fast CPU performance and clean Apple Silicon (`arm64`) installation, avoiding `paddlepaddle` native dependency friction while preserving full swap flexibility.

### ADR-004: Spatial-Keyed `overrides.yaml` + Local Browser HITL Review UI
- **Decision:** Store manual fixes in `overrides.yaml` keyed by `[x_px, y_px]` spatial anchors (point-in-polygon lookup) and edit them through a lightweight local browser review UI supporting **label, category, ignore, and merge** operations (no raw polygon vertex editor in V1).
- **Rationale:** Re-running Stages 1–2 changes auto-generated integer instance IDs. Spatial anchors keep manual work completely resilient to CV tuning iterations, while skipping custom vertex editing keeps V1 scope crisp.

### ADR-005: Geometric Landmark-Aware Turn-by-Turn Instructions
- **Decision:** Generate turn-by-turn directions deterministically in the browser from A* path geometry (turn angle deltas) and nearest labeled unit polygons.
- **Rationale:** Delivers immediately useful directions (*"Turn right near Lululemon • 35 m"*) with zero LLM or cloud API dependency.

### ADR-006: React + TypeScript + Vite + R3F/Drei + Tailwind vs. MapLibre GL JS
- **Decision:** Build the viewer with React, TypeScript, Vite, Three.js (`@react-three/fiber` + `@react-three/drei`), and Tailwind CSS.
- **Rationale:** Full shader/material control for translucent architectural walls with crisp dark `EdgesGeometry` borders, straightforward stacked/exploded multi-floor views in Phase 2, natural WebXR/AR alignment later, easy free static builds, and iframe embeddability.
