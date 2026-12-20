# MapLift

**Turn 2D floorplan images into searchable, translucent 3D indoor navigation maps.**

MapLift is a two-part indoor mapping system built around a transparent, locally executed computer vision compiler and a zero-backend static 3D web showcase:

1. **The Engine (`pipeline/`):** A modular 5-stage Python CV pipeline that converts a flat 2D floorplan image (e.g., a mall directory map or a photographed campus fire-escape poster) into clean, metric, IMDF-inspired GeoJSON and a walkable routing graph—complete with per-stage visual debug overlays and a fast human-in-the-loop (HITL) review workbench.
2. **The Showcase (`viewer/`):** A mobile-first, free-to-host React + Three.js web app stylized like a sleek architectural drawing (light blueprint canvas, translucent walls, crisp dark edges) with client-side A* pathfinding and landmark-aware turn-by-turn directions.

---

## System Architecture

Heavy CV processing runs locally at **build time**. The web viewer loads lightweight static JSON/GeoJSON files at **runtime**, so the entire interactive map deploys for free on GitHub Pages, Cloudflare Pages, or Vercel.

```mermaid
flowchart LR
    Raw["2D Floorplan Image (data/raw/)"] --> S1["Stage 1: Extractor (Swappable Adapter)"]
    Cfg["Per-Map Config (config.yaml)"] --> S1
    S1 --> S2["Stage 2: Vectorizer (0/45/90 Snap & Scale)"]
    S2 --> S3["Stage 3: Local OCR (RapidOCR PP-OCRv4)"]
    Ovr["Spatial Overrides (overrides.yaml)"] --> S3
    S3 -. "Low confidence / logos" .-> HITL["Local Browser Review UI"]
    HITL -. "Export edits" .-> Ovr
    S3 --> S4["Stage 4: Routing Graph (Skeleton & Doorways)"]
    S4 --> S5["Stage 5: Spatial Export (GeoJSON & Graph JSON)"]
    S5 --> Bundle["Static Bundle (data/processed/)"]
    Bundle --> Viewer["3D Web Viewer (React + Three.js + A*)"]
```

---

## Key Engineering Highlights

- **Map-Style Agnostic Stage 1 Adapter Pattern:** A swappable `Stage1Adapter` contract outputs separated unit instances, a walkable corridor mask, and entrance/POI candidates. Stages 2–5 never depend on hardcoded mall RGB colors, preparing the pipeline for monochrome campus fire-escape blueprints in Phase 2.
- **Divider-Preserving Unit Segmentation & Bounded Closing:** V1's `ColoredDirectoryAdapter` combines LAB-space K-Means palette discovery, ~1px border/divider-line splitting (so adjacent shops do not merge), and bounded morphological closing + `(0, 0)` exterior flood-fill (so entrances seal without swallowing outdoor parking cutouts).
- **45°-Aware CAD Vectorization:** Converts noisy pixel masks into crisp polygons using Douglas-Peucker simplification and **0° / 45° / 90° angle snapping**—preserving Orchard Park Mall's ~45° southwest wing—scaled into real-world **local meters** (`1 unit = 1 meter`).
- **Local ONNX OCR + Spatial-Keyed HITL Workbench:** Runs PaddleOCR PP-OCRv4 weights locally via `rapidocr-onnxruntime` across 0° and 90° rotated crops for tiny store labels. Stylized logos and blank units flow into a lightweight browser review UI that saves edits into `overrides.yaml` keyed by `[x, y]` spatial anchors so fixes survive CV re-runs.
- **Automatic Skeleton Routing & Geometric Directions:** Turns walkable corridors into a pruned `NetworkX` centerline graph via `skeletonize` + `sknw`, computes doorway openings on unit perimeters, snaps them onto edges, and generates readable turn-by-turn directions (e.g., *"Turn right near Lululemon • 35 m"*) purely in the browser.
- **Architectural 3D Rendering (Future-Proofed for Multi-Floor & AR):** Uses React Three Fiber (`@react-three/fiber` + `@react-three/drei`) with translucent extruded walls and crisp `EdgesGeometry` outlines. Local metric coordinates, `level.ordinal` / `elevation_m`, vertical connector fields, and an optional `geo_anchor` prepare the schema for stacked UBCO floors and future WebXR/AR localization.
- **Transparent & Debuggable by Design:** Every pipeline stage emits visual overlay PNGs into `data/debug/<venue>/` and records quantitative stats into `data/processed/<venue>/metrics.json` (unit counts, vertex reduction %, OCR hit rate, graph size, bundle KB) so you can inspect every step and track real benchmarks.

---

## Repository Structure

```text
MapLift/
├── pipeline/          # Python 3.12 (uv) 5-stage CV compiler, CLI & HITL review UI
├── viewer/            # React + TypeScript + Vite + Three.js (R3F) static 3D web app
├── data/
│   ├── raw/           # Source 2D floorplan images (e.g., orchard_park.png)
│   ├── configs/       # Per-venue config.yaml and spatial-keyed overrides.yaml
│   ├── interim/       # Gitignored intermediate stage artifacts (.npy, drafts)
│   ├── debug/         # Gitignored per-stage visual debug overlay PNGs
│   └── processed/     # Lightweight static bundles (GeoJSON + routing_graph.json)
└── docs/              # Architecture, CV pipeline spec, spatial schema & roadmap
```

---

## Quickstart *(Planned Commands — M0 through M3)*

> **Status:** MapLift is currently in the documentation and roadmap phase on `docs/initial-docs`. The commands below reflect the planned developer workflow once milestones M0–M3 are implemented.

### Prerequisites
- [`uv`](https://docs.astral.sh/uv/) (manages Python `3.12` for `pipeline/`)
- Node.js & `npm` (for `viewer/`)

### Run the CV Pipeline
```bash
cd pipeline
uv sync
uv run maplift run orchard-park       # Run Stages 1–5 + emit debug overlays
uv run maplift review orchard-park    # Launch local browser HITL review UI
uv run maplift validate orchard-park  # Validate GeoJSON + routing graph integrity
```

### Run the 3D Web Viewer
```bash
cd viewer
npm install
npm run dev      # Start local Vite dev server
npm run build    # Build free-to-host static site into viewer/dist/
```

---

## Phased Rollout

| Phase | Target Venue | Status | Focus |
| :--- | :--- | :--- | :--- |
| **Phase 1 (V1)** | **Orchard Park Mall** (`orchard_park.png`) | Planned (`M0–M4`) | End-to-end single-floor pipeline, HITL review UI, translucent 3D viewer, A* turn-by-turn routing, static deployment & iframe embed |
| **Phase 2** | **UBCO Campus Buildings** | Planned Backlog | Monochrome fire-escape photo cleanup, `EvacuationBlueprintAdapter`, stairwell/elevator cross-floor homography, stacked 3D floors & accessible routing |
| **Future** | **AR / Localization** | Design Hook Only | Metric `geo_anchor` alignment, WebXR reuse of Three.js scene, storefront sign / room plaque visual localization |

---

## Documentation Index

- [Architecture & ADRs](docs/architecture.md) — System boundaries, Python contracts, Phase 2/AR hooks, and key decisions.
- [Architecture Decisions Log](docs/DECISIONS.md) — Concise, interview-ready summary of engineering trade-offs (Decision / Why / Trade-off).
- [CV Pipeline Specification](docs/cv-pipeline.md) — Dataset analysis of `orchard_park.png` and algorithms for Stages 1–5 + HITL.
- [Spatial Data Schema](docs/schema.md) — Concrete specs for `config.yaml`, `overrides.yaml`, IMDF-inspired GeoJSON, and `routing_graph.json`.
- [Project Roadmap](docs/roadmap.md) — Milestones (`M0–M4` + `Phase 2`), dependency graph, and live GitHub issue tracker.
- [Pipeline Guide](pipeline/README.md) — `uv` setup, CLI reference, package layout, and adding new Stage 1 adapters.
- [Viewer Guide](viewer/README.md) — R3F architectural design system, mobile-first HUD, embed params, and static hosting.
- [Data Workspace Guide](data/README.md) — Directory conventions, Orchard Park dataset notes, and Git tracking rules.
