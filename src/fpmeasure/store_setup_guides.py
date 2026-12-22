"""Safe setup choices shared by owner API and MCP; never provider authority."""

import json
from importlib.resources import files
from pathlib import Path

from fpmeasure.service import ServiceError


def provider_guide(provider):
    if provider not in ("app_store", "google_play"):
        raise ServiceError("Unsupported report provider")
    root = files("fpmeasure").joinpath("store_guides")
    if not root.joinpath(provider + ".json").is_file():
        root = Path(__file__).resolve().parents[2] / "packages/installtally-ai-plugin/guides"
    return json.loads(root.joinpath(provider + ".json").read_text())


def setup_methods():
    return [
        {"id": "assisted", "label": "Set it up for me", "available": False,
         "reason": "Assisted provider-console setup is not implemented or live-verified yet."},
        {"id": "existing", "label": "I already have access", "available": True, "reason": None},
        {"id": "guided", "label": "Guide me step by step", "available": True, "reason": None},
    ]
