"""Per-user, per-workspace top Module Launcher presentation settings (0167).

Stored via the established PostgreSQL UserDashboardLayout.ui_preferences owner;
no new table or client-side-only persistence is introduced.
"""
from __future__ import annotations
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save

DEFAULT_POSITION = "CENTER"
DEFAULT_DESIGN = "MODERN"
POSITIONS = frozenset(("LEFT", "CENTER", "RIGHT"))
DESIGNS = frozenset(("CLASSIC", "MODERN"))


def settings(user):
    stored = read(user, "launcher", "trigger")
    position = stored.get("position", DEFAULT_POSITION)
    design = stored.get("design", DEFAULT_DESIGN)
    return {
        "position": position if position in POSITIONS else DEFAULT_POSITION,
        "design": design if design in DESIGNS else DEFAULT_DESIGN,
        "version": int(stored.get("version", 0) or 0),
    }


def write_settings(user, position, design, version):
    if position not in POSITIONS or design not in DESIGNS:
        raise ValueError("Choose a valid launcher position and design.")
    if not isinstance(version, int) or version < 0:
        raise ValueError("Reload My Profile and try again.")
    return save(user, "launcher", "trigger", {"position": position, "design": design}, version)
