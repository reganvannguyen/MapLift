# MapLift Project Roadmap

This roadmap tracks execution from repository bootstrap (`M0`) through the **Orchard Park Mall V1** public showcase (`M4`) and the **Phase 2 UBCO multi-floor** expansion. Every milestone corresponds directly to a GitHub Milestone on [`reganvannguyen/MapLift`](https://github.com/reganvannguyen/MapLift/milestones).

---

## Milestone Dependency Graph

```mermaid
flowchart LR
    M0["M0: Repo Setup & Core Contracts"] --> M1["M1: Pipeline Stages 1-2 (Extract & Vectorize)"]
    M0 --> M3["M3: 3D Web Viewer & Navigation"]
    M1 --> M2["M2: Pipeline Stages 3-5 (OCR, HITL & Graph)"]
    M2 --> M3
    M2 --> M4["M4: V1 Showcase & Deployment"]
    M3 --> M4
    M4 --> P2["Phase 2: UBCO Multi-Floor Expansion"]
```

---

## Milestones & Definition of Done

### M0: Repo Setup & Core Contracts
- **Goal:** Establish reproducible Python (`uv` + Python `3.12`) and frontend (React + Vite + TypeScript + R3F + Tailwind) scaffolds plus core shared data models.
- **Definition of Done:** `uv run maplift --help` executes cleanly; `viewer/` builds cleanly with `npm run build`.

### M1: CV Pipeline — Stages 1–2 (Extraction & Vectorization)
- **Goal:** Implement the swappable `Stage1Adapter` contract, `config.yaml` loader, `ColoredDirectoryAdapter`, 0°/45°/90°-aware polygon vectorizer, and visual debug overlays for Stages 1–2.
- **Definition of Done:** Running Stages 1–2 on `data/raw/orchard_park.png` produces separated unit instances (no fused wings), an exterior-free corridor mask (without swallowing the parking cutout), crisp 45°-preserving polygons in local meters, and `01_*.png` / `02_*.png` debug PNGs.

### M2: CV Pipeline — Stages 3–5 (OCR, HITL, Graph & Export)
- **Goal:** Deliver local RapidOCR (PP-OCRv4) rotated text recognition, spatial-keyed `overrides.yaml` merging, the local browser HITL review UI, corridor skeletonization & doorway snapping, and IMDF-inspired GeoJSON + `routing_graph.json` export & validation.
- **Definition of Done:** Full `maplift run`, `maplift review`, and `maplift validate` workflow compiles Orchard Park Mall into a verified static bundle in `data/processed/orchard-park/` with debug overlays `03_*.png`–`05_*.png`.

### M3: 3D Web Viewer & Indoor Navigation
- **Goal:** Build the mobile-first translucent architectural 3D web showcase with unit picking, labels, client-side A*, animated 3D route ribbons, geometric landmark-aware turn-by-turn directions, and "Nearest Amenity" shortcuts.
- **Definition of Done:** Users on mobile and desktop can search or tap any start and destination, view a clear 3D path through hallways, and follow readable turn-by-turn directions.

### M4: V1 Polish, Deployment & Showcase
- **Goal:** Run the full Orchard Park Mall HITL review pass, add iframe embed URL parameters (`?venue=&from=&to=&embed=1`), configure free static CI/CD deployment, and capture portfolio media.
- **Definition of Done:** Public live URL serves Orchard Park Mall cleanly with verified routes and embeddable iframe support.

### Phase 2: UBCO Multi-Floor Expansion
- **Goal:** Prove MapLift's pipeline generalization on photographed monochrome campus fire-escape posters with multi-floor stacking and accessible routing.
- **Definition of Done:** Multi-floor UBCO building renders stacked/exploded in 3D with cross-floor A* directions preferring elevators when accessible mode is enabled.

### Future Exploration (Post-Phase 2)
- **AR / Indoor Localization:** Reuse metric local coordinates + `geo_anchor` and the Three.js scene for WebXR guidance or camera-based storefront/room-plaque localization. *(Hooks already included in schema; no V1 implementation issues yet.)*

---

## Issue Tracker

| # | Milestone | Issue | Area |
| :---: | :--- | :--- | :--- |
| [#1](https://github.com/reganvannguyen/MapLift/issues/1) | M0 | M0: Initialize Python (uv) pipeline package, CLI skeleton, and core data models | `infra`, `pipeline` |
| [#2](https://github.com/reganvannguyen/MapLift/issues/2) | M0 | M0: Initialize React + Vite + TypeScript + R3F + Tailwind viewer scaffold | `infra`, `viewer` |
| [#3](https://github.com/reganvannguyen/MapLift/issues/3) | M1 | Stage 1: Define Stage1Adapter interface, output dataclasses, and per-map config.yaml loader | `pipeline`, `schema` |
| [#4](https://github.com/reganvannguyen/MapLift/issues/4) | M1 | Stage 1: Implement ColoredDirectoryAdapter for Orchard Park Mall | `pipeline`, `feature` |
| [#5](https://github.com/reganvannguyen/MapLift/issues/5) | M1 | Stage 2: Implement raster-to-vector polygonizer with 0°/45°/90° snapping and metric scaling | `pipeline`, `feature` |
| [#6](https://github.com/reganvannguyen/MapLift/issues/6) | M1 | Pipeline: Build per-stage visual debug overlay renderer (Stages 1–2) | `pipeline`, `feature` |
| [#7](https://github.com/reganvannguyen/MapLift/issues/7) | M2 | Stage 3: Implement swappable OCREngine interface and RapidOCR (PP-OCRv4) rotated label extraction | `pipeline`, `feature` |
| [#8](https://github.com/reganvannguyen/MapLift/issues/8) | M2 | Stage 3: Implement spatial-keyed overrides.yaml merge engine (label, category, ignore, merge) | `pipeline`, `hitl` |
| [#9](https://github.com/reganvannguyen/MapLift/issues/9) | M2 | HITL: Build lightweight local browser review UI for inspecting units and exporting overrides.yaml | `hitl`, `feature` |
| [#10](https://github.com/reganvannguyen/MapLift/issues/10) | M2 | Stage 4: Implement corridor skeletonization, spur pruning, doorway snapping, and NetworkX routing graph | `pipeline`, `feature` |
| [#11](https://github.com/reganvannguyen/MapLift/issues/11) | M2 | Stage 5: Implement IMDF-inspired GeoJSON + routing_graph.json exporter, debug overlays, and validator | `pipeline`, `schema` |
| [#12](https://github.com/reganvannguyen/MapLift/issues/12) | M3 | Viewer: Load MapLift spatial bundle and render translucent architectural 3D floorplan | `viewer`, `feature` |
| [#13](https://github.com/reganvannguyen/MapLift/issues/13) | M3 | Viewer: Implement unit picking, hover highlights, crisp 3D labels, and smooth camera focus | `viewer`, `feature` |
| [#14](https://github.com/reganvannguyen/MapLift/issues/14) | M3 | Viewer: Implement client-side A* pathfinding and animated 3D route rendering | `viewer`, `feature` |
| [#15](https://github.com/reganvannguyen/MapLift/issues/15) | M3 | Viewer: Implement geometric landmark-aware turn-by-turn directions and 'Nearest Amenity' shortcuts | `viewer`, `feature` |
| [#16](https://github.com/reganvannguyen/MapLift/issues/16) | M3 | Viewer: Build mobile-first responsive search bar, collapsible bottom sheet, and desktop sidebar UI | `viewer`, `feature` |
| [#17](https://github.com/reganvannguyen/MapLift/issues/17) | M4 | Showcase: Run full Orchard Park Mall pipeline, complete HITL review pass, and verify routes | `pipeline`, `hitl` |
| [#18](https://github.com/reganvannguyen/MapLift/issues/18) | M4 | Deployment: Add iframe embed URL params, static site CI/CD deployment, and portfolio media | `viewer`, `infra`, `docs` |
| [#19](https://github.com/reganvannguyen/MapLift/issues/19) | Phase 2 | [Phase 2] Stage 1: Perspective/glare cleanup and EvacuationBlueprintAdapter for UBCO fire-escape photos | `pipeline`, `research` |
| [#20](https://github.com/reganvannguyen/MapLift/issues/20) | Phase 2 | [Phase 2] Multi-Floor: Cross-floor landmark homography alignment (stairwells & elevators) | `pipeline`, `feature` |
| [#21](https://github.com/reganvannguyen/MapLift/issues/21) | Phase 2 | [Phase 2] Stage 4: Multi-floor vertical connectors and accessible routing mode | `pipeline`, `schema` |
| [#22](https://github.com/reganvannguyen/MapLift/issues/22) | Phase 2 | [Phase 2] Viewer: Floor switcher, stacked/exploded 3D multi-floor view, and cross-floor route transitions | `viewer`, `feature` |
