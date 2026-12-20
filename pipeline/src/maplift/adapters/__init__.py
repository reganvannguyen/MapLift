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

__all__ = [
    "DEFAULT_REGISTRY",
    "AdapterRegistry",
    "Stage1Adapter",
    "UnknownAdapterError",
    "create_adapter",
    "get_adapter",
    "list_adapters",
    "register_adapter",
    "validate_stage1_output",
]
