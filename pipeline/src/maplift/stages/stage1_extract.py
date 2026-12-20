"""Stage 1 runner: extract separated unit instances, corridor masks, and markers."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import numpy as np

from maplift.adapters import create_adapter, load_image_bgr, validate_stage1_output
from maplift.config import DEFAULT_DATA_DIR, REPO_ROOT, load_venue_config
from maplift.models import Stage1Output


def compute_stage1_metrics(output: Stage1Output) -> dict[str, int]:
    """Compute Stage 1 metrics matching docs/schema.md §3.4."""
    anchors = sum(1 for meta in output.unit_metadata.values() if meta.kind == "anchor")
    inline_units = sum(1 for meta in output.unit_metadata.values() if meta.kind == "inline")
    kiosks = sum(1 for meta in output.unit_metadata.values() if meta.kind == "kiosk")
    return {
        "units_extracted": len(output.unit_metadata),
        "anchors": anchors,
        "inline_units": inline_units,
        "kiosks": kiosks,
        "entrance_candidates": len(output.entrances),
        "poi_candidates": len(output.pois),
        "corridor_area_px": int(np.count_nonzero(output.corridor_mask)),
    }


def save_stage1_interim(
    venue_id: str,
    level_id: str,
    output: Stage1Output,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> tuple[Path, Path]:
    """Persist Stage 1 arrays and metadata JSON into ``data/interim/<venue>/``."""
    out_dir = data_dir / "interim" / venue_id
    out_dir.mkdir(parents=True, exist_ok=True)

    npz_path = out_dir / f"{level_id}_stage1.npz"
    arrays: dict[str, np.ndarray] = {
        "unit_instances": output.unit_instances,
        "corridor_mask": output.corridor_mask,
    }
    for name, arr in output.debug_layers.items():
        arrays[f"debug_{name}"] = arr
    np.savez_compressed(npz_path, **arrays)

    meta_path = out_dir / f"{level_id}_stage1_meta.json"
    meta_payload = {
        "venue_id": venue_id,
        "level_id": level_id,
        "source_image_shape": list(output.source_image_shape),
        "unit_metadata": {
            str(uid): asdict(meta) for uid, meta in sorted(output.unit_metadata.items())
        },
        "entrances": [asdict(m) for m in output.entrances],
        "pois": [asdict(m) for m in output.pois],
        "metrics": compute_stage1_metrics(output),
    }
    meta_path.write_text(json.dumps(meta_payload, indent=2) + "\n", encoding="utf-8")
    return npz_path, meta_path


def run_stage1(
    venue: str,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
) -> dict[str, tuple[Stage1Output, Path, Path]]:
    """Run Stage 1 extraction for all configured levels of ``venue``."""
    config = load_venue_config(venue, data_dir=data_dir)
    adapter = create_adapter(config.adapter)

    results: dict[str, tuple[Stage1Output, Path, Path]] = {}
    for level in config.levels:
        image_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
        output = adapter.extract(image_bgr, config, level.level_id)
        validate_stage1_output(output)
        npz_path, meta_path = save_stage1_interim(
            config.venue_id,
            level.level_id,
            output,
            data_dir=data_dir,
        )
        results[level.level_id] = (output, npz_path, meta_path)

    return results
