# MapLift Spatial Data Schema

This document specifies all input configuration files, human-in-the-loop override files, and static exported spatial bundle formats (schema version `1.0.0`).

MapLift uses a **pragmatic IMDF-inspired GeoJSON hierarchy** (`venue`, `building`, `level`, `unit`, `opening`, `amenity`) paired with `routing_graph.json`, expressed in **local meters** (`1 unit = 1 meter`, right-handed `+X` right / `+Y` up) with an optional `geo_anchor` for future WGS84 / AR alignment.

---

## 1. Input Configuration: `data/configs/<venue>/config.yaml`

Per-map parameters passed to the pipeline. Keeps Stage 1 and Stage 2 tunable without editing Python source code.

```yaml
schema_version: "1.0.0"
venue_id: "orchard-park"
name: "Orchard Park Mall"
adapter: "colored_directory"          # Registered Stage1Adapter name

# Pixel-to-meter calibration (1 unit in exported GeoJSON = 1 meter)
meters_per_pixel: 0.35

# Optional real-world reference frame for future GPS / WebXR / AR alignment
geo_anchor:
  lat: 49.8806
  lon: -119.4437
  bearing_deg: 0.0                    # Clockwise rotation of +Y from true North

levels:
  - level_id: "orchard-park-l1"
    name: "Main Floor"
    short_name: "L1"
    ordinal: 0                        # 0 = ground; negative = basement; positive = upper
    elevation_m: 0.0
    ceiling_height_m: 4.5
    image: "data/raw/orchard_park.png"
    alignment_anchors: []             # Phase 2: shared stairwell/elevator pixel coords

stage1:
  palette_clusters: 6
  min_unit_area_px: 120
  entrance_gap_max_px: 52             # Bridges ~20-45px doors; avoids ~140px parking cutout
  # Optional escape hatch to close unusually wide exterior openings:
  # Each entry is [[x1_px, y1_px], [x2_px, y2_px]]
  seal_lines: []

stage2:
  simplify_epsilon_px: 1.5
  angle_snap_axes_deg: [0, 45, 90, 135]
  angle_snap_tolerance_deg: 6.0
  min_polygon_area_m2: 2.0

stage3:
  ocr_engine: "rapidocr"
  min_crop_scale: 3.0
  ocr_crop_pad_px: 4
  confident_threshold: 0.80
  review_threshold: 0.45

stage4:
  min_spur_length_m: 2.5
  max_door_snap_dist_m: 8.0
  walking_speed_mps: 1.35
```

---

## 2. Human-in-the-Loop Overrides: `data/configs/<venue>/overrides.yaml`

Keyed by **raw-image pixel anchor coordinates** (`anchor_px: [x_px, y_px]`) resolved via point-in-polygon lookup (with nearest-centroid fallback) so manual edits survive Stage 1–2 CV re-runs.

```yaml
schema_version: "1.0.0"
venue_id: "orchard-park"

units:
  # Fix stylized anchor logo OCR miss
  - anchor_px: [490, 210]
    name: "Sport Chek"
    category: "anchor"
    aliases: ["SportChek", "Sporting Goods"]

  # Label blank anchor space
  - anchor_px: [880, 260]
    name: "Unlabeled Anchor"
    category: "unoccupied"

  # Drop false-positive graphic noise
  - anchor_px: [120, 40]
    ignore: true

  # Merge a split fragment into its parent store polygon
  - anchor_px: [615, 552]
    merge_into: [610, 540]

amenities:
  - anchor_px: [224, 520]
    name: "Food Court"
    category: "food_court"
    aliases: ["Dining"]

entrances:
  - anchor_px: [255, 290]
    name: "Pear Entrance"
    category: "entrance"

# Multi-point dividing walls to slice merged store polygons (+ selective re-OCR)
split_lines:
  - points_px: [[210, 580], [265, 640], [315, 640]]

# Manually outlined missed stores or kiosks (e.g., tiny center-aisle kiosks)
added_units:
  - polygon_px: [[820, 610], [848, 610], [848, 634], [820, 634]]
    name: "Phantom Guard"
    category: "kiosk"

# Pixel anchors inside unwanted interior polygon holes (e.g., logo letters) to fill solid
fill_holes:
  - anchor_px: [522.5, 224.0]
```

| Field | Required | Description |
| :--- | :---: | :--- |
| `anchor_px` | Yes | `[x_px, y_px]` point inside the target polygon or icon in the source image. |
| `name` | No | Display name shown in search, 3D labels, and turn-by-turn steps. |
| `category` | No | Override category (`inline`, `anchor`, `kiosk`, `room`, `unoccupied`, `restroom`, `food_court`, `info`, `atm`, `entrance`, `stairs`, `elevator`). |
| `aliases` | No | Alternate search strings. |
| `ignore` | No | If `true`, exclude the feature from final exported GeoJSON and routing. |
| `merge_into` | No | Units only: `[x_px, y_px]` anchor of the target unit polygon to union into. |
| `split_lines` | No | Top-level list of `{points_px: [[x1, y1], [x2, y2], ...], level_id?}` polylines that slice merged unit polygons before label overrides are matched. |
| `added_units` | No | Top-level list of `{polygon_px: [[x1, y1], ...], name?, category?, aliases?, level_id?}` polygons adding missed kiosks/stores (auto-OCR'd if `name` is omitted). |
| `fill_holes` | No | Top-level list of `{anchor_px: [x_px, y_px], level_id?}` entries removing unwanted interior polygon holes (filled before `split_lines`). |

---

## 3. Processed Static Bundle: `data/processed/<venue>/`

Every exported venue lives in its own self-contained folder loaded by `viewer/`:

```text
data/processed/orchard-park/
├── manifest.json
├── venue.geojson
├── building.geojson
├── level.geojson
├── unit.geojson
├── opening.geojson
├── amenity.geojson
└── routing_graph.json
```

### 3.1 `manifest.json`

Entry-point metadata consumed by the web viewer before fetching individual layers.

```json
{
  "schema_version": "1.0.0",
  "venue_id": "orchard-park",
  "name": "Orchard Park Mall",
  "units_of_measure": "meters",
  "meters_per_pixel": 0.35,
  "walking_speed_mps": 1.35,
  "bounds_m": [0.0, 0.0, 438.2, 375.9],
  "geo_anchor": {
    "lat": 49.8806,
    "lon": -119.4437,
    "bearing_deg": 0.0
  },
  "levels": [
    {
      "id": "orchard-park-l1",
      "name": "Main Floor",
      "short_name": "L1",
      "ordinal": 0,
      "elevation_m": 0.0,
      "ceiling_height_m": 4.5
    }
  ],
  "files": {
    "venue": "venue.geojson",
    "building": "building.geojson",
    "level": "level.geojson",
    "unit": "unit.geojson",
    "opening": "opening.geojson",
    "amenity": "amenity.geojson",
    "routing_graph": "routing_graph.json"
  }
}
```

### 3.2 GeoJSON FeatureCollections

All GeoJSON files use standard `FeatureCollection` objects with local-meter coordinates (`Polygon` / `MultiPolygon` / `Point`). Common properties across features:
- `id` (`string`, globally unique stable slug/UUID within the venue)
- `feature_type` (`"venue" | "building" | "level" | "unit" | "opening" | "amenity"`)
- `category` (`string`)
- `name` (`string | null`)
- `aliases` (`string[]`)

#### `venue.geojson` & `building.geojson`
- `venue.geojson`: Outer campus/mall boundary `Polygon`.
- `building.geojson`: Building footprint `Polygon` referencing `venue_id`.

#### `level.geojson`
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "Polygon", "coordinates": [[[0, 0], [438.2, 0], [438.2, 375.9], [0, 375.9], [0, 0]]] },
      "properties": {
        "id": "orchard-park-l1",
        "feature_type": "level",
        "building_id": "orchard-park-main",
        "category": "floor",
        "name": "Main Floor",
        "short_name": "L1",
        "ordinal": 0,
        "elevation_m": 0.0,
        "ceiling_height_m": 4.5,
        "walkable_area": { "type": "MultiPolygon", "coordinates": [] }
      }
    }
  ]
}
```

#### `unit.geojson`
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "Polygon", "coordinates": [[[180.2, 145.6], [198.4, 145.6], [198.4, 169.1], [180.2, 169.1], [180.2, 145.6]]] },
      "properties": {
        "id": "unit-lululemon",
        "feature_type": "unit",
        "level_id": "orchard-park-l1",
        "ordinal": 0,
        "category": "inline",
        "name": "Lululemon",
        "aliases": [],
        "parent_unit_id": null,
        "height_m": 3.2,
        "confidence": 0.94,
        "source": "ocr",
        "review_status": "confident",
        "label_point": [189.3, 157.3]
      }
    }
  ]
}
```
- `source`: `"ocr" | "nearby_label" | "manual_override" | "unlabeled"`
- `review_status`: `"confident" | "needs_review" | "missing" | "verified"`

#### `opening.geojson`
Represents unit doorways and exterior building entrances (`Point` snapped to perimeter).
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "Point", "coordinates": [189.3, 145.6] },
      "properties": {
        "id": "open-lululemon-1",
        "feature_type": "opening",
        "level_id": "orchard-park-l1",
        "ordinal": 0,
        "category": "door",
        "name": null,
        "unit_id": "unit-lululemon",
        "graph_node_id": "n-142"
      }
    },
    {
      "type": "Feature",
      "geometry": { "type": "Point", "coordinates": [89.2, 274.4] },
      "properties": {
        "id": "open-pear-entrance",
        "feature_type": "opening",
        "level_id": "orchard-park-l1",
        "ordinal": 0,
        "category": "entrance",
        "name": "Pear Entrance",
        "aliases": ["Pear"],
        "unit_id": null,
        "graph_node_id": "n-008"
      }
    }
  ]
}
```

#### `amenity.geojson`
Represents indoor POIs (`restroom`, `food_court`, `info`, `atm`, `stairs`, `elevator`).
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "Point", "coordinates": [78.4, 193.9] },
      "properties": {
        "id": "amen-food-court",
        "feature_type": "amenity",
        "level_id": "orchard-park-l1",
        "ordinal": 0,
        "category": "food_court",
        "name": "Food Court",
        "aliases": ["Dining"],
        "accessible": true,
        "graph_node_id": "n-051"
      }
    }
  ]
}
```

### 3.3 `routing_graph.json`

Pre-computed weighted graph consumed directly by client-side A* in the web viewer. Multi-floor and accessible-routing fields are included from V1.

```json
{
  "schema_version": "1.0.0",
  "venue_id": "orchard-park",
  "units_of_measure": "meters",
  "nodes": [
    {
      "id": "n-008",
      "level_id": "orchard-park-l1",
      "ordinal": 0,
      "x": 89.2,
      "y": 274.4,
      "kind": "entrance",
      "connector_type": null,
      "ref_id": "open-pear-entrance"
    },
    {
      "id": "n-142",
      "level_id": "orchard-park-l1",
      "ordinal": 0,
      "x": 189.3,
      "y": 145.6,
      "kind": "opening",
      "connector_type": null,
      "ref_id": "open-lululemon-1"
    },
    {
      "id": "n-210",
      "level_id": "orchard-park-l1",
      "ordinal": 0,
      "x": 189.3,
      "y": 139.2,
      "kind": "corridor",
      "connector_type": null,
      "ref_id": null
    }
  ],
  "edges": [
    {
      "source": "n-142",
      "target": "n-210",
      "weight_m": 6.4,
      "kind": "door_connector",
      "accessible": true
    }
  ]
}
```

- **Node `kind`:** `"corridor" | "opening" | "entrance" | "amenity" | "vertical_connector"`
- **Node `connector_type`:** `null | "stairs" | "elevator" | "escalator"` (Phase 2)
- **Edge `kind`:** `"corridor" | "door_connector" | "vertical_transition"` (Phase 2)
- **Edge `accessible`:** `boolean` (`false` for stairs/escalators in Phase 2)

### 3.4 `metrics.json`

Auto-logged pipeline statistics written at the end of a run (and summarized in the terminal) to track quality improvements and real benchmark numbers.

```json
{
  "schema_version": "1.0.0",
  "venue_id": "orchard-park",
  "stage1": {
    "units_extracted": 108,
    "anchors": 10,
    "inline_units": 90,
    "kiosks": 8,
    "entrance_candidates": 5,
    "poi_candidates": 7,
    "corridor_area_px": 182400
  },
  "stage2": {
    "raw_vertices": 9420,
    "simplified_vertices": 1130,
    "vertex_reduction_pct": 88.0
  },
  "stage3": {
    "auto_labeled_pct": 74.1,
    "needs_review_pct": 14.8,
    "missing_pct": 11.1,
    "hitl_override_count": 28,
    "ignored_count": 2,
    "merged_count": 1
  },
  "stage4": {
    "skeleton_nodes": 240,
    "skeleton_edges": 268,
    "spurs_pruned": 39,
    "connected_unit_coverage_pct": 98.1
  },
  "stage5": {
    "bundle_size_kb": 214.6
  }
}
```

---

## 4. Validation Invariants (`maplift validate`)

The validator enforces these checks before marking a bundle deployable:
1. **Positive Scale & Bounds:** `meters_per_pixel > 0` and `bounds_m` encompasses all geometries.
2. **Valid Geometries:** Every `Polygon` / `MultiPolygon` passes Shapely `is_valid` with non-zero area and finite coordinates.
3. **Unique IDs & Referential Integrity:** No duplicate feature or node IDs; every `level_id`, `unit_id`, `parent_unit_id`, `graph_node_id`, and edge `source`/`target` resolves cleanly.
4. **Graph Reachability:** All indoor `opening` and `entrance` nodes belong to the primary connected component of `routing_graph.json` (warnings emitted for explicitly flagged exterior-only units).
5. **Non-Negative Edge Weights:** Every edge satisfies `weight_m >= 0`.
