# MapLift — Agent & Contributor Guidelines

Keep these guidelines active on every task in this repository.

## Project Layout
- `pipeline/` — Local Python `3.12` (`uv`) 5-stage CV compiler (`adapters/`, `ocr/`, `stages/`, `review/`, `debug/`, `tests/`).
- `viewer/` — React + TypeScript + Vite + Three.js (`@react-three/fiber` + `@react-three/drei`) + Tailwind CSS static 3D web app.
- `data/` — `raw/` (source images), `configs/` (`config.yaml`, `overrides.yaml`), `interim/` & `debug/` (gitignored), `processed/` (static bundles + `metrics.json`).
- `docs/` — [architecture.md](docs/architecture.md), [cv-pipeline.md](docs/cv-pipeline.md), [schema.md](docs/schema.md), [roadmap.md](docs/roadmap.md), [DECISIONS.md](docs/DECISIONS.md), and `assets/`.

## Git, Branching & Issue Hygiene
- Always branch off `dev` using `feat/<issue>-<slug>` (or `chore/<slug>` for maintenance/docs).
- Keep one focused PR per issue targeting `dev`. Tag milestone releases cleanly (e.g., `v0.1-segmentation`, `v1.0-orchard-park`).
- Write GitHub issues and PR descriptions in clear, approachable everyday language (`## What we're doing`, `## Why this matters`, `## What gets built`, `## Done when`). Never add `(Plain English)` labels to headings or text.
- Always wait for user confirmation before running `git commit`, `git push`, or opening PRs.

## Portfolio Habits (Keep Updated Along the Way)
1. **Visual Pipeline Strip (`docs/assets/`):**
   - Save the cleanest Orchard Park progression image after each stage milestone:
     `00_raw.png` → `01_masks.png` → `02_polygons.png` → `03_ocr_confidence.png` → `04_skeleton_graph.png` → `05_threejs_3d.gif`.
   - When fixing a real CV failure mode (e.g., flood-fill leaking through an entrance before tuning closing, merged touching stores), save a side-by-side comparison as `docs/assets/broken_vs_fixed_<topic>.png`.
2. **Decisions Log (`docs/DECISIONS.md`):**
   - Whenever we make a meaningful CV, schema, or architecture trade-off during implementation, append a crisp 2–3 line entry (Decision / Why / Trade-off) so reasoning never disappears into chat history.
3. **Auto-Logged Metrics (`metrics.json`):**
   - Record quantitative stage metrics into `data/processed/<venue>/metrics.json` (schema in [docs/schema.md](docs/schema.md)):
     - Stages 1–2: total units extracted, raw vs. simplified vertex counts, vertex reduction %.
     - Stage 3: OCR auto-labeled % vs. flagged-for-review %, missing %, HITL override count.
     - Stage 4: skeleton nodes/edges, spurs pruned, connected unit coverage %.
     - Stage 5 / Viewer: total exported bundle size (KB), client-side A* latency (ms).
   - Print a concise metrics summary at the end of `uv run maplift run <venue>`.

## Verification Commands
- **Pipeline:** `cd pipeline && uv run pytest -q && uv run ruff check src tests`
- **Viewer:** `cd viewer && npm run typecheck && npm run build`
