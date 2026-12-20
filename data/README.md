# MapLift Data Workspace (`data/`)

This directory holds source 2D floorplans, per-venue configuration and manual overrides, gitignored intermediate/debug outputs, and final lightweight static bundles consumed by `viewer/`.

---

## Directory Layout

```text
data/
├── raw/            # Source 2D floorplan images (Git-tracked)
│   └── orchard_park.png
├── configs/        # Per-venue config.yaml & spatial-keyed overrides.yaml (Git-tracked)
│   └── orchard-park/
├── interim/        # Intermediate numpy masks & draft artifacts (Gitignored)
├── debug/          # Per-stage visual debug overlay PNGs 01..05 (Gitignored)
└── processed/      # Final static bundles loaded by viewer/ (Git-tracked)
    └── orchard-park/
```

---

## V1 Dataset: Orchard Park Mall

- **File:** [raw/orchard_park.png](raw/orchard_park.png)
- **Dimensions:** `1252 × 1074` (8-bit RGBA PNG)
- **Key Visual Characteristics:**
  - Cleanly cropped main mall footprint with 5 named entrances (**Pear**, **Food Court**, **Peach**, **Grape**, **Apple**), perimeter triangles, black `P` parking circles, and `DILWORTH DRIVE` at the bottom.
  - Adjacent beige inline shops and slate-blue anchor stores separated by ~1px dark divider lines.
  - ~45° rotated southwest wing (Food Court, Canadian Blood Services Donor Centre, Structube, Planet Fitness, Urban Planet).
  - ~20–45px entrance gaps vs. a ~140px outdoor parking cutout between Sport Chek and the unlabeled top-right anchor.
  - Mix of horizontal names, tiny 6–10px 90°-rotated vertical names, stylized anchor logos, floating/leader-line kiosk labels, and inset units (Starbucks in Indigo, Canada Post in Shoppers Drug Mart).

See [CV Pipeline Specification](../docs/cv-pipeline.md) for how each quirk is handled.

---

## Adding a New Venue (e.g., Phase 2 UBCO)

1. Place source floorplan images in `data/raw/<venue_slug>/` (e.g., `data/raw/ubco_eme/floor_1.jpg`).
2. Create `data/configs/<venue_slug>/config.yaml` following [Spatial Data Schema](../docs/schema.md) and select the matching `adapter`.
3. Run the pipeline and HITL review workflow (`maplift run <venue_slug>` → `maplift review <venue_slug>`).
4. Commit the verified `data/configs/<venue_slug>/overrides.yaml` and final `data/processed/<venue_slug>/` bundle.

---

## Git Tracking Policy

| Directory | Tracked in Git? | Reason |
| :--- | :---: | :--- |
| `data/raw/` | **Yes** | Ensures pipeline runs are reproducible directly from the repo. |
| `data/configs/` | **Yes** | Stores declarative configs and valuable manual `overrides.yaml` fixes. |
| `data/processed/` | **Yes** | Lightweight static JSON/GeoJSON needed to deploy `viewer/` with zero backend. |
| `data/interim/` | **No** | Large reproducible intermediate arrays regenerated on demand. |
| `data/debug/` | **No** | Reproducible diagnostic PNGs regenerated on every stage run. |
