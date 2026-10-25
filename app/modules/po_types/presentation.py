"""Pure validation and shared presentation. Never accept arbitrary CSS."""
from __future__ import annotations
import re
import unicodedata

class POTypeValidationError(ValueError):
    pass


def normalize_name(value) -> str:
    name = unicodedata.normalize("NFC", str(value or "").strip())
    if not name or len(name) > 120:
        raise POTypeValidationError("PO Type Name is required and must be at most 120 characters.")
    if any(unicodedata.category(c) in {"Cc", "Cs"} for c in name):
        raise POTypeValidationError("PO Type Name cannot contain control characters.")
    return name


def normalize_color(value) -> str:
    color = str(value or "").strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", color):
        color = "#" + "".join(c * 2 for c in color[1:])
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise POTypeValidationError("Background Color must be a valid HEX value, such as #E8F3FF.")
    return color.upper()


def foreground_for(background: str) -> str:
    color = normalize_color(background)
    def linear(value):
        s = value / 255
        return s / 12.92 if s <= .04045 else ((s + .055) / 1.055) ** 2.4
    r, g, b = (linear(int(color[n:n+2], 16)) for n in (1, 3, 5))
    luminance = .2126*r + .7152*g + .0722*b
    black_contrast = (luminance + .05) / .05
    white_contrast = 1.05 / (luminance + .05)
    return "#000000" if black_contrast >= white_contrast else "#FFFFFF"


def row_style(po_type) -> str:
    if po_type is None:
        return ""
    try:
        background = normalize_color(po_type.background_color)
    except (POTypeValidationError, AttributeError):
        return ""  # corrupt display metadata must not become executable CSS
    return f"--po-type-bg:{background};--po-type-fg:{foreground_for(background)};"


def parse_type_id(value) -> int | None:
    raw = str(value if value is not None else "").strip()
    if not raw:
        return None
    if len(raw) > 19 or not re.fullmatch(r"[1-9][0-9]*", raw) or int(raw) > 9223372036854775807:
        raise POTypeValidationError("Select a valid PO Type from Master Data.")
    return int(raw)


class ColoredRow(list):
    """Optional report metadata; values remain the same flat row iterable."""
    def __init__(self, values, po_type=None):
        super().__init__(values)
        self.excel_background = None
        self.excel_foreground = None
        if po_type is not None:
            self.excel_background = normalize_color(po_type.background_color)
            self.excel_foreground = foreground_for(self.excel_background)
