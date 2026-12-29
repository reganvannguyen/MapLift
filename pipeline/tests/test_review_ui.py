"""Tests for the local HITL review HTTP server and 2-click scale calibration endpoint."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest
from shapely.geometry import box

from maplift.config import load_venue_config, load_venue_overrides
from maplift.models import OCRCandidate
from maplift.review import create_review_server
from maplift.stages.stage3_labels import LabeledUnit, Stage3Output, save_stage3_interim


def _setup_review_venue(tmp_path: Path) -> str:
    img = np.full((180, 260, 3), 243, dtype=np.uint8)
    cv2.rectangle(img, (20, 40), (100, 120), (138, 115, 84), -1)
    cv2.putText(img, "SC", (42, 86), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    img_path = tmp_path / "syn.png"
    cv2.imwrite(str(img_path), img)

    venue = "syn-rev"
    cfg_dir = tmp_path / "configs" / venue
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.yaml").write_text(
        f"""schema_version: "1.0.0"
venue_id: "{venue}"
name: "Synthetic Review Mall"
adapter: "colored_directory"

# Keep this comment intact during ruler calibration
meters_per_pixel: 0.5

levels:
  - level_id: "syn-rev-l1"
    name: "Main Floor"
    short_name: "L1"
    image: "{img_path}"
""",
        encoding="utf-8",
    )

    s3 = Stage3Output(
        venue_id=venue,
        level_id="syn-rev-l1",
        source_image_shape=(180, 260),
        meters_per_pixel=0.5,
        bounds_m=(0.0, 0.0, 130.0, 90.0),
        units=[
            LabeledUnit(
                instance_id=1,
                kind="anchor",
                category="anchor",
                parent_instance_id=None,
                area_m2=1600.0,
                geometry_m=box(10.0, 30.0, 50.0, 70.0),  # x_px [20, 100], y_px [40, 120]
                label_point_m=(30.0, 50.0),
                label_point_px=(60.0, 80.0),
                name="SpOrtChek",
                confidence=0.68,
                source="ocr",
                review_status="needs_review",
            )
        ],
        corridor_geometry_m=box(0.0, 0.0, 130.0, 90.0),
        entrances=[],
        pois=[],
    )
    save_stage3_interim(s3, data_dir=tmp_path)
    return venue


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_review_server_endpoints_and_scale_ruler(tmp_path: Path) -> None:
    venue = _setup_review_venue(tmp_path)

    class _MockOCR:
        name = "mock"

        def recognize(self, crop_bgr: np.ndarray) -> list[OCRCandidate]:
            _ = crop_bgr
            return [OCRCandidate(text="Split Store", confidence=0.92, bbox_px=(0, 0, 20, 10))]

    server, _ctx = create_review_server(
        venue,
        port=0,
        data_dir=tmp_path,
        repo_root=tmp_path,
        ocr_engine=_MockOCR(),
    )
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # HTML index
        with urllib.request.urlopen(f"{base_url}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "MapLift" in html
            assert "verifyBtn" in html
            assert "applyNextBtn" not in html
            assert "filterBar" in html
            assert "storeSidebar" in html
            assert "expandSidebarBtn" in html
            assert "conf-bar" in html
            assert "storeSearchInput" in html
            assert "storeSortSelect" in html
            assert "help-tip" in html
            assert "prevBtn" in html
            assert "editMapBtn" in html
            assert "editRibbon" in html
            assert "ribbon-btn" in html
            assert "ribbonUndoBtn" in html
            assert "ribbonRedoBtn" in html
            assert "activeEditToolBadge" in html
            assert "rightInspector" in html
            assert "storeSidebarContent" in html
            assert "collapseEditSidebarBtn" in html
            assert "editMapCard" in html
            assert "stagedChangesSection" in html
            assert "ignoredList" in html
            assert "mergeList" in html
            assert "holeList" in html
            assert "removeClickModeBtn" in html
            assert "removeBoxModeBtn" in html
            assert "fill_holes" in html
            assert "renderStagedChanges" in html
            assert "focusPointPx" in html
            assert "Fix Boundaries" in html
            assert "Split Store" in html
            assert "Merge Stores" in html
            assert "Add Missing" in html
            assert "Add Store" in html
            assert "snapToggle" in html
            assert "toolWallBtn" in html
            assert "toolStoreBtn" in html
            assert "storeShapeBoxBtn" in html
            assert "storeShapePolyBtn" in html
            assert "addedStoreEditor" in html
            assert "doneNamingStoreBtn" in html
            assert "newStoreName" in html
            assert "newStoreCategory" in html
            assert "storeFinishBtn" in html
            assert "toolPinBtn" in html
            assert "newPinName" in html
            assert "newPinCategory" in html
            assert "angleBadge" in html
            assert "toolRemoveBtn" in html
            assert "toolMergeBtn" in html
            assert "splitWallBtn" not in html

        # State JSON
        with urllib.request.urlopen(f"{base_url}/api/state") as resp:
            assert resp.status == 200
            state = json.loads(resp.read().decode("utf-8"))
            assert state["venue_id"] == venue
            assert state["meters_per_pixel"] == pytest.approx(0.5)
            assert len(state["units"]) == 1
            assert state["units"][0]["polygons_px"]

        # Raw image & zoomed crop PNGs
        for endpoint in ("/api/image", "/api/crop/1"):
            with urllib.request.urlopen(f"{base_url}{endpoint}") as resp:
                assert resp.status == 200
                assert resp.read(8) == b"\x89PNG\r\n\x1a\n"

        # Save overrides.yaml
        status, res = _post_json(
            f"{base_url}/api/overrides",
            {
                "venue_id": venue,
                "units": [
                    {
                        "anchor_px": [60.0, 80.0],
                        "name": "Sport Chek",
                        "category": "anchor",
                        "aliases": ["SportChek"],
                    }
                ],
                "amenities": [],
                "entrances": [],
            },
        )
        assert status == 200
        assert res["state"]["units"][0]["name"] == "Sport Chek"
        assert res["state"]["units"][0]["review_status"] == "verified"

        ovr = load_venue_overrides(venue, data_dir=tmp_path)
        assert ovr is not None and ovr.units[0].name == "Sport Chek"

        # 2-click scale calibration ruler
        status, cal = _post_json(
            f"{base_url}/api/calibrate-scale",
            {"p1_px": [0, 0], "p2_px": [200, 0], "distance_m": 50.0},
        )
        assert status == 200
        assert cal["meters_per_pixel"] == pytest.approx(0.25)
        assert load_venue_config(venue, data_dir=tmp_path).meters_per_pixel == pytest.approx(0.25)
        cfg_text = (tmp_path / "configs" / venue / "config.yaml").read_text(encoding="utf-8")
        assert "# Keep this comment intact during ruler calibration" in cfg_text

        # Invalid distance rejected
        status, err = _post_json(
            f"{base_url}/api/calibrate-scale",
            {"p1_px": [0, 0], "p2_px": [200, 0], "distance_m": 0.0},
        )
        assert status == 400
        assert "greater than 0" in err["error"]

        # Split wall polyline via POST /api/overrides cuts unit into 2 pieces & persists YAML
        status, split_res = _post_json(
            f"{base_url}/api/overrides",
            {
                "venue_id": venue,
                "units": [],
                "amenities": [],
                "entrances": [],
                "split_lines": [{"points_px": [[60.0, 35.0], [60.0, 125.0]]}],
            },
        )
        assert status == 200
        assert len(split_res["state"]["units"]) == 2
        assert all(u["name"] == "Split Store" for u in split_res["state"]["units"])
        reloaded_ovr = load_venue_overrides(venue, data_dir=tmp_path)
        assert reloaded_ovr is not None and len(reloaded_ovr.split_lines) == 1

        # Add brand-new entrance and amenity pins via POST /api/overrides
        status, pin_res = _post_json(
            f"{base_url}/api/overrides",
            {
                "venue_id": venue,
                "units": [],
                "amenities": [
                    {
                        "anchor_px": [180.0, 90.0],
                        "name": "Restrooms",
                        "category": "restroom",
                        "ignore": False,
                    }
                ],
                "entrances": [
                    {
                        "anchor_px": [12.0, 90.0],
                        "name": "Pear Entrance",
                        "category": "entrance",
                        "ignore": False,
                    }
                ],
                "split_lines": [],
            },
        )
        assert status == 200
        assert any(p["label_hint"] == "Restrooms" and p["kind"] == "restroom" for p in pin_res["state"]["pois"])
        assert any(
            e["label_hint"] == "Pear Entrance" and e["kind"] == "entrance"
            for e in pin_res["state"]["entrances"]
        )
        pin_ovr = load_venue_overrides(venue, data_dir=tmp_path)
        assert pin_ovr is not None
        assert len(pin_ovr.amenities) == 1 and pin_ovr.amenities[0].name == "Restrooms"
        assert len(pin_ovr.entrances) == 1 and pin_ovr.entrances[0].name == "Pear Entrance"

        # Add a missed kiosk store polygon via POST /api/overrides (Phantom Guard)
        status, add_res = _post_json(
            f"{base_url}/api/overrides",
            {
                "venue_id": venue,
                "units": [],
                "amenities": [],
                "entrances": [],
                "split_lines": [],
                "added_units": [
                    {
                        "polygon_px": [[140.0, 60.0], [160.0, 60.0], [160.0, 80.0], [140.0, 80.0]],
                        "name": "Phantom Guard",
                        "category": "kiosk",
                    }
                ],
            },
        )
        assert status == 200
        assert len(add_res["state"]["units"]) == 2
        pg = next(u for u in add_res["state"]["units"] if u["name"] == "Phantom Guard")
        assert pg["kind"] == "kiosk"
        assert pg["review_status"] == "verified"
        add_ovr = load_venue_overrides(venue, data_dir=tmp_path)
        assert add_ovr is not None and len(add_ovr.added_units) == 1
        assert add_ovr.added_units[0].name == "Phantom Guard"

        # Fill a hole override persists cleanly via POST /api/overrides
        status, hole_res = _post_json(
            f"{base_url}/api/overrides",
            {
                "venue_id": venue,
                "units": [],
                "amenities": [],
                "entrances": [],
                "split_lines": [],
                "added_units": [],
                "fill_holes": [{"anchor_px": [55.0, 75.0]}],
            },
        )
        assert status == 200
        hole_ovr = load_venue_overrides(venue, data_dir=tmp_path)
        assert hole_ovr is not None and len(hole_ovr.fill_holes) == 1
        assert hole_ovr.fill_holes[0].anchor_px == (55.0, 75.0)
        assert hole_res["state"]["overrides"]["fill_holes"] == [
            {"anchor_px": [55.0, 75.0], "level_id": None}
        ]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
