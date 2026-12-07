"""Requested and Warehouse-confirmed business dates for one canonical DRQ.

Date windows are header information, never daily schedule generators. Historical
NULL values remain unknown. Only a finalized offer supplies final schedule dates.
"""
from __future__ import annotations

from datetime import date
import re
import unicodedata


class DeliveryTimingError(ValueError):
    status_code = 400


def parse_delivery_window(value, *, label="Requested Delivery"):
    if (not isinstance(value, dict) or not isinstance(value.get("mode"), str)
            or value.get("mode") not in {"SINGLE", "RANGE"}):
        raise DeliveryTimingError(f"Select Single Date or Date Range for {label}.")
    mode = value["mode"]

    def parsed(raw, name):
        if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            raise DeliveryTimingError(f"Enter a valid {name} date.")
        try:
            return date.fromisoformat(raw)
        except ValueError:
            raise DeliveryTimingError(f"Enter a valid {name} date.") from None

    first = parsed(value.get("from"), label if mode == "SINGLE" else label + " From")
    last = parsed(value.get("to"), label + " To") if mode == "RANGE" else first
    if mode == "SINGLE" and value.get("to") not in (None, "", first.isoformat()):
        raise DeliveryTimingError(f"{label} Single Date cannot contain a different end date.")
    if first > last:
        raise DeliveryTimingError(f"{label} From must not be after To.")
    if label == "Requested Delivery":
        from apex_runtime.business_dates import planned
        try:
            planned(first,label,optional=False);planned(last,label,optional=False)
        except ValueError as error:raise DeliveryTimingError(str(error)) from None
    return {"mode": mode, "from": first, "to": last}


def requested_delivery_input(payload):
    """One input contract for JSON clients and existing ordinary HTML forms."""
    if isinstance(payload.get("requested_delivery"), dict):
        return payload["requested_delivery"]
    return {"mode": payload.get("requested_delivery_mode"),
            "from": payload.get("requested_delivery_from"),
            "to": payload.get("requested_delivery_to")}


def apply_requested_delivery(row, window):
    row.requested_delivery_mode = window["mode"]
    row.requested_delivery_from = window["from"]
    row.requested_delivery_to = window["to"]


def _window(row, prefix):
    mode = getattr(row, prefix + "_mode", None)
    first = getattr(row, prefix + "_from", None)
    last = getattr(row, prefix + "_to", None)
    if mode not in {"SINGLE", "RANGE"} or first is None or last is None:
        return None
    return {"mode": mode, "from": first, "to": last}


def format_delivery_window(mode, first, last):
    if not mode or first is None or last is None:
        return "Not recorded (legacy)"
    first_text = first.strftime('%d-%m-%Y')
    if mode == "SINGLE":
        return first_text
    return f"{first_text} – {last:%d-%m-%Y}"


def serialize_window(window):
    if window is None:
        return None
    return {"mode": window["mode"], "from": window["from"].isoformat(),
            "to": window["to"].isoformat(),
            "label": format_delivery_window(window["mode"], window["from"], window["to"])}


def requested_delivery_payload(row):
    row = getattr(row, "request", row)
    return serialize_window(_window(row, "requested_delivery"))


def validate_delivery_confirmation(request_row, payload):
    raw = payload.get("delivery_confirmation")
    if (not isinstance(raw, dict) or not isinstance(raw.get("choice"), str)
            or raw.get("choice") not in {"CONFIRM", "CHANGE"}):
        raise DeliveryTimingError("Choose Confirm Requested Delivery Date or Change Delivery Date.")
    requested = _window(request_row, "requested_delivery")
    raw_reason = raw.get("reason")
    if raw_reason is not None and not isinstance(raw_reason, str):
        raise DeliveryTimingError("Enter the delivery date change reason as text.")
    reason = (raw_reason or "").strip() or None
    if reason and (len(reason) > 2000 or any(unicodedata.category(c) in {"Cc", "Cs"} and c not in "\n\r\t" for c in reason)):
        raise DeliveryTimingError("Delivery date change reason must be 2,000 characters or fewer without control characters.")
    if raw["choice"] == "CONFIRM":
        if requested is None:
            raise DeliveryTimingError("No requested delivery timing was recorded for this legacy request. Choose Change Delivery Date and enter the proposed timing and reason.")
        confirmed = requested.copy()
        if any(raw.get(key) not in (None, "") for key in ("mode", "from", "to")):
            supplied = parse_delivery_window(raw, label="Warehouse Confirmed Delivery")
            if supplied != requested:
                error = DeliveryTimingError("The requested delivery timing changed. Review the current requested date before confirming it.")
                error.status_code = 409
                raise error
        reason = None
    else:
        confirmed = parse_delivery_window(raw, label="Warehouse Confirmed Delivery")
        if not reason:
            raise DeliveryTimingError("Enter a reason for changing the delivery date or range.")
    return {"choice": raw["choice"], "requested": requested, "confirmed": confirmed,
            "reason": reason, "changed": requested is None or requested != confirmed}


def apply_delivery_confirmation(offer, validated, *, actor_id, now):
    requested = validated["requested"]
    for part in ("mode", "from", "to"):
        setattr(offer, "requested_delivery_" + part, requested[part] if requested else None)
        setattr(offer, "confirmed_delivery_" + part, validated["confirmed"][part])
    offer.delivery_confirmation_choice = validated["choice"]
    offer.delivery_change_reason = validated["reason"]
    offer.delivery_confirmed_by_user_id = int(actor_id)
    offer.delivery_confirmed_at = now


def delivery_timing_changed(offer):
    confirmed = _window(offer, "confirmed_delivery")
    if confirmed is None:
        return False  # Historical rows are not fabricated or reclassified.
    return confirmed != _window(offer, "requested_delivery")


def _has_converted_booking(request_row):
    cached = getattr(request_row, "_apex_has_converted_booking", None)
    if cached is not None:
        return bool(cached)
    if getattr(request_row, "booking_header", None) is not None:
        return True
    # Earlier bookings retained the exact source DRQ Line FK without setting the
    # later header FK. That canonical child evidence is equally valid; labels,
    # destinations and PO text must never establish a finalized response.
    from sqlalchemy import inspect, select
    from sqlalchemy.orm import object_session
    state = inspect(request_row, raiseerr=False)
    if state is None or not getattr(request_row, "id", None):
        return False
    session = object_session(request_row)
    if session is None:
        return False
    from .models import DeliveryRequestLine
    from ..operations.models import OperationsBooking
    with session.no_autoflush:
        return session.scalar(select(OperationsBooking.id).join(
            DeliveryRequestLine,
            DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id,
        ).where(DeliveryRequestLine.delivery_request_id == request_row.id).limit(1)) is not None


def finalized_delivery_window(request_row):
    request_row = getattr(request_row, "request", request_row)
    offer = getattr(request_row, "offer", None)
    # Cancellation does not erase timing that was finalized through an accepted
    # response and converted Booking. A cancelled unapproved offer has no such
    # evidence and must never acquire a final date here.
    cancelled_final = bool(request_row.status == "CANCELLED" and offer is not None
        and offer.status == "CANCELLED" and (_has_converted_booking(request_row)
            or (request_row.is_private and offer.requires_delivery_confirmation)))
    expired_final = bool(request_row.status in {'REVIEW', 'NOT_DELIVERED'} and offer is not None
        and offer.status == 'EXPIRED' and offer.delivery_confirmed_at is not None)
    if not (cancelled_final or expired_final) and (offer is None or offer.status not in {"ACCEPTED", "CONVERTED_TO_BOOKING"}
            or request_row.status not in {"ACCEPTED", "COMPLETED"}):
        return None
    return serialize_window(_window(offer, "confirmed_delivery"))


def offer_timing_snapshot(offer):
    confirmed_at = getattr(offer, "delivery_confirmed_at", None)
    actor_id = getattr(offer, "delivery_confirmed_by_user_id", None)
    return {"requested": serialize_window(_window(offer, "requested_delivery")),
            "proposed": serialize_window(_window(offer, "confirmed_delivery")),
            "choice": getattr(offer, "delivery_confirmation_choice", None),
            "reason": getattr(offer, "delivery_change_reason", None),
            "confirmed_by_id": str(actor_id) if actor_id is not None else None,
            "confirmed_at": confirmed_at.isoformat() if confirmed_at else None,
            "changed": delivery_timing_changed(offer)}


def delivery_timing_payload(request_row):
    request_row = getattr(request_row, "request", request_row)
    from .models import current_cycle_offer
    offer = current_cycle_offer(request_row)
    data = offer_timing_snapshot(offer) if offer is not None else {
        "proposed": None, "choice": None, "reason": None,
        "confirmed_by_id": None, "confirmed_at": None, "changed": False}
    data["response_requested"] = data.get("requested")
    data["requested"] = requested_delivery_payload(request_row)
    data["final"] = finalized_delivery_window(request_row)
    return data


def confirmation_timing_payload(validated):
    """Read-only proposed dates for preflight/PDF; never label a draft final."""
    return {"requested": serialize_window(validated["requested"]),
            "proposed": serialize_window(validated["confirmed"]), "final": None,
            "choice": validated["choice"], "reason": validated["reason"],
            "changed": validated["changed"], "confirmed_by_id": None, "confirmed_at": None}
