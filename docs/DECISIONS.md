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

---

## Template for New Entries

```markdown
### D-XX: <Short decision title>
- **Why:** <Concrete problem or constraint encountered.>
- **Trade-off:** <What we gave up and what we gained.>
```
