"""Unit tests for Stage 1 adapter interface, registry, and config.yaml loader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from pydantic import ValidationError

from maplift.adapters import (
    AdapterRegistry,
    Stage1Adapter,
    UnknownAdapterError,
    validate_stage1_output,
)
from maplift.config import (
    VenueConfig,
    get_venue_config_path,
    load_venue_config,
)
from maplift.models import MarkerCandidate, Stage1Output, UnitInstanceMeta


class MockDirectoryAdapter(Stage1Adapter):
    """Minimal mock adapter used to verify the Stage1Adapter contract and registry."""

    name = "colored_directory"

    def extract(self, image_bgr: np.ndarray, config: VenueConfig, level_id: str) -> Stage1Output:
        _ = config.get_level(level_id)
        height, width = image_bgr.shape[:2]
        instances = np.zeros((height, width), dtype=np.int32)
        instances[1:4, 1:4] = 1
        corridors = np.full((height, width), 255, dtype=np.uint8)
        return Stage1Output(
            source_image_shape=(height, width),
            unit_instances=instances,
            unit_metadata={1: UnitInstanceMeta(instance_id=1, kind="inline", area_px=9)},
            corridor_mask=corridors,
            entrances=[MarkerCandidate(x_px=0.5, y_px=2.0, kind="entrance", confidence=0.9)],
        )


def _valid_config_dict() -> dict[str, Any]:
    return {
        "venue_id": "test-mall",
        "name": "Test Mall",
        "adapter": "colored_directory",
        "meters_per_pixel": 0.4,
        "levels": [
            {
                "level_id": "test-mall-l1",
                "name": "Ground",
                "short_name": "L1",
                "image": "data/raw/test.png",
            }
        ],
    }


def _write_yaml(path: Path, data: Any) -> Path:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_load_orchard_park_config_by_slug_and_path() -> None:
    cfg_by_slug = load_venue_config("orchard-park")
    cfg_by_path = load_venue_config(get_venue_config_path("orchard-park"))

    assert cfg_by_slug == cfg_by_path
    assert cfg_by_slug.venue_id == "orchard-park"
    assert cfg_by_slug.adapter == "colored_directory"
    assert cfg_by_slug.meters_per_pixel == pytest.approx(0.35)
    assert cfg_by_slug.stage1.entrance_gap_max_px == 52
    assert cfg_by_slug.stage2.angle_snap_axes_deg == [0.0, 45.0, 90.0, 135.0]
    assert cfg_by_slug.get_level("orchard-park-l1").resolve_image_path().is_file()


def test_missing_and_non_mapping_config(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_venue_config(tmp_path / "does_not_exist.yaml")

    bad_yaml = tmp_path / "list.yaml"
    _write_yaml(bad_yaml, ["not", "a", "mapping"])
    with pytest.raises(TypeError, match="Expected YAML mapping"):
        load_venue_config(bad_yaml)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.__setitem__("meters_per_pixel", 0.0),
        lambda d: d.__setitem__("meters_per_pixel", -0.25),
        lambda d: d.__setitem__("levels", []),
        lambda d: d.__setitem__(
            "stage1", {"seal_lines": [[[10.0, 20.0], [10.0, 20.0]]]}
        ),  # zero-length
        lambda d: d.__setitem__(
            "stage1", {"seal_lines": [[[-1.0, 5.0], [10.0, 5.0]]]}
        ),  # negative coord
        lambda d: d.__setitem__(
            "stage3", {"confident_threshold": 0.4, "review_threshold": 0.6}
        ),  # review > confident
        lambda d: d["levels"].append(
            {
                "level_id": "test-mall-l1",
                "name": "Duplicate",
                "short_name": "L1-dup",
                "image": "data/raw/dup.png",
            }
        ),
    ],
)
def test_invalid_configs_rejected(tmp_path: Path, mutator: Any) -> None:
    data = _valid_config_dict()
    mutator(data)
    cfg_path = _write_yaml(tmp_path / "config.yaml", data)
    with pytest.raises(ValidationError):
        load_venue_config(cfg_path)


def test_valid_seal_lines_accepted() -> None:
    data = _valid_config_dict()
    data["stage1"] = {"seal_lines": [[[10.0, 20.0], [45.0, 20.0]]]}
    cfg = VenueConfig.model_validate(data)
    assert cfg.stage1.seal_lines == [((10.0, 20.0), (45.0, 20.0))]


def test_adapter_registry_and_mock_extraction() -> None:
    registry = AdapterRegistry()
    registry.register(MockDirectoryAdapter)
    assert registry.list_names() == ["colored_directory"]

    with pytest.raises(ValueError, match="already registered"):
        registry.register(MockDirectoryAdapter)

    registry.register(MockDirectoryAdapter, overwrite=True)

    cfg = load_venue_config("orchard-park")
    adapter = registry.create(cfg.adapter)
    image = np.full((8, 10, 3), 255, dtype=np.uint8)
    output = adapter.extract(image, cfg, "orchard-park-l1")

    validate_stage1_output(output)
    assert output.unit_metadata[1].area_px == 9

    with pytest.raises(UnknownAdapterError, match="evacuation_blueprint"):
        registry.create("evacuation_blueprint")


def test_validate_stage1_output_rejects_bad_contract() -> None:
    # Wrong dtype for unit_instances
    with pytest.raises(ValueError, match="int32"):
        validate_stage1_output(
            Stage1Output(
                source_image_shape=(5, 5),
                unit_instances=np.zeros((5, 5), dtype=np.uint8),
                unit_metadata={},
                corridor_mask=np.zeros((5, 5), dtype=np.uint8),
            )
        )

    # Wrong shape for corridor_mask
    with pytest.raises(ValueError, match="corridor_mask shape"):
        validate_stage1_output(
            Stage1Output(
                source_image_shape=(5, 5),
                unit_instances=np.zeros((5, 5), dtype=np.int32),
                unit_metadata={},
                corridor_mask=np.zeros((4, 5), dtype=np.uint8),
            )
        )

    # Mismatched metadata key
    with pytest.raises(ValueError, match="does not match meta.instance_id"):
        validate_stage1_output(
            Stage1Output(
                source_image_shape=(5, 5),
                unit_instances=np.zeros((5, 5), dtype=np.int32),
                unit_metadata={2: UnitInstanceMeta(instance_id=1, kind="inline", area_px=4)},
                corridor_mask=np.zeros((5, 5), dtype=np.uint8),
            )
        )
