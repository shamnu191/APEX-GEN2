"""Loss-aware NUPCO parsing for official XLSX input, not stock identity."""
import math
import re


def nupco_identifier(value, number_format="General") -> str:
    if hasattr(value, "value"):
        cell = value
        if getattr(cell, "data_type", "") == "f":
            raise ValueError("NUPCO Code must be a literal identifier, not a formula.")
        number_format, value = getattr(cell, "number_format", "General"), cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("NUPCO Code is required.")
    if isinstance(value, bool):
        raise ValueError("NUPCO Code must be a digit identifier stored as text.")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
            raise ValueError("NUPCO Code must not contain decimal quantities.")
        number = int(value)
        if number < 0 or len(str(number)) > 15:
            raise ValueError("Store long NUPCO codes as Text in Excel to prevent rounding.")
        fmt = str(number_format or "").split(";", 1)[0]
        text = str(number).zfill(len(fmt)) if re.fullmatch(r"0+", fmt) else str(number)
    else:
        text = str(value).strip()
    if len(text) > 160 or not re.fullmatch(r"[0-9]+", text):
        raise ValueError("NUPCO Code must contain digits only; use Text, not scientific notation or a decimal suffix.")
    return text
