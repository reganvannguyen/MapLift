"""Workspace path defaults and future configuration loaders.

Full Pydantic loaders for ``config.yaml`` and spatial-keyed ``overrides.yaml``
will be implemented in Issues #3 and #8.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "data"
