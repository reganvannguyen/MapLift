"""Local stdlib HTTP server for the MapLift HITL review & scale-calibration UI.

Launched via ``uv run maplift review <venue>`` (zero extra web-framework dependencies).
Supports:
- Color-coded polygon & marker inspection overlaid pixel-for-pixel on the raw floorplan.
- Zoomed-in unit crop previews served straight from the raw image.
- Editing name, category, aliases, ignore, and merge_into -> saved to ``overrides.yaml``.
- 2-click scale calibration ("Ruler") -> updates ``meters_per_pixel`` in ``config.yaml``.
"""

from __future__ import annotations

import json
import math
import re
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np
from pydantic import ValidationError
from shapely.geometry import Polygon

from maplift.adapters import load_image_bgr
from maplift.config import (
    DEFAULT_DATA_DIR,
    REPO_ROOT,
    VenueConfig,
    VenueOverrides,
    get_venue_config_path,
    load_venue_config,
    load_venue_overrides,
    save_venue_overrides,
)
from maplift.debug import render_stage3_debug
from maplift.ocr import OCREngine, create_ocr_engine
from maplift.stages.stage2_vectorize import PixelMetricTransform
from maplift.stages.stage3_labels import (
    LabeledUnit,
    Stage3Output,
    compute_stage3_metrics,
    load_stage3_interim,
    save_stage3_interim,
)
from maplift.stages.stage3_overrides import apply_overrides

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"
_MPP_LINE_RE = re.compile(r"^(\s*meters_per_pixel\s*:\s*)([^\s#]+)(.*)$", re.MULTILINE)


def _encode_png(image_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise RuntimeError("Failed to encode PNG image.")
    return buf.tobytes()


def _unit_polygons_px(
    unit: LabeledUnit,
    tf: PixelMetricTransform,
) -> list[list[list[list[float]]]]:
    """Serialize unit Polygon/MultiPolygon as pixel-space rings ``[poly][ring][pt][x,y]``."""
    parts = [unit.geometry_m] if isinstance(unit.geometry_m, Polygon) else list(unit.geometry_m.geoms)
    out: list[list[list[list[float]]]] = []
    for poly in parts:
        if poly.is_empty:
            continue
        rings: list[list[list[float]]] = []
        ext = [[round(px, 1), round(py, 1)] for x, y, *_ in poly.exterior.coords for px, py in [tf.m_to_px(float(x), float(y))]]
        rings.append(ext)
        for hole in poly.interiors:
            hring = [[round(px, 1), round(py, 1)] for x, y, *_ in hole.coords for px, py in [tf.m_to_px(float(x), float(y))]]
            rings.append(hring)
        out.append(rings)
    return out


class ReviewContext:
    """In-memory state backing the local browser review server for one venue."""

    def __init__(
        self,
        venue: str,
        *,
        data_dir: Path = DEFAULT_DATA_DIR,
        repo_root: Path = REPO_ROOT,
        ocr_engine: OCREngine | None = None,
    ) -> None:
        self.lock = threading.Lock()
        self.data_dir = data_dir
        self.repo_root = repo_root
        self._ocr_engine = ocr_engine
        self.config: VenueConfig = load_venue_config(venue, data_dir=data_dir)
        self.venue_id = self.config.venue_id
        self.config_path = get_venue_config_path(self.venue_id, data_dir=data_dir)

        existing = load_venue_overrides(self.venue_id, data_dir=data_dir)
        self.overrides: VenueOverrides = (
            existing if existing is not None else VenueOverrides(venue_id=self.venue_id)
        )

        self.base_stage3: dict[str, Stage3Output] = {}
        self.active_stage3: dict[str, Stage3Output] = {}
        self.images_bgr: dict[str, np.ndarray] = {}
        self.image_pngs: dict[str, bytes] = {}

        for level in self.config.levels:
            lvl_id = level.level_id
            stage3_out = load_stage3_interim(self.venue_id, lvl_id, data_dir=data_dir)
            img_bgr = load_image_bgr(level.resolve_image_path(repo_root=repo_root))
            self.base_stage3[lvl_id] = stage3_out
            self.active_stage3[lvl_id] = stage3_out
            self.images_bgr[lvl_id] = img_bgr
            self.image_pngs[lvl_id] = _encode_png(img_bgr)

    def _get_ocr_engine(self) -> OCREngine:
        if self._ocr_engine is None:
            self._ocr_engine = create_ocr_engine(self.config.stage3.ocr_engine)
        return self._ocr_engine

    def resolve_level_id(self, requested: str | None) -> str:
        if requested and requested in self.active_stage3:
            return requested
        return self.config.levels[0].level_id

    def build_state_payload(self, level_id: str | None = None) -> dict[str, Any]:
        with self.lock:
            lvl_id = self.resolve_level_id(level_id)
            s3 = self.active_stage3[lvl_id]
            height, width = s3.source_image_shape
            tf = PixelMetricTransform(
                image_height=height,
                image_width=width,
                meters_per_pixel=s3.meters_per_pixel,
            )

            units_payload = [
                {
                    "instance_id": u.instance_id,
                    "kind": u.kind,
                    "category": u.category,
                    "parent_instance_id": u.parent_instance_id,
                    "area_m2": u.area_m2,
                    "label_point_px": [round(u.label_point_px[0], 1), round(u.label_point_px[1], 1)],
                    "polygons_px": _unit_polygons_px(u, tf),
                    "name": u.name,
                    "aliases": list(u.aliases),
                    "confidence": u.confidence,
                    "source": u.source,
                    "review_status": u.review_status,
                    "ocr_rotation_deg": u.ocr_rotation_deg,
                    "ignored": u.ignored,
                }
                for u in s3.units
            ]

            return {
                "venue_id": self.venue_id,
                "venue_name": self.config.name,
                "level_id": lvl_id,
                "levels": [
                    {"level_id": lv.level_id, "name": lv.name, "short_name": lv.short_name}
                    for lv in self.config.levels
                ],
                "image_width": width,
                "image_height": height,
                "meters_per_pixel": self.config.meters_per_pixel,
                "units": units_payload,
                "entrances": [
                    {
                        "x_px": m.x_px,
                        "y_px": m.y_px,
                        "kind": m.kind,
                        "confidence": m.confidence,
                        "label_hint": m.label_hint,
                    }
                    for m in s3.entrances
                ],
                "pois": [
                    {
                        "x_px": m.x_px,
                        "y_px": m.y_px,
                        "kind": m.kind,
                        "confidence": m.confidence,
                        "label_hint": m.label_hint,
                    }
                    for m in s3.pois
                ],
                "overrides": self.overrides.model_dump(mode="json"),
                "metrics": compute_stage3_metrics(s3),
            }

    def render_unit_crop_png(self, level_id: str | None, instance_id: int) -> bytes:
        with self.lock:
            lvl_id = self.resolve_level_id(level_id)
            s3 = self.active_stage3[lvl_id]
            img = self.images_bgr[lvl_id]
            unit = next((u for u in s3.units if u.instance_id == instance_id), None)
            if unit is None:
                raise KeyError(f"Unknown unit instance_id={instance_id}")

            img_h, img_w = img.shape[:2]
            tf = PixelMetricTransform(
                image_height=img_h,
                image_width=img_w,
                meters_per_pixel=s3.meters_per_pixel,
            )
            min_x_m, min_y_m, max_x_m, max_y_m = unit.geometry_m.bounds
            x_l, y_b = tf.m_to_px(min_x_m, min_y_m)
            x_r, y_t = tf.m_to_px(max_x_m, max_y_m)
            pad = 24
            x0 = max(0, math.floor(min(x_l, x_r)) - pad)
            y0 = max(0, math.floor(min(y_t, y_b)) - pad)
            x1 = min(img_w, math.ceil(max(x_l, x_r)) + pad)
            y1 = min(img_h, math.ceil(max(y_t, y_b)) + pad)

            crop = img[y0:y1, x0:x1].copy()
            # Draw a crisp subtle outline showing which polygon is selected.
            for poly_rings in _unit_polygons_px(unit, tf):
                for ring in poly_rings:
                    pts = np.rint(np.asarray(ring, dtype=np.float64) - np.array([x0, y0])).astype(
                        np.int32
                    )
                    cv2.polylines(crop, [pts], True, (220, 95, 25), 1, cv2.LINE_AA)

            short_side = max(1, min(crop.shape[0], crop.shape[1]))
            if short_side < 220:
                scale = min(3.0, 220.0 / short_side)
                crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            return _encode_png(crop)

    def save_overrides_and_apply(self, raw_payload: dict[str, Any]) -> dict[str, Any]:
        payload = dict(raw_payload)
        payload.setdefault("venue_id", self.venue_id)
        overrides = VenueOverrides.model_validate(payload)
        saved_path = save_venue_overrides(overrides, data_dir=self.data_dir)
        needs_ocr = bool(overrides.split_lines) or any(
            not (a.name and a.name.strip()) for a in overrides.added_units
        )
        ocr_engine = self._get_ocr_engine() if needs_ocr else None

        warnings: list[str] = []
        multi_level = len(self.config.levels) > 1
        with self.lock:
            self.overrides = overrides
            for level in self.config.levels:
                lvl_id = level.level_id
                updated, report = apply_overrides(
                    self.base_stage3[lvl_id],
                    overrides,
                    image_bgr=self.images_bgr[lvl_id],
                    config=self.config,
                    ocr_engine=ocr_engine,
                )
                self.active_stage3[lvl_id] = updated
                warnings.extend(report.warnings)
                save_stage3_interim(updated, data_dir=self.data_dir)
                render_stage3_debug(
                    updated,
                    self.images_bgr[lvl_id],
                    data_dir=self.data_dir,
                    multi_level=multi_level,
                )

        return {
            "saved_path": str(saved_path),
            "warnings": warnings,
            "state": self.build_state_payload(),
        }

    def calibrate_scale(
        self,
        p1_px: tuple[float, float],
        p2_px: tuple[float, float],
        distance_m: float,
    ) -> dict[str, Any]:
        if distance_m <= 0:
            raise ValueError("Real-world distance_m must be greater than 0.")
        px_dist = math.hypot(p2_px[0] - p1_px[0], p2_px[1] - p1_px[1])
        if px_dist < 1.0:
            raise ValueError("Selected points must be at least 1 pixel apart.")

        new_mpp = round(distance_m / px_dist, 6)
        text = self.config_path.read_text(encoding="utf-8")
        if not _MPP_LINE_RE.search(text):
            raise ValueError(f"Could not find 'meters_per_pixel:' line in {self.config_path}")
        updated_text = _MPP_LINE_RE.sub(rf"\g<1>{new_mpp}\g<3>", text, count=1)
        self.config_path.write_text(updated_text, encoding="utf-8")

        reloaded_cfg = load_venue_config(self.config_path, data_dir=self.data_dir)
        with self.lock:
            self.config = reloaded_cfg

        return {
            "meters_per_pixel": reloaded_cfg.meters_per_pixel,
            "pixel_distance": round(px_dist, 2),
            "config_path": str(self.config_path),
        }


def _make_handler(context: ReviewContext) -> type[BaseHTTPRequestHandler]:
    class _ReviewHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal output quiet unless debugging.
            _ = format, args

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise TypeError("Expected JSON object body.")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            level_id = qs.get("level_id", [None])[0]

            if parsed.path in ("/", "/index.html"):
                html_bytes = INDEX_HTML_PATH.read_bytes()
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_bytes)
                return

            if parsed.path == "/api/state":
                self._send_json(HTTPStatus.OK, context.build_state_payload(level_id))
                return

            if parsed.path == "/api/image":
                lvl = context.resolve_level_id(level_id)
                self._send_bytes(HTTPStatus.OK, "image/png", context.image_pngs[lvl])
                return

            if parsed.path.startswith("/api/crop/"):
                id_str = parsed.path.removeprefix("/api/crop/").strip("/")
                try:
                    instance_id = int(id_str)
                    png = context.render_unit_crop_png(level_id, instance_id)
                except (ValueError, KeyError) as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return
                self._send_bytes(HTTPStatus.OK, "image/png", png)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                body = self._read_json_body()
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return

            if parsed.path == "/api/overrides":
                try:
                    result = context.save_overrides_and_apply(body)
                except (ValueError, TypeError, ValidationError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return

            if parsed.path == "/api/calibrate-scale":
                try:
                    p1 = (float(body["p1_px"][0]), float(body["p1_px"][1]))
                    p2 = (float(body["p2_px"][0]), float(body["p2_px"][1]))
                    dist_m = float(body["distance_m"])
                    result = context.calibrate_scale(p1, p2, dist_m)
                except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {parsed.path}"})

    return _ReviewHandler


def create_review_server(
    venue: str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
    ocr_engine: OCREngine | None = None,
) -> tuple[ThreadingHTTPServer, ReviewContext]:
    """Create a configured ``ThreadingHTTPServer`` ready to serve the HITL review UI."""
    context = ReviewContext(
        venue,
        data_dir=data_dir,
        repo_root=repo_root,
        ocr_engine=ocr_engine,
    )
    server = ThreadingHTTPServer((host, port), _make_handler(context))
    return server, context


def serve_review_ui(
    venue: str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    data_dir: Path = DEFAULT_DATA_DIR,
    repo_root: Path = REPO_ROOT,
) -> None:
    """Start the local HITL review workbench and block until Ctrl+C."""
    server, _ctx = create_review_server(
        venue,
        host=host,
        port=port,
        data_dir=data_dir,
        repo_root=repo_root,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"[maplift review] Serving '{venue}' at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[maplift review] Shutting down.")
    finally:
        server.server_close()
