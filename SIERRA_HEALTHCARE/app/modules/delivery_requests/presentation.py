"""Scoped, read-only request presentation shared by Healthcare delivery screens.

PO identity is taken from canonical Operations orders. Destination fields never
read Inventory Location/receipt/allocation objects. Stock and coverage arithmetic
remain owned by the existing comparison and coverage services.
"""
from __future__ import annotations

import unicodedata

from .comparison import proposal_comparison, requester_comparison
from .coverage import delivery_response_coverage
from .delivery_timing import delivery_timing_payload
from .lifecycle import delivery_lifecycle


PUBLIC_RESPONSE_STATUSES = frozenset({
    "AWAITING_RESPONSE", "ACCEPTED", "CONVERTED_TO_BOOKING", "UNABLE_TO_SUPPLY",
    "REJECTED", "EXPIRED", "CANCELLED", "CHANGES_REQUESTED",
})


def clean_delivery_location(value):
    """An optional destination, not a Warehouse stock-location identifier."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Enter Delivery Location as text.")
    value = unicodedata.normalize("NFC", value.strip())
    if len(value) > 255 or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value):
        raise ValueError("Delivery Location must be 255 characters or fewer without control characters.")
    return value or None


def _text(value):
    return str(value or "").strip()


def _unique(values):
    return list(dict.fromkeys(text for value in values if (text := _text(value))))


def response_is_public(row):
    from .models import current_cycle_offer
    offer = current_cycle_offer(row)
    return offer is not None and getattr(offer, "status", None) in PUBLIC_RESPONSE_STATUSES


def canonical_po_references(request_row, lines=None):
    """Return exact Sales PO strings, scoped through the visible request lines.

    A full request with no selected lines may still have a canonical Celiac
    header assignment. Do not fall back to a hidden header PO on a partial view.
    Procurement legacy roots are not relabelled as Sales PO numbers.
    """
    parent = getattr(request_row, "request", request_row)
    lines = tuple(request_row.lines if lines is None else lines)
    references = {}
    for line in lines:
        entry = getattr(line, "operations_entry", None)
        order = getattr(entry, "order", None) if entry is not None else None
        if order is not None and _text(order.external_po_number):
            references[int(order.id)] = {"id": str(order.id), "number": str(order.external_po_number)}
    all_lines = tuple(getattr(parent, "lines", ()))
    full_scope = {int(line.id) for line in lines} == {int(line.id) for line in all_lines}
    if not references and full_scope:
        order = getattr(parent, "operations_order", None)
        if order is not None and _text(order.external_po_number):
            references[int(order.id)] = {"id": str(order.id), "number": str(order.external_po_number)}
    return list(references.values())


def destination_context(request_row, lines=None):
    """Distinct destination data; never interpret source racks as delivery points.

    Existing ordinary Sales PO line delivery locations remain genuine saved
    destinations. Celiac/Private requests use their own explicit destination;
    assigning a Celiac PO must not overwrite the requester's delivery site.
    """
    parent = getattr(request_row, "request", request_row)
    lines = tuple(request_row.lines if lines is None else lines)
    entries = [line.operations_entry for line in lines if getattr(line, "operations_entry", None) is not None]
    request_type = getattr(parent, "request_type", "PO_DELIVERY")
    hospital = _text(getattr(parent, "hospital_name", None))
    if not hospital and request_type == "PO_DELIVERY":
        hospital = " · ".join(_unique(
            _text(getattr(entry, "facility_name", None)) or getattr(entry, "hospital", None)
            for entry in entries))
    location = _text(getattr(parent, "delivery_location", None))
    location_source = "request" if location else None
    if not location and request_type == "PO_DELIVERY":
        destinations = _unique(getattr(entry, "delivery_location", None) for entry in entries)
        location = " · ".join(destinations)
        location_source = "sales_po_line" if location else None
    if request_type == "CELIAC":
        area = _text(getattr(getattr(parent, "celiac_area", None), "name", None))
    else:
        area = " · ".join(_unique(getattr(entry, "area", None) for entry in entries))
    return {"hospital_destination": hospital or "Not Recorded",
            "delivery_location": location or "Not Recorded", "area": area or "Not Recorded",
            "delivery_location_recorded": bool(location), "delivery_location_source": location_source}


def recorded_replacement_choice(request_row):
    """Read the original recorded decision, without applying a legacy default.

    Older PO requests stored the decision in request_mode before the explicit
    Boolean was introduced. That saved mode is a real recorded choice. Private
    requests with no Boolean have no recorded decision, even though their
    existing transaction policy permits legacy replacements.
    """
    parent = getattr(request_row, "request", request_row)
    value = getattr(parent, "replacement_allowed", None)
    if value is not None:
        return bool(value)
    if getattr(parent, "request_type", "PO_DELIVERY") != "PRIVATE":
        mode = getattr(parent, "request_mode", None)
        if mode == "REPLACEMENT_ALLOWED":
            return True
        if mode == "ORIGINAL_ONLY":
            return False
    return None


def public_request_comparison(request_row, *, visible_lines=None, suggestions=()):
    """Do not publish a persisted draft's items/batches as a Warehouse reply."""
    lines = tuple(request_row.lines if visible_lines is None else visible_lines)
    visible = response_is_public(request_row)
    offer = getattr(request_row, "offer", None)
    offers = {int(line.delivery_request_line_id): line for line in offer.lines} if visible else {}
    return proposal_comparison(lines, offers, suggestions if visible else ())


def _quantity_summary(coverage, lines):
    """Only total units of one actual requested Item; never mix raw Item units."""
    rows = coverage.get("lines", ())
    if coverage.get("percent") is None or not rows or len({row["item_id"] for row in rows}) != 1:
        return None
    if any(row.get("covered") is None or row.get("uncovered") is None for row in rows):
        return None
    units = {_text(getattr(line, "celiac_uom", None)) for line in lines}
    unit = next(iter(units)) if len(units) == 1 else ""
    requested = str(sum(int(row["requested"]) for row in rows))
    covered = str(sum(int(row["covered"]) for row in rows))
    return {"requested": requested, "covered": covered, "proposed": covered,
            "uncovered": str(sum(int(row["uncovered"]) for row in rows)), "uom": unit}


def delivery_request_presenter(request_row, comparison_groups=None, *, warehouse=False):
    """Present already-authorized request data, with explicit role projection.

    Callers must load the request through its existing scoped query. A supplied
    comparison constrains the visible line set (e.g. schedule Sales scope); it
    cannot promote drafts to public responses or reveal a hidden group basket.
    """
    parent = getattr(request_row, "request", request_row)
    lines = tuple(request_row.lines)
    if comparison_groups is not None:
        comparison_groups = list(comparison_groups)
        visible_ids = {int(original["line"].id) for group in comparison_groups for original in group.get("originals", ())}
        lines = tuple(line for line in lines if int(line.id) in visible_ids)
    public = response_is_public(parent)
    if comparison_groups is None or not public:
        from .suggestions import current_suggestions
        suggestions = current_suggestions(parent.offer, [line.id for line in lines]) if public else ()
        comparisons = public_request_comparison(parent, visible_lines=lines, suggestions=suggestions)
    else:
        comparisons = comparison_groups
    if not warehouse:
        comparisons = requester_comparison(comparisons)
    coverage = delivery_response_coverage(request_row, comparisons, warehouse=warehouse)
    # Presentation-only wording. Canonical percentage/equivalence state is not
    # recomputed here, including the valid per-item non-comparable state.
    if coverage["state"] == "indeterminate" and coverage["text"] != "Per-item coverage":
        coverage = {**coverage, "text": "Coverage Not Calculable — Equivalence Not Defined", "message": ""}
    references = canonical_po_references(request_row, lines)
    request_type = getattr(parent, "request_type", "PO_DELIVERY")
    po_number = " · ".join(reference["number"] for reference in references)
    if not po_number:
        po_number = "Awaiting Warehouse Assignment" if request_type == "CELIAC" else "Not Applicable" if request_type == "PRIVATE" else "Not Recorded"
    timing = delivery_timing_payload(parent)
    if not public:
        timing = {**timing, "proposed": None, "final": None, "choice": None, "reason": None,
                  "response_requested": None, "confirmed_by_id": None, "confirmed_at": None, "changed": False}
    lifecycle = delivery_lifecycle(request_row, warehouse=warehouse)
    replacement_allowed = recorded_replacement_choice(parent)
    breads = getattr(parent, "number_of_breads", None)
    bread_prefix = f"{int(breads):,} breads · " if request_type == "CELIAC" and not warehouse and breads is not None else ""
    return {"id": str(parent.id), "request_ref": parent.request_ref,
            "request_type": request_type, "request_type_label": parent.request_type_label,
            "status": parent.status, "status_label": lifecycle["label"],
            "lifecycle": lifecycle,
            "replacement_allowed": replacement_allowed,
            "replacement_allowed_label": "Not Recorded" if replacement_allowed is None else "Yes" if replacement_allowed else "No",
            "replacement_allowed_state": "unknown" if replacement_allowed is None else "yes" if replacement_allowed else "no",
            "po_references": references, "po_number": po_number,
            **destination_context(request_row, lines), "timing": timing,
            "meals_box_size": f"{bread_prefix}{int(parent.number_of_meals or 0):,} meals · {parent.box_size_label}" if request_type == "CELIAC" else None,
            "meals_box_size_label": "Breads / Meals / Box Size" if bread_prefix else "Meals / Box Size",
            "comparisons": comparisons, "coverage": coverage,
            "quantity_summary": _quantity_summary(coverage, lines), "response_visible": public}
