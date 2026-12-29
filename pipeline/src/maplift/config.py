"""Validated per-venue configuration models and YAML loader (docs/schema.md §1).

Spatial-keyed ``overrides.yaml`` loading and merging will be added in Issue #8.
"""

from __future__ import annotations

import math
from itertools import pairwise
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from maplift.models import GeoAnchor

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "data"

PointPx = tuple[float, float]
SealLine = tuple[PointPx, PointPx]


class AlignmentAnchorConfig(BaseModel):
    """Shared vertical landmark pixel anchor used in Phase 2 cross-floor alignment."""

    name: str = Field(min_length=1)
    pixel_xy: PointPx

    @field_validator("pixel_xy")
    @classmethod
    def _validate_non_negative(cls, value: PointPx) -> PointPx:
        x, y = value
        if x < 0 or y < 0:
            raise ValueError(f"alignment anchor pixel_xy must be non-negative, got {value}")
        return value


class LevelConfig(BaseModel):
    """Per-floor input metadata inside config.yaml."""

    level_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    short_name: str = Field(min_length=1)
    ordinal: int = 0
    elevation_m: float = 0.0
    ceiling_height_m: float = Field(gt=0, default=4.5)
    image: str = Field(min_length=1)
    alignment_anchors: list[AlignmentAnchorConfig] = Field(default_factory=list)

    def resolve_image_path(self, repo_root: Path = REPO_ROOT) -> Path:
        """Resolve the floorplan image path relative to ``repo_root`` when not absolute."""
        img_path = Path(self.image)
        if img_path.is_absolute():
            return img_path
        return repo_root / img_path


class Stage1Config(BaseModel):
    """Stage 1 extraction tuning parameters (docs/schema.md §1)."""

    palette_clusters: int = Field(ge=2, le=16, default=6)
    min_unit_area_px: int = Field(gt=0, default=120)
    entrance_gap_max_px: int = Field(gt=0, default=52)
    unit_fill_lab_tolerance: float = Field(gt=0.0, default=6.0)
    seal_lines: list[SealLine] = Field(default_factory=list)

    @field_validator("seal_lines")
    @classmethod
    def _validate_seal_lines(cls, value: list[SealLine]) -> list[SealLine]:
        for idx, (p1, p2) in enumerate(value):
            x1, y1 = p1
            x2, y2 = p2
            if x1 < 0 or y1 < 0 or x2 < 0 or y2 < 0:
                raise ValueError(
                    f"seal_lines[{idx}] coordinates must be non-negative, got ({p1}, {p2})"
                )
            if p1 == p2:
                raise ValueError(f"seal_lines[{idx}] must have non-zero length, got ({p1}, {p2})")
        return value


class Stage2Config(BaseModel):
    """Stage 2 raster-to-vector cleanup tuning parameters."""

    simplify_epsilon_px: float = Field(gt=0, default=1.5)
    angle_snap_axes_deg: list[float] = Field(default_factory=lambda: [0.0, 45.0, 90.0, 135.0])
    angle_snap_tolerance_deg: float = Field(ge=0.0, le=45.0, default=6.0)
    min_polygon_area_m2: float = Field(gt=0, default=2.0)


class Stage3Config(BaseModel):
    """Stage 3 local OCR and review-threshold parameters."""

    ocr_engine: str = Field(min_length=1, default="rapidocr")
    min_crop_scale: float = Field(ge=1.0, default=3.0)
    ocr_crop_pad_px: int = Field(ge=0, default=4)
    confident_threshold: float = Field(ge=0.0, le=1.0, default=0.80)
    review_threshold: float = Field(ge=0.0, le=1.0, default=0.45)

    @model_validator(mode="after")
    def _check_thresholds(self) -> Stage3Config:
        if self.review_threshold > self.confident_threshold:
            raise ValueError(
                "stage3.review_threshold must be <= stage3.confident_threshold "
                f"({self.review_threshold} > {self.confident_threshold})"
            )
        return self


class Stage4Config(BaseModel):
    """Stage 4 skeletonization and routing graph parameters."""

    min_spur_length_m: float = Field(ge=0.0, default=2.5)
    max_door_snap_dist_m: float = Field(gt=0.0, default=8.0)
    walking_speed_mps: float = Field(gt=0.0, default=1.35)


class VenueConfig(BaseModel):
    """Top-level configuration loaded from ``data/configs/<venue>/config.yaml``."""

    schema_version: str = "1.0.0"
    venue_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    adapter: str = Field(min_length=1)
    meters_per_pixel: float = Field(gt=0)
    geo_anchor: GeoAnchor | None = None
    levels: list[LevelConfig] = Field(min_length=1)
    stage1: Stage1Config = Field(default_factory=Stage1Config)
    stage2: Stage2Config = Field(default_factory=Stage2Config)
    stage3: Stage3Config = Field(default_factory=Stage3Config)
    stage4: Stage4Config = Field(default_factory=Stage4Config)

    @model_validator(mode="after")
    def _check_unique_level_ids(self) -> VenueConfig:
        seen: set[str] = set()
        for level in self.levels:
            if level.level_id in seen:
                raise ValueError(f"Duplicate level_id '{level.level_id}' in VenueConfig")
            seen.add(level.level_id)
        return self

    def get_level(self, level_id: str) -> LevelConfig:
        """Return the level configuration matching ``level_id`` or raise ``KeyError``."""
        for level in self.levels:
            if level.level_id == level_id:
                return level
        available = ", ".join(level.level_id for level in self.levels)
        raise KeyError(
            f"Unknown level_id '{level_id}' for venue '{self.venue_id}'. Available: {available}"
        )


def get_venue_config_path(venue: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """Return the default ``config.yaml`` path for a venue slug."""
    return data_dir / "configs" / venue / "config.yaml"


def load_venue_config(source: str | Path, *, data_dir: Path = DEFAULT_DATA_DIR) -> VenueConfig:
    """Load and validate a ``VenueConfig`` from a venue slug or explicit YAML path."""
    path = Path(source)
    if not isinstance(source, Path) and not path.suffix and not path.exists():
        path = get_venue_config_path(source, data_dir=data_dir)

    if not path.is_file():
        raise FileNotFoundError(f"Venue config file not found: {path}")

    raw_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        raise TypeError(
            f"Expected YAML mapping at root of {path}, got {type(raw_data).__name__}"
        )

    return VenueConfig.model_validate(raw_data)


def _validate_non_negative_point(value: PointPx, field_name: str) -> PointPx:
    x, y = value
    if x < 0 or y < 0:
        raise ValueError(f"{field_name} must be non-negative, got {value}")
    return value


class UnitOverride(BaseModel):
    """Spatial-keyed HITL override for a unit polygon (docs/schema.md §2)."""

    anchor_px: PointPx
    name: str | None = None
    category: str | None = None
    aliases: list[str] = Field(default_factory=list)
    ignore: bool = False
    merge_into: PointPx | None = None
    level_id: str | None = None

    @field_validator("anchor_px")
    @classmethod
    def _check_anchor_px(cls, value: PointPx) -> PointPx:
        return _validate_non_negative_point(value, "anchor_px")

    @field_validator("merge_into")
    @classmethod
    def _check_merge_into(cls, value: PointPx | None) -> PointPx | None:
        if value is None:
            return None
        return _validate_non_negative_point(value, "merge_into")


class MarkerOverride(BaseModel):
    """Spatial-keyed HITL override for an amenity or entrance marker."""

    anchor_px: PointPx
    name: str | None = None
    category: str | None = None
    aliases: list[str] = Field(default_factory=list)
    ignore: bool = False
    level_id: str | None = None

    @field_validator("anchor_px")
    @classmethod
    def _check_anchor_px(cls, value: PointPx) -> PointPx:
        return _validate_non_negative_point(value, "anchor_px")


class SplitLineOverride(BaseModel):
    """Spatial-keyed multi-point wall polyline used to split merged unit polygons."""

    points_px: list[PointPx] = Field(min_length=2)
    level_id: str | None = None

    @field_validator("points_px")
    @classmethod
    def _check_points_px(cls, value: list[PointPx]) -> list[PointPx]:
        for pt in value:
            _validate_non_negative_point(pt, "points_px")
        total_len = sum(
            math.hypot(x2 - x1, y2 - y1) for (x1, y1), (x2, y2) in pairwise(value)
        )
        if total_len < 1.0:
            raise ValueError(
                f"split_lines points_px must have total length >= 1.0 px, got {total_len:.3f}"
            )
        return value


class AddedUnitOverride(BaseModel):
    """Spatial-keyed polygon override adding a missed store or kiosk unit."""

    polygon_px: list[PointPx] = Field(min_length=3)
    name: str | None = None
    category: str = "kiosk"
    aliases: list[str] = Field(default_factory=list)
    level_id: str | None = None

    @field_validator("polygon_px")
    @classmethod
    def _check_polygon_px(cls, value: list[PointPx]) -> list[PointPx]:
        for pt in value:
            _validate_non_negative_point(pt, "polygon_px")
        n = len(value)
        area2 = sum(
            value[i][0] * value[(i + 1) % n][1] - value[(i + 1) % n][0] * value[i][1]
            for i in range(n)
        )
        area_px2 = 0.5 * abs(area2)
        if area_px2 < 4.0:
            raise ValueError(
                f"added_units polygon_px must have area >= 4.0 px^2, got {area_px2:.3f}"
            )
        return value


class FillHoleOverride(BaseModel):
    """Spatial-keyed override that fills/removes an unwanted interior hole ring."""

    anchor_px: PointPx
    level_id: str | None = None

    @field_validator("anchor_px")
    @classmethod
    def _check_anchor_px(cls, value: PointPx) -> PointPx:
        return _validate_non_negative_point(value, "anchor_px")


class VenueOverrides(BaseModel):
    """Top-level model loaded from ``data/configs/<venue>/overrides.yaml``."""

    schema_version: str = "1.0.0"
    venue_id: str = Field(min_length=1)
    units: list[UnitOverride] = Field(default_factory=list)
    amenities: list[MarkerOverride] = Field(default_factory=list)
    entrances: list[MarkerOverride] = Field(default_factory=list)
    split_lines: list[SplitLineOverride] = Field(default_factory=list)
    added_units: list[AddedUnitOverride] = Field(default_factory=list)
    fill_holes: list[FillHoleOverride] = Field(default_factory=list)


def get_venue_overrides_path(venue: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """Return the default ``overrides.yaml`` path for a venue slug."""
    return data_dir / "configs" / venue / "overrides.yaml"


def load_venue_overrides(
    source: str | Path,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> VenueOverrides | None:
    """Load and validate ``overrides.yaml`` if present, returning ``None`` if absent."""
    path = Path(source)
    if not isinstance(source, Path) and not path.suffix and not path.exists():
        path = get_venue_overrides_path(source, data_dir=data_dir)

    if not path.is_file():
        return None

    raw_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw_data is None:
        return None
    if not isinstance(raw_data, dict):
        raise TypeError(
            f"Expected YAML mapping at root of {path}, got {type(raw_data).__name__}"
        )

    return VenueOverrides.model_validate(raw_data)


def save_venue_overrides(
    overrides: VenueOverrides,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """Write ``VenueOverrides`` cleanly to ``data/configs/<venue>/overrides.yaml``."""
    out_path = get_venue_overrides_path(overrides.venue_id, data_dir=data_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = overrides.model_dump(mode="json", exclude_none=True)
    # Keep YAML compact and readable by omitting empty default fields per entry.
    for section in ("units", "amenities", "entrances"):
        cleaned_entries = []
        for entry in payload.get(section, []):
            if not entry.get("aliases"):
                entry.pop("aliases", None)
            if not entry.get("ignore"):
                entry.pop("ignore", None)
            cleaned_entries.append(entry)
        payload[section] = cleaned_entries
    if not payload.get("split_lines"):
        payload.pop("split_lines", None)
    if not payload.get("added_units"):
        payload.pop("added_units", None)
    else:
        for entry in payload["added_units"]:
            if not entry.get("aliases"):
                entry.pop("aliases", None)
    if not payload.get("fill_holes"):
        payload.pop("fill_holes", None)

    out_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return out_path
