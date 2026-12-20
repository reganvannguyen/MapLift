# Computer Vision Pipeline Specification

This document specifies the 5-stage **MapLift** computer vision compiler (`pipeline/`) and grounds its design directly in the V1 benchmark dataset, [orchard_park.png](../data/raw/orchard_park.png).

---

## 1. V1 Dataset Ground-Truth Analysis (`orchard_park.png`)

Direct inspection of `data/raw/orchard_park.png` (`1252×1074`, 8-bit RGBA PNG) reveals six concrete visual characteristics that shape our pipeline algorithms:

1. **Clean Crop & Perimeter Symbols:** The image is already cropped cleanly to the main mall building (no detached side buildings, zoom buttons, or legend). Outdoor noise consists of black circular `P` parking icons, perimeter entrance triangles, 5 entrance callouts (**Pear**, **Food Court**, **Peach**, **Grape**, **Apple**), and `DILWORTH DRIVE` along the bottom edge.
2. **Touching Units Separated by ~1px Borders:** Adjacent beige inline shops and adjacent dark slate-blue anchor stores touch across thin ~1px dark divider lines. Plain color clustering alone would merge entire wings into single blobs unless divider strokes are preserved and used to split instances.
3. **45° Angled Southwest Wing:** The wing containing Food Court, Canadian Blood Services Donor Centre, Structube, Planet Fitness, Urban Planet, and the angled corner of Best Buy sits at roughly **45°**. Stage 2 polygon snapping **must** snap to **0° / 45° / 90°**, not 90° orthogonal angles alone.
4. **White Hallways vs. White Parking Lot (Asymmetric Gaps):** Both interior corridors and the outdoor parking lot are pure white. Entrance gaps measure roughly **20–45px**, while the wide outdoor parking indentation between Sport Chek and the unlabeled top-right anchor measures roughly **~140px**. Morphological closing must be bounded so it seals entrances without swallowing that parking cutout.
5. **Text & Logo Diversity:** Units contain horizontal names, tiny **6–10px** 90°-rotated vertical names in narrow inline stores, stylized graphic logos on anchor stores (Old Navy, Sport Chek, Indigo, Shoppers Drug Mart, Mark's, Leon's, Best Buy, Urban Planet, Planet Fitness), and an unlabeled blank top-right anchor.
6. **Kiosks, Inset Units & Exterior-Only Units:** Small center-aisle kiosks often have labels floating nearby in the hallway or connected by leader lines (e.g., *Mobile Klinik*, *Calendar Club*, *Santa*). Two inset graphics sit inside anchor footprints (*Starbucks* circle inside Indigo, *Canada Post* inside Shoppers Drug Mart). Some perimeter units (e.g., *Canadian Blood Services Donor Centre*, *Dental Clinic*) have exterior orientation or limited indoor corridor adjacency.

---

## 2. Stage 1 — Map-Style Extraction (`Stage1Adapter`)

**Goal:** Convert a raw 2D floorplan image into `Stage1Output` containing separated `unit_instances` (`int32` label map), `unit_metadata`, binary `corridor_mask`, and `entrances`/`pois` candidates.

### 2.1 V1 Adapter: `ColoredDirectoryAdapter`

1. **Preprocess:** Composite RGBA over solid white background; apply gentle edge-preserving denoising only where needed (do not blur ~1px unit borders).
2. **Palette Discovery (LAB K-Means):** Cluster sampled pixels in CIE LAB color space to automatically identify dominant semantic color families without brittle hardcoded RGB values:
   - **Background / Walkable White:** Highest luminance cluster near neutral chroma.
   - **Slate-Blue Anchors:** Low-luminance cool-hue cluster.
   - **Beige Inline / Kiosks:** Mid-high luminance warm neutral cluster.
   - **Dark Strokes / Icons / Text:** Low-luminance neutral cluster.
3. **Divider-Preserving Unit Separation:**
   - Construct a thin-border/divider mask using dark-stroke thresholding + adaptive Canny/morphological gradient within unit fill masks (ignoring interior text strokes using small-area/hole filtering).
   - Subtract divider strokes from anchor and inline masks before running connected-component labeling (`cv2.connectedComponentsWithStats`).
   - Re-dilate each separated instance slightly (1–2px, constrained to not overwrite neighboring instances via distance-transform / watershed) so shared walls meet cleanly.
4. **Unit Classification & Containment:**
   - Filter out speck noise below `min_unit_area_px`.
   - Classify each instance as `anchor` (slate-blue cluster or large area), `kiosk` (small isolated beige polygon surrounded by corridor), or `inline`.
   - Record `parent_instance_id` for inset components (e.g., Starbucks inside Indigo) when containment ratio exceeds threshold.
5. **Interior Corridor Isolation (Bounded Closing + Exterior Flood-Fill):**
   - Build a solid `building_footprint_mask` from all unit instances + dark outer borders.
   - Optionally rasterize any manual `seal_lines` from `config.yaml` (escape hatch for unusually wide openings).
   - Apply bounded morphological closing with kernel size derived from `entrance_gap_max_px` (e.g., ~50px for Orchard Park—large enough to bridge ~20–45px entrance gaps, well below the ~140px Sport Chek / top-right anchor parking cutout).
   - Flood-fill from `(0, 0)` (and image borders) on the inverted footprint to mark the outdoor parking lot.
   - Subtract both the outdoor mask and all unit instances from the image to obtain the clean indoor `corridor_mask`.
6. **Entrance & POI Candidate Detection:**
   - Detect dark high-contrast circular icons (e.g., restrooms, food court, info `?`, ATM `$`, `P` parking) via connected components, circularity, and template/aspect filtering. Reject outdoor `P` icons located inside the exterior mask.
   - Detect small dark perimeter entrance triangles touching or just outside sealed entrance gaps to seed `entrances` candidates.

### 2.2 Phase 2 Design Sketch: `EvacuationBlueprintAdapter`

To keep Stages 2–5 untouched when onboarding UBCO fire-escape posters:
1. Detect poster quadrilateral and apply homography perspective deskew + illumination flattening (reducing acrylic glare).
2. Mask and inpaint high-saturation red/green evacuation arrows and "You Are Here" dots.
3. Extract monochrome architectural wall lines using adaptive thresholding + morphological line filtering.
4. Flood-fill enclosed interior regions to produce separated `unit_instances` (`room`) and identify circulation corridors by area/elongation/connectivity.

---

## 3. Stage 2 — Raster-to-Vector Cleanup

**Goal:** Transform Stage 1 pixel masks into clean, CAD-like vector polygons in **local meters**.

1. **Contour Extraction:** Run `cv2.findContours` (`RETR_CCOMP` to preserve interior holes where present) for each `instance_id` in `unit_instances` and for `corridor_mask`.
2. **Douglas-Peucker Simplification:** Apply `cv2.approxPolyDP` with epsilon tuned to remove staircase pixel jitter while keeping corners sharp (`stage2.simplify_epsilon_px`).
3. **0° / 45° / 90° Angle Snapping:**
   - For each polygon edge segment, compute its angle modulo 180°.
   - If the angle falls within `angle_snap_tolerance_deg` (default e.g. `6.0°`) of **0°, 45°, 90°, or 135°**, rotate/project the segment onto that canonical axis and recompute corner intersections with adjacent segments.
   - Explicitly preserves Orchard Park's ~45° southwest wing instead of distorting it into Manhattan staircases.
4. **Topological Cleanup (Shapely):**
   - Repair self-intersections with `shapely.make_valid`.
   - Drop degenerate sliver polygons below `min_polygon_area_m2`.
   - Snap near-coincident vertices across adjacent unit polygons to reduce micro-gaps and slight overlaps.
5. **Metric Scaling & Coordinate Frame:**
   - Scale all pixel coordinates `(x_px, y_px)` by `meters_per_pixel` into local meters `(x_m, y_m)`.
   - Flip the image Y-axis so the exported 2D plan follows a standard right-handed Cartesian frame (`+X` East/Right, `+Y` North/Up in 2D map plane), matching Three.js extrusion expectations cleanly.
   - Retain a pixel-coordinate mapping transform inside stage metadata so `overrides.yaml` spatial anchors stay exact.

---

## 4. Stage 3 — Local OCR & Human-in-the-Loop (HITL) Review

**Goal:** Attach accurate names, categories, and review status to every unit polygon without paid APIs.

### 4.1 Automated Local OCR (`RapidOCREngine`)

1. **Unit Crop Extraction:** For each unit polygon, crop its bounding region from the original image with a small padding margin (`ocr_crop_pad_px`) and mask out neighboring units so text bleeding across ~1px borders does not pollute recognition.
2. **Upscaling for Tiny Text:** Bicubic/Lanczos upscale crops whose shorter dimension or estimated text height is small (default `min_crop_scale = 2x`–`4x`) so 6–10px vertical labels remain legible to PP-OCRv4.
3. **Multi-Orientation Scoring:** Run `RapidOCREngine` (PP-OCRv4 ONNX) at **0°** and **90° clockwise** (and optionally **270°** if aspect ratio suggests vertical text). Select the orientation producing the highest aggregate confidence × length score.
4. **Nearby Kiosk Label Association:** For tiny `kiosk` polygons with blank/low-confidence interior crops, expand a bounded search radius into adjacent `corridor_mask` text regions and associate the nearest unclaimed text label as a low/medium-confidence suggestion flagged for HITL confirmation.
5. **Confidence Gating:** Assign each unit a review state:
   - `confident` (green): score ≥ `stage3.confident_threshold` (e.g., `0.80`) with valid alphanumeric text.
   - `needs_review` (amber): score between `0.45` and `0.80`, or heuristic kiosk/anchor mismatch.
   - `missing` (red): blank, unreadable, or stylized graphic logo (anchors).

### 4.2 Spatial-Keyed `overrides.yaml` Merge Engine

Because CV parameter tweaks can renumber auto-generated instance IDs, manual overrides are keyed by **`anchor_px: [x_px, y_px]`** inside the raw image coordinate frame (see [schema.md](schema.md)):

- Resolve each override by finding the unit polygon containing `anchor_px` (falling back to nearest polygon centroid within a small max tolerance, logging a warning if unmatched).
- Supported operations in V1:
  - `name` / `aliases` — override OCR label (e.g., anchor logos like *Sport Chek*, *Indigo*, *Best Buy*).
  - `category` — override unit classification (`anchor`, `inline`, `kiosk`, `food_court`, `restroom`, `service`, `unoccupied`).
  - `ignore: true` — drop false-positive noise polygons (e.g., legend boxes, graphic artifacts).
  - `merge_into: [target_x_px, target_y_px]` — union a split fragment polygon into its parent unit (Shapely `unary_union`).
- Applied overrides set `source: "manual_override"` and mark the unit verified (`confidence: 1.0`).

### 4.3 Local Browser HITL Review UI (`maplift review <venue>`)

A lightweight local web workbench served directly from Python (no external hosting required):
- Displays the source floorplan image overlaid with color-coded interactive unit polygons (`green` = confident, `amber` = needs review, `red` = missing, `blue` = manually overridden).
- Filter bar to jump straight to `missing` / `needs_review` items.
- Clicking any polygon displays its **upscaled raw crop**, OCR guess + score, orientation used, and fast keyboard-friendly inputs for **name**, **category**, **aliases**, **ignore**, or **merge** (click target polygon).
- One-click **Save `overrides.yaml`** writes back cleanly formatted YAML to `data/configs/<venue>/overrides.yaml`.
- *Explicit V1 non-goal:* Raw polygon vertex dragging/editing is deferred beyond V1.

---

## 5. Stage 4 — Walkable Routing Graph

**Goal:** Convert the clean `corridor_mask` into a connected, metric-weighted navigation graph with snapped doorways and entrances.

1. **Corridor Preparation:** Smooth jagged pinhole noise in `corridor_mask` (tiny morphological open/close) without disconnecting narrow hallway passages.
2. **Skeletonization & Graph Extraction:**
   - Run `skimage.morphology.skeletonize` to produce a 1-pixel-wide medial-axis centerline.
   - Convert skeleton pixels into a topological `NetworkX` graph via `sknw`, preserving polyline edge coordinates and computing exact edge lengths in **meters**.
3. **Spur Pruning:**
   - Iteratively prune short dead-end leaf branches below `stage4.min_spur_length_m` (e.g., `2.5 m`) caused by corridor corners or kiosk cutouts.
   - Protect any branch that hosts a snapped entrance, amenity, or sole unit doorway.
4. **Doorway / Opening Computation:**
   - **Inline units:** Compute intersection/proximity boundary between the unit polygon and `corridor_mask`; place doorway opening at the midpoint of the **longest corridor-bordering edge**.
   - **Center-aisle kiosks:** Place opening at the unit perimeter point closest to the nearest skeleton edge.
   - **Large anchors:** Support **multiple openings** when the anchor touches distinct separated corridor edges (e.g., Sport Chek, Indigo, Shoppers Drug Mart).
   - **Exterior-only units:** Units with no corridor adjacency within `max_door_snap_dist_m` are flagged (`opening_kind: "exterior_only"` or unlinked warning) rather than forced through neighboring stores.
5. **Edge Projection Snapping:**
   - For every opening, entrance, and amenity, project perpendicularly onto the nearest skeleton edge, split that edge at the projection point, insert a graph node, and connect the feature node via a short connector edge weighted in meters.
   - Validate graph connectivity: verify all indoor openings and named entrances belong to the primary connected component (`networkx.connected_components`), emitting warnings for any isolated islands.

---

## 6. Stage 5 — Spatial Export & Debug Overlays

Stage 5 writes deterministic static bundles under `data/processed/<venue>/` (schema in [schema.md](schema.md)), runs the validation suite (`maplift validate`), and emits transparent per-stage debug visuals under `data/debug/<venue>/`:

| Debug Artifact | Stage | What It Shows |
| :--- | :---: | :--- |
| `01_palette_clusters.png` | 1 | LAB K-Means quantized color map |
| `01_instances_and_corridor.png` | 1 | Color-coded separated unit instances, corridor mask, detected entrance/POI markers |
| `02_vector_polygons.png` | 2 | Simplified 0°/45°/90°-snapped polygons overlaid on the raw floorplan |
| `03_ocr_review_overlay.png` | 3 | Polygons shaded by OCR confidence (green/amber/red/blue override) with detected labels |
| `04_skeleton_and_doors.png` | 4 | Pruned hallway skeleton graph, computed unit doorways, and edge-snap lines |
| `05_routing_validation.png` | 5 | Final exported GeoJSON layers + sample A* smoke-test paths across entrances/anchors |
