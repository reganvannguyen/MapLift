# MapLift Pipeline (`pipeline/`)

The **MapLift Pipeline** is a local Python `3.12` computer vision compiler that converts 2D floorplan images into clean, metric, IMDF-inspired GeoJSON and a walkable routing graph.

See [CV Pipeline Specification](../docs/cv-pipeline.md) and [Spatial Schema](../docs/schema.md) for the full technical design.

---

## Prerequisites & Setup *(Planned — M0)*

- [`uv`](https://docs.astral.sh/uv/) (automatically provisions Python `3.12` and dependencies)
- Core libraries: `opencv-python-headless`, `scikit-image`, `shapely`, `sknw`, `networkx`, `rapidocr-onnxruntime`, `pydantic`, `pyyaml`, `typer`

```bash
cd pipeline
uv sync
uv run maplift --help
```

---

## Planned CLI Reference

| Command | Description |
| :--- | :--- |
| `uv run maplift run <venue>` | Run Stages 1–5 end-to-end and emit static bundle + debug overlays. |
| `uv run maplift stage1 <venue>` | Run Stage 1 (`Stage1Adapter`) and save separated instance masks + `01_*.png`. |
| `uv run maplift stage2 <venue>` | Run Stage 2 polygonization (0°/45°/90° snap + metric scale) + `02_*.png`. |
| `uv run maplift stage3 <venue>` | Run Stage 3 (`RapidOCREngine` + `overrides.yaml` merge) + `03_*.png`. |
| `uv run maplift stage4 <venue>` | Run Stage 4 skeletonization, spur pruning, doorway snapping + `04_*.png`. |
| `uv run maplift stage5 <venue>` | Export GeoJSON + `routing_graph.json`, run smoke tests + `05_*.png`. |
| `uv run maplift review <venue>` | Launch lightweight local browser HITL review UI for `overrides.yaml`. |
| `uv run maplift validate <venue>` | Validate geometry validity, referential integrity, and graph connectivity. |

---

## Planned Package Layout

```text
pipeline/
├── pyproject.toml
├── src/maplift/
│   ├── cli.py              # Typer CLI entry point
│   ├── config.py           # config.yaml & overrides.yaml Pydantic loaders
│   ├── models.py           # Stage1Output, UnitPolygon, RoutingGraph dataclasses
│   ├── adapters/           # Swappable Stage 1 extractors
│   │   ├── base.py         # Stage1Adapter ABC & registry
│   │   └── colored_directory.py
│   ├── ocr/                # Swappable local OCR engines
│   │   ├── base.py         # OCREngine Protocol
│   │   └── rapidocr_engine.py
│   ├── stages/             # Map-style-agnostic Stages 2–5
│   │   ├── stage2_vectorize.py
│   │   ├── stage3_labels.py
│   │   ├── stage4_graph.py
│   │   └── stage5_export.py
│   ├── review/             # Local browser HITL server & HTML/JS UI
│   ├── debug/              # Per-stage visual overlay PNG renderer
│   └── validate.py         # Bundle integrity validator
└── tests/                  # pytest unit & integration tests
```

---

## Adding a New Stage 1 Adapter

MapLift keeps Stages 2–5 completely agnostic to map style. To support a new floorplan style (such as Phase 2's UBCO fire-escape photos):

1. Create a module under `src/maplift/adapters/<your_adapter>.py`.
2. Subclass `Stage1Adapter` and implement `extract(image_bgr, config, level_id) -> Stage1Output`.
3. Ensure it returns:
   - `unit_instances`: `int32` H×W label map (`0` = non-unit, `1..N` = separated unit instances).
   - `unit_metadata`: `dict[int, UnitInstanceMeta]` with `kind` (`inline | anchor | kiosk | room`) and optional `parent_instance_id`.
   - `corridor_mask`: `uint8` H×W binary mask (`0` or `255`) free of exterior background.
   - `entrances` & `pois`: candidate `MarkerCandidate` coordinates.
4. Register the adapter name in `src/maplift/adapters/base.py` and set `adapter: "<your_adapter>"` in `data/configs/<venue>/config.yaml`.

---

## Debug Overlays & Testing

Every stage writes visual diagnostics to `data/debug/<venue>/` (gitignored):
- `01_palette_clusters.png` & `01_instances_and_corridor.png`
- `02_vector_polygons.png`
- `03_ocr_review_overlay.png`
- `04_skeleton_and_doors.png`
- `05_routing_validation.png`

Run unit and pipeline tests with:
```bash
uv run pytest
```
