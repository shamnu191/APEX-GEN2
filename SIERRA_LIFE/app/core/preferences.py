from __future__ import annotations

APPEARANCE_LIGHT = "LIGHT"
APPEARANCE_DARK = "DARK"
APPEARANCE_THEMES = frozenset({APPEARANCE_LIGHT, APPEARANCE_DARK})


def normalize_appearance_theme(value: str | None) -> str:
    raw = str(value or APPEARANCE_LIGHT).strip().upper()
    return raw if raw in APPEARANCE_THEMES else APPEARANCE_LIGHT
