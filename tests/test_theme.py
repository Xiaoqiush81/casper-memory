from __future__ import annotations

import json

from app.models import ThemeDocument
from app.services import theme as theme_service


def test_theme_round_trip_uses_portable_json(tmp_path, monkeypatch):
    target = tmp_path / "theme.json"
    monkeypatch.setattr(theme_service, "THEME_PATH", target)
    document = ThemeDocument.model_validate({
        "version": 1,
        "name": "测试小家",
        "tokens": {
            "background": "#101010",
            "panel": "#202020",
            "panel_soft": "#303030",
            "text": "#f0f0f0",
            "muted": "#a0a0a0",
            "accent": "#ee9877",
            "accent_strong": "#ffb08d",
            "secondary": "#78b8ae",
            "user_bubble": "#e99b79",
            "radius": 21,
        },
    })

    payload = theme_service.save_theme(document)

    assert payload["document"]["name"] == "测试小家"
    assert json.loads(target.read_text(encoding="utf-8"))["tokens"]["radius"] == 21
    assert payload["document"]["custom_css"] == ""
    # Legacy themes without new layout tokens receive safe defaults.
    assert payload["document"]["tokens"]["font_family"] == "sans"
    assert payload["document"]["tokens"]["bubble_style"] == "classic"


def test_theme_custom_style_tokens_round_trip(tmp_path, monkeypatch):
    target = tmp_path / "theme.json"
    monkeypatch.setattr(theme_service, "THEME_PATH", target)
    document = ThemeDocument.model_validate({
        "version": 1,
        "name": "樱雾自定义",
        "custom_css": "/* 樱雾 */\n.user .bubble { border-radius: 20px; }",
        "css_enabled": False,
        "tokens": {
            "background": "#fbf4f6",
            "panel": "#ffffff",
            "panel_soft": "#f4e6ea",
            "text": "#35282d",
            "muted": "#846d75",
            "accent": "#d97895",
            "accent_strong": "#e892ac",
            "secondary": "#7ca8a1",
            "user_bubble": "#df849f",
            "radius": 22,
            "font_family": "rounded",
            "font_size": 16,
            "chat_width": "wide",
            "density": "spacious",
            "bubble_style": "soft",
            "surface_style": "glass",
        },
    })

    payload = theme_service.save_theme(document)
    assert theme_service.load_theme(target) == document
    tokens = payload["document"]["tokens"]
    assert tokens["font_family"] == "rounded"
    assert tokens["font_size"] == 16
    assert tokens["chat_width"] == "wide"
    assert tokens["bubble_style"] == "soft"
    assert tokens["surface_style"] == "glass"
