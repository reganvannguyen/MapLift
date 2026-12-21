"""Swappable local OCR engine backends."""

from maplift.ocr.base import (
    DEFAULT_OCR_REGISTRY,
    OCREngine,
    OCRRegistry,
    UnknownOCREngineError,
    create_ocr_engine,
    get_ocr_engine,
    list_ocr_engines,
    register_ocr_engine,
)
from maplift.ocr.rapidocr_engine import RapidOCREngine

__all__ = [
    "DEFAULT_OCR_REGISTRY",
    "OCREngine",
    "OCRRegistry",
    "RapidOCREngine",
    "UnknownOCREngineError",
    "create_ocr_engine",
    "get_ocr_engine",
    "list_ocr_engines",
    "register_ocr_engine",
]
