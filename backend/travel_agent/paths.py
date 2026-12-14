"""Paths shared by the pipeline and API."""

from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = BACKEND_ROOT.parent
HCM_BOUNDARIES = Path(__file__).resolve().parent / "shared" / "administrative_boundaries" / "hcm_administrative_boundaries.jsonl"
POI_CATALOGUE = BACKEND_ROOT / "data" / "pois.mongo.jsonl"


def env_path() -> Path:
    local = BACKEND_ROOT / ".env"
    workspace = WORKSPACE_ROOT / ".env"
    return workspace if not local.is_file() and workspace.is_file() else local
