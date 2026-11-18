"""Shared bounded XLSX input rules. No database writes, formulas or new ledger."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_header_key
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
import math
import re
import zipfile

MAX_XLSX_BYTES = 10 * 1024 * 1024
MAX_XLSX_ROWS = 10000
MAX_XLSX_COLUMNS = 64
MAX_EXPANDED_BYTES = 160 * 1024 * 1024
BATCH_SIZE = 500


def chunks(values, size=BATCH_SIZE):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def checked_xlsx(data: bytes, *, max_bytes=MAX_XLSX_BYTES, max_expanded_bytes=MAX_EXPANDED_BYTES) -> bytes:
    if not data or len(data) > max_bytes:
        raise ValueError(f"Choose a non-empty XLSX file no larger than {max_bytes // (1024*1024)} MB.")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 2048 or sum(e.file_size for e in entries) > max_expanded_bytes:
                raise ValueError("Workbook exceeds the safe expanded-size limit.")
            names = {e.filename for e in entries}
            if len(names) != len(entries):
                raise ValueError("Duplicate workbook archive entries are not accepted.")
            if "xl/workbook.xml" not in names:
                raise ValueError("Choose a valid .xlsx workbook.")
            if any("externalLinks/" in n or n.endswith("vbaProject.bin") for n in names):
                raise ValueError("External workbook links and macros are not accepted.")
            if any(e.flag_bits & 1 for e in entries):
                raise ValueError("Encrypted workbooks are not accepted.")
            # OOXML does not require DTD/entity declarations. Reject them before
            # XML parsing, without depending on optional parser hardening on the
            # deployment host. Stream within the expanded-archive cap above.
            for entry in entries:
                if not entry.filename.lower().endswith((".xml", ".rels")):
                    continue
                tail = b""
                with archive.open(entry) as part:
                    while True:
                        chunk = part.read(65536)
                        if not chunk:
                            break
                        probe = tail + chunk.replace(b"\x00", b"").upper()
                        if b"<!DOCTYPE" in probe or b"<!ENTITY" in probe:
                            raise ValueError("XML DTD/entity declarations are not accepted in workbooks.")
                        tail = probe[-32:]
    except zipfile.BadZipFile as exc:
        raise ValueError("Choose a valid .xlsx workbook.") from exc
    return data


def literal(cell, label="Value"):
    if getattr(cell, "data_type", None) == "f":
        raise ValueError(f"{label} must be a literal value, not an Excel formula.")
    return getattr(cell, "value", cell)


def identifier(value, label="Identifier", *, max_length=160, required=False):
    cell = value if hasattr(value, "value") else None
    raw = literal(value, label) if cell is not None else value
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if required:
            raise ValueError(f"{label} is required.")
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{label} must be an identifier, not Yes/No.")
    if isinstance(raw, (int, float, Decimal)):
        number = Decimal(str(raw))
        if not number.is_finite() or number < 0 or number != number.to_integral_value():
            raise ValueError(f"{label} must be text or a whole-number identifier.")
        text = str(int(number))
        if len(text) > 15:
            raise ValueError(f"{label} exceeds Excel numeric precision; enter it as Text.")
        fmt = str(getattr(cell, "number_format", "General") or "").split(";", 1)[0]
        if re.fullmatch(r"0+", fmt):
            text = text.zfill(len(fmt))
    else:
        text = str(raw).strip()
    if len(text) > max_length or any(ord(c) < 32 for c in text):
        raise ValueError(f"{label} must contain at most {max_length} readable characters.")
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?[eE][+-]?\d+", text):
        raise ValueError(f"{label} is scientific notation; use the original text identifier.")
    return text


def money(value, label="Value", quantum=Decimal("0.001")):
    raw = literal(value, label) if hasattr(value, "value") else value
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{label} must be a non-negative amount.")
    try:
        number = Decimal(str(raw).strip().replace(",", ""))
        if not number.is_finite() or number < 0 or number > Decimal("999999999999999.999"):
            raise ValueError(f"{label} is outside the supported monetary range.")
        return number.quantize(quantum, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f"{label} must be a valid monetary value.") from exc


def excel_date(value, label="Date"):
    raw = literal(value, label) if hasattr(value, "value") else value
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    try:
        # Explicit ISO is accepted; ambiguous day/month text is never guessed.
        return date.fromisoformat(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"{label} must be an Excel date or YYYY-MM-DD.") from exc


def normalized_header(value):
    return quantity_header_key(str(value or "").replace("_", " ").replace("*", ""))


def error_record(row, field, value, message, expected=""):
    return {"row": int(row), "column": str(field), "field": str(field),
            "value": str(value if value is not None else "")[:240],
            "reason": str(message), "message": str(message), "expected": str(expected)[:240]}
