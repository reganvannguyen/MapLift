"""RapidOCR (PaddleOCR PP-OCRv4 over ONNX Runtime) backend implementation."""

from __future__ import annotations

from typing import Any

import numpy as np

from maplift.models import OCRCandidate
from maplift.ocr.base import register_ocr_engine


@register_ocr_engine
class RapidOCREngine:
    """Offline local OCR backend using ``rapidocr-onnxruntime`` (PP-OCRv4 weights)."""

    name: str = "rapidocr"

    def __init__(self) -> None:
        self._engine: Any | None = None

    def _get_engine(self) -> Any:
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
        if crop_bgr.size == 0 or crop_bgr.shape[0] < 4 or crop_bgr.shape[1] < 4:
            return []

        raw_results, _elapsed = self._get_engine()(crop_bgr)
        if not raw_results:
            return []

        candidates: list[OCRCandidate] = []
        for quad, text, score in raw_results:
            cleaned = str(text).strip()
            if not cleaned:
                continue
            pts = np.asarray(quad, dtype=np.float64)
            x1 = round(float(pts[:, 0].min()))
            y1 = round(float(pts[:, 1].min()))
            x2 = round(float(pts[:, 0].max()))
            y2 = round(float(pts[:, 1].max()))
            conf = max(0.0, min(1.0, float(score)))
            candidates.append(
                OCRCandidate(
                    text=cleaned,
                    confidence=round(conf, 4),
                    bbox_px=(x1, y1, x2, y2),
                )
            )
        return candidates
