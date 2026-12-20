"""Swappable Stage 1 raster extractor adapters."""

from maplift.adapters.base import (
    DEFAULT_REGISTRY,
    AdapterRegistry,
    Stage1Adapter,
    UnknownAdapterError,
    create_adapter,
    get_adapter,
    list_adapters,
    register_adapter,
    validate_stage1_output,
)
from maplift.adapters.colored_directory import ColoredDirectoryAdapter, load_image_bgr

__all__ = [
    "DEFAULT_REGISTRY",
    "AdapterRegistry",
    "ColoredDirectoryAdapter",
    "Stage1Adapter",
    "UnknownAdapterError",
    "create_adapter",
    "get_adapter",
    "list_adapters",
    "load_image_bgr",
    "register_adapter",
    "validate_stage1_output",
]
