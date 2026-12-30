# Architecture Decisions Log

A quick, interview-ready record of the key engineering trade-offs made while building **MapLift**. For full interface specs and diagrams, see [architecture.md](architecture.md).

---

### D-01: Instance label maps (`int32`) in Stage 1 instead of flat binary masks
- **Why:** Neighboring beige shops and adjacent slate-blue anchors share thin ~1px divider lines—a plain binary `units` mask fuses entire wings into single blobs, and monochrome Phase 2 blueprints also separate rooms by wall lines.
- **Trade-off:** Slightly more work inside each Stage 1 adapter, in exchange for clean per-unit separation and zero splitting hacks inside Stage 2+.

### D-02: Pragmatic IMDF-inspired GeoJSON in local meters + optional `geo_anchor`
- **Why:** Storing `1 unit = 1 meter` local Cartesian coordinates makes 3D extrusion math, polygon tolerances, skeleton pruning, and walking-time calculations exact without manual WGS84 georeferencing or strict Apple IMDF boilerplate (`address.geojson`, rigid enum registries).
- **Trade-off:** Not directly droppable into Apple Indoor Maps without projection, while retaining an optional `geo_anchor` (`lat`, `lon`, `bearing_deg`) for future GPS/WebXR/AR alignment.

### D-03: Swappable `Stage1Adapter` + lightweight per-map `config.yaml`
- **Why:** Mall directories and campus fire-escape posters encode geometry totally differently. Isolating map-specific raster logic behind `Stage1Adapter` keeps Stages 2–5 100% reusable, while `config.yaml` (including optional `seal_lines`) prevents fragile hardcoded thresholds for unusual gaps like the ~140px outdoor parking cutout in `orchard_park.png`.
- **Trade-off:** Each new venue needs a small YAML config, avoiding brittle zero-config overfitting.

### D-04: 0° / 45° / 90° / 135° angle snapping in Stage 2
- **Why:** Orchard Park Mall's southwest wing (Food Court, Structube, Planet Fitness, Urban Planet) is rotated ~45°; 90°-only Manhattan wall snapping would distort that wing into jagged staircases.
- **Trade-off:** Slightly more edge-intersection logic than axis-aligned snapping, producing crisp CAD-accurate walls.

### D-05: `rapidocr-onnxruntime` (PP-OCRv4 via ONNX) behind swappable `OCREngine`
- **Why:** Runs the exact same PaddleOCR PP-OCRv4 models locally offline with fast CPU inference and clean macOS Apple Silicon installs—avoiding `paddlepaddle` dependency friction and heavy PyTorch/EasyOCR installs.
- **Trade-off:** Doesn't use Apple MPS GPU acceleration by default, though per-unit crops run quickly on CPU.

### D-06: Spatial-keyed `overrides.yaml` (`anchor_px`) + local browser HITL review UI
- **Why:** Tweaking Stage 1–2 CV parameters can renumber auto-generated instance IDs. Anchoring manual fixes by `[x_px, y_px]` point-in-polygon coordinates ensures edits survive re-runs, and a lightweight browser review UI handles stylized logos/blank units in minutes (supporting `name`, `category`, `aliases`, `ignore`, `merge_into`).
- **Trade-off:** Raw polygon vertex dragging is intentionally out of V1 scope to keep tooling simple and maintainable.

### D-07: Client-side A* + geometric landmark-aware turn-by-turn directions
- **Why:** Computing shortest paths and turning phrases (*"Turn right near Lululemon • 35 m"*) directly from path angle deltas and nearby unit polygons runs in under a few milliseconds with zero backend servers, zero LLM calls, and zero hosting cost.
- **Trade-off:** Directions are deterministic/geometric rather than conversational, prioritizing speed, reliability, and free static hosting.

### D-08: React + TypeScript + Vite + Three.js (R3F/Drei) + Tailwind CSS (over MapLibre GL JS)
- **Why:** Gives full material/edge control for the light translucent architectural blueprint aesthetic (`EdgesGeometry` borders), makes Phase 2 stacked/exploded multi-floor views straightforward, and keeps the door open for WebXR/AR reuse later.
- **Trade-off:** Larger initial JS bundle than a minimal 2.5D map library, traded for architectural polish and future 3D/AR flexibility.

### D-09: LAB cluster-median residual seam carving + constrained Voronoi reclamation
- **Why:** On `orchard_park.png`, adjacent slate-blue anchors are separated only by a slightly darker slate divider (~14 LAB units away from the main fill) and beige shops by thin ~1px grey lines—naive K-Means fused entire wings down to 102 units. Carving pixels farther than `unit_fill_lab_tolerance` from each cluster's median LAB splits all 136 units cleanly, and `distance_transform_edt` reclaims thin seam pixels with zero overlaps and zero expansion into hallways.
- **Trade-off:** Adds one tunable tolerance (`stage1.unit_fill_lab_tolerance`, default `6.0`) in exchange for crisp shoulder-to-shoulder unit instances across both anchors and narrow inline shops.

### D-10: Dual-mode interior corridor detection + indoor `corridor_mask` gating for POIs
- **Why:** Orchard Park actually shades its interior hallways slightly off-white (`BGR=(243, 242, 242)`) relative to the pure-white outdoor parking lot, while other maps use identical white for both. Automatically detecting an optional off-white corridor cluster (filtered by minimum area before morphological closing so outdoor `P` icon fringes never seed fake blobs) while keeping bounded closing + `(0, 0)` flood-fill handles both map styles cleanly. Gating circular POI candidates on proximity to `corridor_mask` eliminated all 5 false outdoor `P` parking detections (`14 → 9` exact indoor icons).
- **Trade-off:** Slightly richer Stage 1 classification logic, ensuring zero false outdoor POIs and clean parking-cutout exclusion without manual masks.

### D-11: Metric `area_m2` unit classification & resolution-adaptive marker bounds
- **Why:** Upgrading `orchard_park.png` from `1252×1074` to a sharper `1710×1444` render immediately broke raw-pixel thresholds (inline shops suddenly looked like anchors, and `27×27` icons exceeded the `24px` cap). Switching unit classification to physical square meters (`area_m2 = area_px * meters_per_pixel²`) and scaling marker/hole bounds by image dimensions keeps Stage 1 accurate across resolutions.
- **Trade-off:** Requires calibrating `meters_per_pixel` accurately in `config.yaml` (already needed for metric GeoJSON and realistic walking times).

### D-12: Corner-intersection safety guards, 5 cm precision snapping & `representative_point()`
- **Why:** Straightening edges to 0°/45°/90°/135° can shoot corners far away when adjacent segments are nearly parallel or distort tiny shapes. Guarding intersections (`|cross| < 0.15` and max shift `3 × epsilon_px`) plus an area-distortion fallback (`> 15%`) keeps corners crisp without corrupting geometry. Applying `shapely.set_precision(..., 0.05)` aligns shared walls on a 5 cm metric grid, and `representative_point()` guarantees every `label_point` sits strictly inside concave/L-shaped stores.
- **Trade-off:** Small diagonal or curved edges outside tolerance stay un-snapped rather than forced into boxy distortions.

### D-13: Median-fill neighbor masking, adaptive upscaling & `0°`-biased multi-orientation OCR
- **Why:** Filling pixels outside each unit polygon with its own median interior color prevents neighboring text from bleeding across ~1px dividers without creating harsh black/white borders for DBNet. Capping cubic upscaling (`min(3.0, 220 / short_side)`) keeps tiny 6–10px shops crisp while finishing all 155 Orchard Park units in ~39s on CPU (`75.5%` confident / `18.7%` review / `5.8%` missing). Adding a `1.08×` tie-break bias for `0°` on non-vertical crops avoids `90°` reversing multi-line store names (e.g., `"PLANET URBAN"` → `"URBAN PLANET"`).
- **Trade-off:** Units whose Stage 1 polygon merged multiple adjacent storefronts (or contain stylized logos) still route to the HITL review queue in Issues #8–#9 rather than adding brittle text-splitting heuristics.

### D-14: Pixel-space `split_lines` polylines & `added_units` polygons (+ selective re-OCR)
- **Why:** Thin anti-aliased dividers or 1 px corner leaks occasionally merge adjacent inline stores into one polygon (e.g., Orchard Park's 8-store Zumiez/Cora/Rogers/GameStop cluster), while tiny center-aisle kiosks (e.g., Phantom Guard) can fall below Stage 1's minimum area. Saving raw pixel-space `split_lines` and `added_units` in `overrides.yaml` completes bidirectional HITL geometry repair (`merge_into` + `split_lines` + `added_units`) without brittle raster edits, and running noded `polygonize` + appending `added_units` in Stage 3 keeps every fix repeatable across CV re-runs.
- **Trade-off:** Selective re-OCR runs only on newly split pieces or unnamed added units (lazy-loaded only when needed), adding a brief pause on wall/unnamed-store saves while keeping normal label and named-kiosk saves instant.

### D-15: Stage 1 logo-hole fix & spatial-keyed `fill_holes` HITL overrides
- **Why:** In Stage 1, building `all_pure` before filtering `min_unit_area_px` let sub-threshold logo letter specks block `_fill_component_holes()`, punching ~35 tiny donut holes into anchors (e.g., Leon's, Best Buy, Indigo, Sport Chek), while large hollow letters (Sport Chek's `O`) became fake nested units of the same color cluster. Restricting `all_pure` to surviving units, absorbing tiny same-color enclosed islands (`<= 800 px`, `<= 10%` of parent area, `>= 75%` surrounded), and adding `fill_holes` pixel-anchor overrides (with click-to-erase, Box Wipe Holes, and auto-healing enclosed units in the review UI) handles both automatic cleanup and future arbitrary floorplans.
- **Trade-off:** Real inset kiosks inside an anchor are preserved as long as they differ in color cluster or exceed the tiny-island ratio/area cap; any rare ambiguous hole can still be filled or restored cleanly via `overrides.yaml`.

### D-16: Topological spur pruning on `sknw(multi=True)` before polyline simplification
- **Why:** `sknw` represents bent/45° corridors as single edges with pixel polylines and kiosk islands as parallel multi-edges, whereas `routing_graph.json` stores straight-line node-to-node edges without waypoints. Pruning dead-end twigs on the topological `MultiGraph` first (with protection for real doorway/entrance/amenity stubs) measures full twig lengths accurately and preserves both sides of kiosk loops; Douglas-Peucker simplifying surviving polylines into intermediate `corridor` nodes keeps routes inside angled hallways without cutting across stores.
- **Trade-off:** Introduces extra intermediate `corridor` nodes along curves/bends while keeping client-side A* fast, exact in Euclidean meters, and geometrically faithful.

### D-17: Export-time primary-component filtering vs. strict bundle validation
- **Why:** `viewer/src/types/schema.ts` requires non-null `graph_node_id` on every exported opening/amenity, and `docs/schema.md` §4 requires all indoor graph nodes to sit in one connected component. Filtering out stray detached corridor pockets and unsnapped markers during Stage 5 export (with warnings) guarantees the web viewer receives a clean, 100% reachable bundle, while `maplift validate` still treats any disconnected `opening`, `entrance`, or `amenity` node in serialized JSON as a hard error.
- **Trade-off:** Rare isolated pockets are dropped from the exported graph instead of breaking validation; exterior-only units remain in `unit.geojson` with a warning so they are still searchable/visible in 3D without fake indoor routes.

### D-18: Vite `publicDir: "../data/processed"`, `Rx(-π/2)` projection & visual wall height scale
- **Why:** Pointing Vite's `publicDir` directly at `../data/processed` serves exported bundles during `npm run dev` and copies them into `viewer/dist/` on build with zero duplicate files in git and no `@types/node` dependency. Rotating `ExtrudeGeometry` by `[-π/2, 0, 0]` maps local-meter GeoJSON `(x east, y north, z height)` directly to Three.js `(x east, y up, -z north)` without mirroring or winding flips. Applying `VISUAL_HEIGHT_SCALE = 2.8` strictly at render time gives a 445 m mall crisp architectural 3D depth in overview while keeping `height_m` true 1:1 metric scale in exported GeoJSON.
- **Trade-off:** All static venue folders in `data/processed/` are copied into `viewer/dist/` on build (acceptable while venue bundles stay ~0.5 MB each), and wall heights in 3D are visually exaggerated relative to floor width.

### D-19: Zoom-tiered, collision-decluttered `<Html>` labels & instant-cancel camera fly-in
- **Why:** Mounting 180+ store labels simultaneously creates unreadable text soup and DOM overhead, and aggressive camera animations feel broken if they resist mouse/touch drags. Throttling 2D screen-space bounding-box decluttering in `useFrame` (strictly prioritized: Start/End/Selected/Hovered → Anchors → Entrances/Amenities → Inline/Kiosks, capped at 34 DOM pills) keeps labels sharp on phone and desktop, while `OrbitControls` `onStart` immediately clears any active fly-in goal and a 5 px pointer-down threshold prevents accidental clicks during drags.
- **Trade-off:** Inline shop labels appear dynamically as you zoom closer instead of all at once from 300 m up, keeping overview views clean and frame rates smooth.

### D-20: Multi-source A*, non-pinching kiosk carving & centerline-locked Walk View
- **Why:** Anchor stores have multiple doorway nodes, so running a single multi-source/multi-target A* pass finds the optimal door pair in under 1 ms at Orchard Park scale while respecting `accessible` edge flags. Stage 3 `added_units` kiosks sit on top of Stage 1's `corridor_mask`, so carving kiosks out of the corridor mask in Stage 4 (guarded against increasing connected components or pinching narrow aisles) makes the skeleton and A* routes walk around every kiosk cleanly. Naive `CatmullRomCurve3` smoothing overshoots 90° hallway corners into store walls, so clamping quadratic bezier corner fillets (`<= 1.4 m`, `<= 35%` of segment length) keeps the glowing `TubeGeometry` route strictly inside corridors.
- **Trade-off:** Corners stay crisp rather than sweeping arcs, and any kiosk blocking a tight single-file passage falls back to leaving the aisle passable so hallways never disconnect.

### D-21: Index-preserving Douglas-Peucker turn simplification & single-pass multi-target A* shortcuts
- **Why:** Kiosk carving introduces subtle 2–3 m sidesteps along straight hallways that would spam noisy turn-by-turn steps if classified directly on raw graph nodes. Running index-preserving Douglas-Peucker (`tolerance = 3.2 m`) detects true hallway turns while keeping un-simplified coordinates for exact amber step highlighting and distance sums. Finding the nearest amenity/entrance in one multi-target `findShortestPath` pass picks the true shortest **walkable** hallway route (never straight-line through walls) in under 1 ms.
- **Trade-off:** Very shallow hallway kinks under `3.2 m` collapse into the parent leg, favoring calm, scannable instructions over micro-maneuvers.

---

## Template for New Entries

```markdown
### D-XX: <Short decision title>
- **Why:** <Concrete problem or constraint encountered.>
- **Trade-off:** <What we gave up and what we gained.>
```
