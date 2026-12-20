"""Stage 1 adapter interface, output validator, and name-based adapter registry.

Every map-style reader implements ``Stage1Adapter`` so Stages 2–5 remain completely
agnostic to whether the source image is a colorful mall directory or a photographed
monochrome campus fire-escape poster (docs/architecture.md §3.1).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

import numpy as np

from maplift.config import VenueConfig
from maplift.models import Stage1Output


class UnknownAdapterError(KeyError):
    """Raised when a requested Stage 1 adapter name is not registered."""

    def __init__(self, name: str, available: list[str]) -> None:
        self.adapter_name = name
        self.available = available
        available_str = ", ".join(available) if available else "(none registered)"
        super().__init__(f"Unknown Stage 1 adapter '{name}'. Registered adapters: {available_str}")


class Stage1Adapter(ABC):
    """Base contract for map-style-specific raster extractors."""

    name: ClassVar[str]

    @abstractmethod
    def extract(self, image_bgr: np.ndarray, config: VenueConfig, level_id: str) -> Stage1Output:
        """Segment separated unit instances, walkable corridors, and marker candidates."""


def validate_stage1_output(output: Stage1Output) -> None:
    """Validate structural invariants of a ``Stage1Output`` object."""
    height, width = output.source_image_shape
    if height <= 0 or width <= 0:
        raise ValueError(
            f"source_image_shape must have positive dimensions, got {output.source_image_shape}"
        )

    if output.unit_instances.shape != output.source_image_shape:
        raise ValueError(
            f"unit_instances shape {output.unit_instances.shape} does not match "
            f"source_image_shape {output.source_image_shape}"
        )
    if output.unit_instances.dtype != np.int32:
        raise ValueError(
            f"unit_instances dtype must be int32, got {output.unit_instances.dtype}"
        )

    if output.corridor_mask.shape != output.source_image_shape:
        raise ValueError(
            f"corridor_mask shape {output.corridor_mask.shape} does not match "
            f"source_image_shape {output.source_image_shape}"
        )
    if output.corridor_mask.dtype != np.uint8:
        raise ValueError(
            f"corridor_mask dtype must be uint8, got {output.corridor_mask.dtype}"
        )

    for key, meta in output.unit_metadata.items():
        if key <= 0:
            raise ValueError(f"unit_metadata keys must be positive instance IDs, got {key}")
        if key != meta.instance_id:
            raise ValueError(
                f"unit_metadata key {key} does not match meta.instance_id {meta.instance_id}"
            )


class AdapterRegistry:
    """Simple name-to-class registry for discovering Stage 1 adapters from config.yaml."""

    def __init__(self) -> None:
        self._adapters: dict[str, type[Stage1Adapter]] = {}

    def register(
        self,
        adapter_cls: type[Stage1Adapter],
        *,
        overwrite: bool = False,
    ) -> type[Stage1Adapter]:
        """Register a ``Stage1Adapter`` subclass under its class ``name`` attribute."""
        adapter_name = getattr(adapter_cls, "name", "")
        if not isinstance(adapter_name, str) or not adapter_name.strip():
            raise ValueError(
                f"{adapter_cls.__name__} must define a non-empty class attribute 'name'"
            )
        if adapter_name in self._adapters and not overwrite:
            raise ValueError(
                f"Stage 1 adapter '{adapter_name}' is already registered "
                f"({self._adapters[adapter_name].__name__})"
            )
        self._adapters[adapter_name] = adapter_cls
        return adapter_cls

    def unregister(self, name: str) -> None:
        """Remove a registered adapter by name if present."""
        self._adapters.pop(name, None)

    def get(self, name: str) -> type[Stage1Adapter]:
        """Return the registered adapter class for ``name`` or raise ``UnknownAdapterError``."""
        try:
            return self._adapters[name]
        except KeyError as exc:
            raise UnknownAdapterError(name, self.list_names()) from exc

    def create(self, name: str) -> Stage1Adapter:
        """Instantiate the registered adapter for ``name``."""
        return self.get(name)()

    def list_names(self) -> list[str]:
        """Return sorted names of all currently registered adapters."""
        return sorted(self._adapters)


DEFAULT_REGISTRY = AdapterRegistry()


def register_adapter(
    adapter_cls: type[Stage1Adapter],
    *,
    overwrite: bool = False,
) -> type[Stage1Adapter]:
    """Register an adapter class on the global ``DEFAULT_REGISTRY``."""
    return DEFAULT_REGISTRY.register(adapter_cls, overwrite=overwrite)


def get_adapter(name: str) -> type[Stage1Adapter]:
    """Look up an adapter class on the global ``DEFAULT_REGISTRY``."""
    return DEFAULT_REGISTRY.get(name)


def create_adapter(name: str) -> Stage1Adapter:
    """Instantiate an adapter by name from the global ``DEFAULT_REGISTRY``."""
    return DEFAULT_REGISTRY.create(name)


def list_adapters() -> list[str]:
    """List sorted adapter names registered on the global ``DEFAULT_REGISTRY``."""
    return DEFAULT_REGISTRY.list_names()
