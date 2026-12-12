from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..config import ROOT
from ..models import ThemeDocument

THEME_PATH = ROOT / "config" / "theme.json"
DEFAULT_THEME = ROOT / "config" / "theme.default.json"


def _ensure_theme_file(path: Path | None = None) -> Path:
    path = path or THEME_PATH
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEFAULT_THEME.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def load_theme(path: Path | None = None) -> ThemeDocument:
    target = _ensure_theme_file(path)
    return ThemeDocument.model_validate_json(target.read_text(encoding="utf-8"))


def theme_payload() -> dict[str, Any]:
    return {"path": str(THEME_PATH), "document": load_theme().model_dump()}


def save_theme(document: ThemeDocument) -> dict[str, Any]:
    THEME_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = THEME_PATH.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(document.model_dump(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, THEME_PATH)
    return theme_payload()
