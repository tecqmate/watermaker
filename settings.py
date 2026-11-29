"""JSON-backed GUI settings shared with external front-ends (for example VB6).

``settings.example.json`` is the documented template.  The active file is
``settings.json`` next to this module; the Python GUI saves it on exit and an
external GUI can read or write the same file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SETTINGS_PATH = ROOT / "settings.json"
TEMPLATE_PATH = ROOT / "settings.example.json"


def default_settings() -> dict[str, Any]:
    """Return the shipped defaults from ``settings.example.json``."""
    try:
        data = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Load settings, falling back to defaults for missing/invalid values."""
    target = path or SETTINGS_PATH
    data = default_settings()
    if not target.is_file():
        return data
    try:
        user = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return data
    if not isinstance(user, dict):
        return data

    if isinstance(user.get("operation"), str):
        data["operation"] = user["operation"]
    for key in ("python_exe", "project_dir"):
        if isinstance(user.get(key), str):
            data[key] = user[key]

    common = data.setdefault("common", {})
    saved_common = user.get("common")
    if isinstance(saved_common, dict):
        for key, value in saved_common.items():
            if key in common:
                common[key] = value

    specific = data.setdefault("specific", {})
    saved_specific = user.get("specific")
    if isinstance(saved_specific, dict):
        for operation, values in saved_specific.items():
            if operation in specific and isinstance(values, dict):
                for key, value in values.items():
                    if key in specific[operation]:
                        specific[operation][key] = value
    return data


def save_settings(data: dict[str, Any], path: Path | None = None) -> None:
    """Persist settings as readable JSON."""
    target = path or SETTINGS_PATH
    target.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
