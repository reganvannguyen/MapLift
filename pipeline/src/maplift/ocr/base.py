"""Swappable local OCR engine protocol and name-based registry (docs/architecture.md §3.2)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import numpy as np

from maplift.models import OCRCandidate


class UnknownOCREngineError(KeyError):
    """Raised when a requested OCR engine name is not registered."""

    def __init__(self, name: str, available: list[str]) -> None:
        self.engine_name = name
        self.available = available
        available_str = ", ".join(available) if available else "(none registered)"
        super().__init__(f"Unknown OCR engine '{name}'. Registered engines: {available_str}")


@runtime_checkable
class OCREngine(Protocol):
    """Minimal protocol implemented by every local OCR backend."""

    name: str

    def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
        """Run local text detection and recognition on a cropped BGR image."""
        ...


class OCRRegistry:
    """Simple name-to-class registry for selecting OCR backends from config.yaml."""

    def __init__(self) -> None:
        self._engines: dict[str, type[OCREngine]] = {}

    def register(
        self,
        engine_cls: type[OCREngine],
        *,
        overwrite: bool = False,
    ) -> type[OCREngine]:
        """Register an ``OCREngine`` class under its ``name`` attribute."""
        engine_name = getattr(engine_cls, "name", "")
        if not isinstance(engine_name, str) or not engine_name.strip():
            raise ValueError(
                f"{engine_cls.__name__} must define a non-empty class attribute 'name'"
            )
        if engine_name in self._engines and not overwrite:
            raise ValueError(
                f"OCR engine '{engine_name}' is already registered "
                f"({self._engines[engine_name].__name__})"
            )
        self._engines[engine_name] = engine_cls
        return engine_cls

    def unregister(self, name: str) -> None:
        self._engines.pop(name, None)

    def get(self, name: str) -> type[OCREngine]:
        try:
            return self._engines[name]
        except KeyError as exc:
            raise UnknownOCREngineError(name, self.list_names()) from exc

    def create(self, name: str) -> OCREngine:
        return self.get(name)()

    def list_names(self) -> list[str]:
        return sorted(self._engines)


DEFAULT_OCR_REGISTRY = OCRRegistry()


def register_ocr_engine(
    engine_cls: type[OCREngine],
    *,
    overwrite: bool = False,
) -> type[OCREngine]:
    return DEFAULT_OCR_REGISTRY.register(engine_cls, overwrite=overwrite)


def get_ocr_engine(name: str) -> type[OCREngine]:
    return DEFAULT_OCR_REGISTRY.get(name)


def create_ocr_engine(name: str) -> OCREngine:
    return DEFAULT_OCR_REGISTRY.create(name)


def list_ocr_engines() -> list[str]:
    return DEFAULT_OCR_REGISTRY.list_names()
