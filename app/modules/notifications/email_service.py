from __future__ import annotations

from datetime import date

from dataclasses import dataclass
from datetime import timedelta
from html import escape
from urllib.parse import urljoin

from flask import current_app, g, has_request_context, url_for
from sqlalchemy import or_, select, update

from app.core.models import User
from app.core.timezone import format_business_date, format_business_datetime, utcnow
from app.extensions import db
from app.modules.email_connections.models import (
    EMAIL_CONNECTION_CONNECTED,
    EMAIL_PROVIDER_MICROSOFT,
    UserEmailConnection,
)
from app.modules.email_connections.services import EmailNotConnectedError, normalize_user_email, send_user_email
from app.modules.notifications.events import PRESENTATION_ACTION_REQUIRED, event_definition
from app.modules.notifications.models import Notification, NotificationEmailDelivery
from app.modules.notifications.targets import notification_target_url

STATUS_PENDING = "PENDING"
STATUS_SENDING = "SENDING"
STATUS_SENT = "SENT"
STATUS_FAILED_RETRYABLE = "FAILED_RETRYABLE"
STATUS_FAILED_PERMANENT = "FAILED_PERMANENT"
STATUS_NO_EMAIL = "NO_EMAIL"
MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class EventEmailPayload:
    subject: str
    text_body: str
    html_body: str
    deep_link_url: str | None


@dataclass(frozen=True)
class EventEmailSnapshot:
    recipient_user_id: int
    notification_type: str
    title: str
    message: str
    category: str
    presentation_type: str
    reference: str | None
    source_type: str
    source_id: int | None
    target_action: str
    event_key: str
    task_id: int | None = None
    task_message_id: int | None = None


def _snapshot_from_notification(notification: Notification) -> EventEmailSnapshot:
    return EventEmailSnapshot(
        recipient_user_id=int(notification.recipient_user_id),
        notification_type=str(notification.notification_type),
        title=str(notification.title),
        message=str(notification.message),
        category=str(notification.category),
        presentation_type=str(notification.presentation_type),
        reference=notification.reference,
        source_type=str(notification.source_type),
        source_id=int(notification.source_id) if notification.source_id is not None else None,
        target_action=str(notification.target_action),
        event_key=str(notification.event_key),
        task_id=int(notification.task_id) if notification.task_id is not None else None,
        task_message_id=int(notification.task_message_id) if notification.task_message_id is not None else None,
    )


def _value(value) -> str:
    if value is None or value == "":
        return "—"
    return str(value)


def _qty(value) -> str:
    try:
        return f"{int(value or 0):,} pcs"
    except (TypeError, ValueError):
        return _value(value)


def _absolute_notification_url(notification_id: int) -> str:
    path = url_for("notifications.open_notification", notification_id=int(notification_id), _external=False)
    base = str(current_app.config.get("APP_BASE_URL") or "").strip().rstrip("/")
    if base:
        return urljoin(base + "/", path.lstrip("/"))
    if has_request_context():
        return url_for("notifications.open_notification", notification_id=int(notification_id), _external=True)
    return path


def _absolute_target_url(snapshot: EventEmailSnapshot, *, notification_id: int | None = None) -> str:
    if notification_id is not None:
        return _absolute_notification_url(int(notification_id))
    try:
        path = notification_target_url(
            target_action=snapshot.target_action, source_id=snapshot.source_id,
            task_id=snapshot.task_id, external=False,
        )
    except Exception:
        path = "/notifications/"
    base = str(current_app.config.get("APP_BASE_URL") or "").strip().rstrip("/")
    if base:
        return urljoin(base + "/", str(path).lstrip("/"))
    if has_request_context():
        try:
            return notification_target_url(
                target_action=snapshot.target_action, source_id=snapshot.source_id,
                task_id=snapshot.task_id, external=True,
            )
        except Exception:
            return url_for("notifications.list_notifications", _external=True)
    return str(path)


def _task_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.tasks.models import Task, TaskMessage

    task_id = int(notification.task_id or notification.source_id or 0)
    task = db.session.get(Task, task_id) if task_id else None
    if task is None:
        return [], [], None
    details = [
        ("Task", task.task_ref),
        ("Title", task.title),
        ("Priority", str(task.priority).replace("_", " ").title()),
        ("Status", str(task.status).replace("_", " ").title()),
        ("Assigned To", getattr(task.assigned_to, "username", None) or "—"),
        ("Created By", getattr(task.created_by, "username", None) or "—"),
        ("Due Date", format_business_date(task.due_date) if task.due_date else "—"),
    ]
    narrative = task.description
    if notification.task_message_id:
        msg = db.session.get(TaskMessage, int(notification.task_message_id))
        if msg is not None:
            details.append(("Reply From", getattr(msg.sender, "username", None) or "—"))
            narrative = msg.message_text
    return details, [], narrative


def _delivery_request_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.delivery_requests.models import DeliveryRequest, OFFER_LINE_UNABLE_TO_SUPPLY

    request_row = db.session.get(DeliveryRequest, int(notification.source_id or 0)) if notification.source_id else None
    if request_row is None:
        return [], [], None
    hospitals = []
    tenders = []
    for request_line in request_row.lines:
        op = request_line.operations_entry
        if op is not None:
            if str(getattr(op, "hospital", "") or "").strip() and str(op.hospital).strip() not in hospitals:
                hospitals.append(str(op.hospital).strip())
            if str(getattr(op, "tender", "") or "").strip() and str(op.tender).strip() not in tenders:
                tenders.append(str(op.tender).strip())
    details = [
        ("Request", request_row.request_ref),
        ("Requested By", getattr(request_row.requested_by, "username", None) or "—"),
        ("Request Type", request_row.request_type_label),
        ("PO", ", ".join(request_row.po_references) or ("No PO / Not Applicable" if request_row.is_private else "—")),
        ("Items", str(len(request_row.lines))),
        ("Requested Qty", _qty(request_row.total_requested_qty)),
        ("Status", request_row.status_label),
        ("Hospital / Store", ", ".join(hospitals) or "—"),
        ("Tender", ", ".join(tenders) or "—"),
        ("Sales Rep", request_row.salesman_display),
        ("Created", format_business_datetime(request_row.created_at)),
    ]
    if not request_row.is_private:
        details.insert(6, ("Fulfillment", request_row.request_mode_label))
    rows: list[list[str]] = []
    for line in list(request_row.lines):
        op = line.operations_entry
        item = line.item
        po = getattr(getattr(op, "order", None), "external_po_number", None) or getattr(getattr(line.source_order_line, "purchase_order", None), "po_ref", None)
        line_no = getattr(op, "line_number", None) or getattr(line.source_order_line, "id", None)
        if request_row.is_private:
            rows.append([
                _value(getattr(item, "item_code", None)), _value(getattr(item, "nupco_code", None)),
                _value(getattr(item, "item_name", None)), _qty(line.requested_qty),
            ])
        else:
            rows.append([
                _value(po), _value(line_no), _value(getattr(item, "item_code", None)),
                _value(getattr(item, "nupco_code", None)), _value(getattr(item, "item_name", None)),
                _qty(line.requested_qty),
            ])
    narrative = request_row.remarks
    offer = request_row.offer
    if offer is not None:
        details.extend([
            ("Warehouse Response", str(offer.status or "").replace("_", " ").title()),
            ("Responded By", getattr(offer.responder, "username", None) or getattr(offer.creator, "username", None) or "—"),
            ("Response Date", format_business_datetime(offer.responded_at or offer.response_at)),
        ])
        if offer.warehouse_reply_remarks:
            narrative = offer.warehouse_reply_remarks
        for offer_line in offer.lines:
            original = getattr(offer_line.request_line, "item", None)
            if offer_line.disposition == OFFER_LINE_UNABLE_TO_SUPPLY:
                details.append((f"{getattr(original, 'item_name', 'Item')} Response", f"Unable to Fulfil — {offer_line.unable_remark or 'No remark'}"))
                continue
            groups = list(offer_line.fulfillment_groups)
            if not groups:
                continue
            replacement_names = ", ".join(_value(getattr(group.get("item"), "item_name", None)) for group in groups)
            offered_qty = sum(int(group.get("quantity") or 0) for group in groups)
            details.append((f"Offer for {getattr(original, 'item_name', 'Item')}", f"{replacement_names} — {_qty(offered_qty)}"))
            stock_parts = []
            for allocation in list(offer_line.allocation_lines)[:8]:
                receipt = allocation.inventory_receipt
                location = allocation.location
                item = getattr(receipt, "item", None)
                location_name = getattr(location, "display_name", None) or getattr(location, "location_ref", None) or "—"
                stock_parts.append(
                    f"{_value(getattr(item, 'item_name', None))} | Batch {_value(getattr(receipt, 'batch', None))} | "
                    f"EXP {format_business_date(getattr(receipt, 'exp_date', None)) if getattr(receipt, 'exp_date', None) else '—'} | "
                    f"{location_name} | {_qty(allocation.allocated_qty)}"
                )
            if stock_parts:
                details.append(("Warehouse Offered Stock", "; ".join(stock_parts)))
    return details, rows, narrative


def _purchase_order_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.procurement.models import PurchaseOrder

    po = db.session.get(PurchaseOrder, int(notification.source_id or 0)) if notification.source_id else None
    if po is None:
        return [], [], None
    details = [
        ("PO", po.po_ref),
        ("Supplier", po.supplier_name_snapshot),
        ("Status", po.status_label),
        ("Requester", getattr(po.requester, "username", None) or "—"),
        ("Created", format_business_datetime(po.created_at)),
    ]
    rows = [[_value(line.item.item_code), _value(line.item.nupco_code), _value(line.item.item_name), _qty(line.ordered_qty)] for line in list(po.lines)[:12]]
    return details, rows, None


def _shipment_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.shipments.models import Shipment

    shipment = db.session.get(Shipment, int(notification.source_id or 0)) if notification.source_id else None
    if shipment is None:
        return [], [], None
    po = shipment.purchase_order
    details = [
        ("Shipment", shipment.shipment_ref),
        ("PO", getattr(po, "po_ref", None) or "—"),
        ("Supplier", getattr(po, "supplier_name_snapshot", None) or "—"),
        ("Shipment Qty", _qty(shipment.shipped_qty)),
        ("Status", shipment.status_label),
        ("Dispatch Date", format_business_date(shipment.dispatch_date)),
        ("ETA", format_business_date(shipment.expected_arrival_date)),
        ("BL", shipment.bl_number or "—"),
        ("Container", shipment.container_number or "—"),
    ]
    receipts = list(shipment.warehouse_receipts)
    if receipts:
        received = sum(int(row.received_qty or 0) for row in receipts)
        good = sum(int(row.accepted_qty or 0) for row in receipts)
        damage = sum(int(row.damage_qty or 0) for row in receipts)
        missing = sum(int(row.missing_qty or 0) for row in receipts)
        details.extend([
            ("Warehouse Accounted Qty", _qty(received)),
            ("Good Qty", _qty(good)),
            ("Damage Qty", _qty(damage)),
            ("Missing Qty", _qty(missing)),
            ("Stock Status", "Received — Available / Pending Physical Placement" if good > 0 else "Receipt Recorded"),
        ])
    rows = [[_value(line.item.item_code), _value(line.item.nupco_code), _value(line.item.item_name), _qty(line.shipped_qty)] for line in list(shipment.lines)[:12]]
    return details, rows, None


def _shipment_dates_details(notification: EventEmailSnapshot | Notification):
    """Render the exact committed ETA/ETD delta from the immutable activity ID."""
    from app.modules.shipments.models import ShipmentActivity
    try:
        activity_id = int(str(notification.event_key).split(":", 1)[1])
    except (IndexError, TypeError, ValueError):
        return _shipment_details(notification)
    activity = db.session.get(ShipmentActivity, activity_id)
    if activity is None or int(activity.shipment_id) != int(notification.source_id or 0) or activity.activity_type != "DATES_UPDATED":
        return _shipment_details(notification)
    shipment = activity.shipment
    fields = dict(activity.activity_metadata or {})
    po_refs = list(dict.fromkeys(line.purchase_order.po_ref for line in shipment.lines if line.purchase_order))
    suppliers = list(dict.fromkeys(
        line.purchase_order.supplier.name for line in shipment.lines
        if line.purchase_order and line.purchase_order.supplier
    ))
    details = [("Shipment", shipment.shipment_ref), ("PO", ", ".join(po_refs) or "—"),
               ("Supplier", ", ".join(suppliers) or "—"), ("Current Status", shipment.status_label)]
    for key, label in (("etd", "ETD"), ("eta", "ETA")):
        if fields.get(f"old_{key}") and fields.get(f"new_{key}"):
            details.extend([
                (f"Previous {label}", format_business_date(date.fromisoformat(fields[f"old_{key}"]))),
                (f"Updated {label}", format_business_date(date.fromisoformat(fields[f"new_{key}"]))),
            ])
    details.extend([("Updated By", getattr(activity.actor, "username", None) or "System / former user"),
                    ("Updated Date/Time", format_business_datetime(activity.created_at))])
    return details, [], str(fields.get("remarks") or activity.reason or "")


def _shipment_eta_details(notification: EventEmailSnapshot | Notification):
    """Snapshot the event's exact ETA delta, never the mutable current ETA."""
    from app.modules.shipments.models import ShipmentActivity
    if not str(notification.event_key or "").startswith("shipment-eta:"):
        return _shipment_details(notification)
    try:
        activity_id = int(str(notification.event_key).split(":", 1)[1])
    except (TypeError, ValueError):
        return _shipment_details(notification)
    activity = db.session.get(ShipmentActivity, activity_id)
    if activity is None or int(activity.shipment_id) != int(notification.source_id or 0):
        return _shipment_details(notification)
    shipment = activity.shipment
    fields = dict(activity.activity_metadata or {})
    po_refs = list(dict.fromkeys(
        line.purchase_order.po_ref for line in shipment.lines if line.purchase_order
    ))
    suppliers = list(dict.fromkeys(
        line.purchase_order.supplier.name for line in shipment.lines
        if line.purchase_order and line.purchase_order.supplier
    ))
    details = [
        ("Shipment", shipment.shipment_ref),
        ("PO", ", ".join(po_refs) or "—"),
        ("Supplier", ", ".join(suppliers) or "—"),
        ("Current Status", shipment.status_label),
        ("Previous ETA", format_business_date(date.fromisoformat(fields["old_eta"])) if fields.get("old_eta") else "—"),
        ("Updated ETA", format_business_date(date.fromisoformat(fields["new_eta"])) if fields.get("new_eta") else "—"),
        ("Updated By", getattr(activity.actor, "username", None) or "System / former user"),
    ]
    return details, [], str(fields.get("remarks") or activity.reason or "")


def _transfer_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.transfer_out.models import TransferOut, TransferOutReturn

    if notification.target_action == "TRANSFER_RETURN":
        row = db.session.get(TransferOutReturn, int(notification.source_id or 0)) if notification.source_id else None
        if row is None:
            return [], [], None
        parent = row.transfer_out
        details = [("Return", row.return_ref), ("Original TRO", parent.transfer_ref), ("Status", row.status)]
        return details, [], getattr(row, "remarks", None)
    row = db.session.get(TransferOut, int(notification.source_id or 0)) if notification.source_id else None
    if row is None:
        return [], [], None
    details = [
        ("Transfer", row.transfer_ref), ("Type", row.type_label), ("Destination", row.destination_label),
        ("Qty", _qty(row.total_quantity)), ("Status", row.status), ("Date", format_business_date(row.transfer_date)),
    ]
    rows = []
    for line in list(row.lines)[:12]:
        item = getattr(line, "item", None)
        receipt = getattr(line, "inventory_receipt", None)
        location = getattr(getattr(line, "stock_source", None), "location", None)
        rows.append([_value(getattr(item, "item_code", None)), _value(getattr(item, "item_name", None)), _value(getattr(receipt, "batch", None)), _value(getattr(location, "display_name", None) or getattr(location, "location_ref", None)), _qty(line.quantity)])
    return details, rows, row.remarks


def _booking_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    from app.modules.operations.models import OperationsBooking

    booking = db.session.get(OperationsBooking, int(notification.source_id or 0)) if notification.source_id else None
    if booking is None:
        return [], [], None
    op = booking.operations_entry
    item = booking.item
    details = [
        ("Booking", booking.booking_ref),
        ("PO", getattr(getattr(op, "order", None), "external_po_number", None) or "—"),
        ("Line", getattr(op, "line_number", None) or "—"),
        ("Item", getattr(item, "item_name", None) or "—"),
        ("Item Code", getattr(item, "item_code", None) or "—"),
        ("NUPCO", getattr(item, "nupco_code", None) or "—"),
        ("Booked Qty", _qty(booking.booked_qty)),
        ("Fulfillment", str(booking.fulfillment_mode or "").replace("_", " ").title()),
        ("Status", str(booking.status or "").replace("_", " ").title()),
        ("Delivery Date", format_business_date(booking.delivery_date) if booking.delivery_date else "—"),
    ]
    if booking.replacement_item is not None:
        details.append(("Replacement Item", booking.replacement_item.item_name))
        details.append(("Actual Fulfillment Qty", _qty(booking.actual_fulfillment_qty)))
    return details, [], booking.remarks


def _generic_details(notification: EventEmailSnapshot | Notification) -> tuple[list[tuple[str, str]], list[list[str]], str | None]:
    return [
        ("Reference", notification.reference or "—"),
        ("Category", str(notification.category or "").replace("_", " ").title()),
        ("Record ID", _value(notification.source_id)),
    ], [], notification.message


def _details_for(notification: EventEmailSnapshot | Notification):
    if notification.source_type == "TASK":
        return _task_details(notification)
    if notification.source_type == "DELIVERY_REQUEST":
        return _delivery_request_details(notification)
    if notification.source_type == "PURCHASE_ORDER":
        return _purchase_order_details(notification)
    if notification.source_type == "SHIPMENT":
        if str(notification.event_key or "").startswith("shipment-dates:"):
            return _shipment_dates_details(notification)
        if str(notification.event_key or "").startswith("shipment-eta:"):
            return _shipment_eta_details(notification)
        return _shipment_details(notification)
    if notification.source_type == "TRANSFER":
        return _transfer_details(notification)
    if notification.source_type == "BOOKING":
        return _booking_details(notification)
    return _generic_details(notification)


def _render_html(*, notification: EventEmailSnapshot | Notification, event_code: str, actor_name: str, details, item_rows, narrative: str | None, deep_link: str) -> str:
    definition = event_definition(event_code)
    detail_html = "".join(
        f'<tr><td style="padding:7px 10px;color:#667085;width:180px;border-bottom:1px solid #eaecf0">{escape(str(label))}</td>'
        f'<td style="padding:7px 10px;color:#101828;font-weight:600;border-bottom:1px solid #eaecf0">{escape(_value(value))}</td></tr>'
        for label, value in details
    )
    rows_html = ""
    if item_rows:
        header = (["Item Code", "NUPCO", "Item", "Qty"] if item_rows and len(item_rows[0]) == 4 else ["PO", "Line", "Item Code", "NUPCO", "Item", "Qty"]) if notification.source_type == "DELIVERY_REQUEST" else (
            ["Item Code", "NUPCO", "Item", "Qty"] if notification.source_type in {"PURCHASE_ORDER", "SHIPMENT"} else ["Item Code", "Item", "Batch", "Location", "Qty"]
        )
        head = "".join(f'<th style="text-align:left;padding:7px;border-bottom:1px solid #d0d5dd;color:#475467;font-size:12px">{escape(x)}</th>' for x in header)
        body = "".join("<tr>" + "".join(f'<td style="padding:7px;border-bottom:1px solid #eaecf0;font-size:12px;color:#344054">{escape(_value(cell))}</td>' for cell in row) + "</tr>" for row in item_rows)
        rows_html = f'<div style="margin-top:18px;overflow-x:auto"><table role="presentation" style="border-collapse:collapse;width:100%"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
    narrative_html = ""
    if narrative:
        narrative_html = f'<div style="margin-top:18px;padding:12px 14px;background:#f8fafc;border:1px solid #eaecf0;border-radius:8px"><div style="font-size:12px;color:#667085;margin-bottom:4px">Remark / Details</div><div style="white-space:pre-wrap;color:#344054">{escape(str(narrative))}</div></div>'
    action = "<div style=\"margin-top:18px;padding:12px 14px;background:#fff7ed;border-left:4px solid #f59e0b;color:#7c2d12\"><strong>ACTION REQUIRED:</strong> Please review this event in APEX.</div>" if definition.presentation_type == PRESENTATION_ACTION_REQUIRED else ""
    return f'''<!doctype html><html><body style="margin:0;background:#f2f4f7;font-family:Segoe UI,Arial,sans-serif;color:#101828"><div style="max-width:720px;margin:0 auto;padding:24px 12px"><div style="background:#ffffff;border:1px solid #e4e7ec;border-radius:12px;overflow:hidden"><div style="padding:20px 24px;background:#101828;color:#ffffff"><div style="font-size:13px;opacity:.8">APEX Gen2 · Sierra Healthcare</div><div style="font-size:22px;font-weight:700;margin-top:4px">{escape(notification.title)}</div></div><div style="padding:22px 24px"><div style="font-size:14px;color:#475467;margin-bottom:16px">{escape(notification.message)}</div><table role="presentation" style="border-collapse:collapse;width:100%"><tr><td style="padding:7px 10px;color:#667085;width:180px;border-bottom:1px solid #eaecf0">Performed By</td><td style="padding:7px 10px;color:#101828;font-weight:600;border-bottom:1px solid #eaecf0">{escape(actor_name)}</td></tr>{detail_html}</table>{rows_html}{narrative_html}{action}<div style="margin-top:22px"><a href="{escape(deep_link, quote=True)}" style="display:inline-block;background:#175cd3;color:#fff;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600">{escape(definition.action_label)}</a></div><div style="margin-top:22px;font-size:11px;color:#98a2b3">This is an APEX Gen2 workflow notification. Sign in is required and normal permissions are rechecked after opening the link.</div></div></div></div></body></html>'''


def build_event_email_snapshot(
    *, snapshot: EventEmailSnapshot, event_code: str, actor_user_id: int | None,
    notification_id: int | None = None,
) -> EventEmailPayload:
    definition = event_definition(event_code)
    actor = db.session.get(User, int(actor_user_id)) if actor_user_id else None
    actor_name = getattr(actor, "username", None) or "APEX Gen2"
    details, item_rows, narrative = _details_for(snapshot)
    deep_link = _absolute_target_url(snapshot, notification_id=notification_id)
    subject_ref = f" — {snapshot.reference}" if snapshot.reference else ""
    subject = f"[APEX Gen2] {snapshot.title}{subject_ref}"[:255]
    lines = ["APEX Gen2", snapshot.title, "", snapshot.message, "", f"Performed By: {actor_name}"]
    lines.extend(f"{label}: {_value(value)}" for label, value in details)
    if item_rows:
        lines.extend(["", "Items / Details:"])
        lines.extend(" | ".join(_value(cell) for cell in row) for row in item_rows)
    if narrative:
        lines.extend(["", "Remark / Details:", str(narrative)])
    if definition.presentation_type == PRESENTATION_ACTION_REQUIRED:
        lines.extend(["", "ACTION REQUIRED: Please review this event in APEX."])
    lines.extend(["", f"{definition.action_label}: {deep_link}"])
    return EventEmailPayload(
        subject=subject, text_body="\n".join(lines),
        html_body=_render_html(
            notification=snapshot, event_code=event_code, actor_name=actor_name,
            details=details, item_rows=item_rows, narrative=narrative, deep_link=deep_link,
        ),
        deep_link_url=deep_link,
    )


def build_event_email(*, notification_id: int, event_code: str, actor_user_id: int | None) -> EventEmailPayload:
    notification = db.session.get(Notification, int(notification_id))
    if notification is None:
        raise ValueError("Notification does not exist.")
    return build_event_email_snapshot(
        snapshot=_snapshot_from_notification(notification), event_code=event_code,
        actor_user_id=actor_user_id, notification_id=int(notification.id),
    )


def queue_event_email(
    *, recipient_user_id: int, event_code: str, event_key: str, actor_user_id: int | None,
    notification_id: int | None, notification_type: str, title: str, message: str,
    category: str, presentation_type: str, reference: str | None, source_type: str,
    source_id: int | None, target_action: str, task_id: int | None = None,
    task_message_id: int | None = None,
) -> int | None:
    """Queue one idempotent email channel delivery for a business event.

    ``notification_id`` is deliberately optional so recipient Email-only
    preferences never require a hidden in-app Notification row.
    """
    definition = event_definition(event_code)
    if not definition.email_enabled:
        return None
    snapshot = EventEmailSnapshot(
        recipient_user_id=int(recipient_user_id), notification_type=str(notification_type),
        title=str(title or definition.title), message=str(message or ""), category=str(category),
        presentation_type=str(presentation_type), reference=str(reference or "").strip()[:64] or None,
        source_type=str(source_type), source_id=int(source_id) if source_id is not None else None,
        target_action=str(target_action), event_key=str(event_key),
        task_id=int(task_id) if task_id is not None else None,
        task_message_id=int(task_message_id) if task_message_id is not None else None,
    )
    try:
        payload = build_event_email_snapshot(
            snapshot=snapshot, event_code=event_code, actor_user_id=actor_user_id,
            notification_id=int(notification_id) if notification_id is not None else None,
        )
    except Exception:
        deep_link = _absolute_target_url(snapshot, notification_id=notification_id)
        payload = EventEmailPayload(
            subject=f"[APEX Gen2] {snapshot.title}"[:255],
            text_body=f"APEX Gen2\n{snapshot.title}\n\n{snapshot.message}\n\nView in APEX: {deep_link}",
            html_body=(
                '<!doctype html><html><body style="font-family:Segoe UI,Arial,sans-serif">'
                f'<h2>{escape(snapshot.title)}</h2><p>{escape(snapshot.message)}</p>'
                f'<p><a href="{escape(deep_link, quote=True)}">View in APEX</a></p></body></html>'
            ),
            deep_link_url=deep_link,
        )
    values = {
        "notification_id": int(notification_id) if notification_id is not None else None,
        "recipient_user_id": int(recipient_user_id),
        "actor_user_id": int(actor_user_id) if actor_user_id else None,
        "event_code": str(event_code).upper(), "event_key": str(event_key),
        "status": STATUS_PENDING, "attempt_count": 0,
        "subject": payload.subject, "text_body": payload.text_body,
        "html_body": payload.html_body, "deep_link_url": payload.deep_link_url,
    }
    from sqlalchemy.dialects.postgresql import insert
    stmt = insert(NotificationEmailDelivery).values(**values).on_conflict_do_nothing(
        constraint="uq_notification_email_deliveries_recipient_event"
    ).returning(NotificationEmailDelivery.id)
    delivery_id = db.session.execute(stmt).scalar_one_or_none()
    if delivery_id is None:
        return None
    if has_request_context():
        ids = list(getattr(g, "apex_email_delivery_ids", []) or [])
        ids.append(int(delivery_id))
        g.apex_email_delivery_ids = ids
    return int(delivery_id)


def queue_notification_email(*, notification_id: int, event_code: str, actor_user_id: int | None) -> int | None:
    notification = db.session.get(Notification, int(notification_id))
    if notification is None:
        return None
    snapshot = _snapshot_from_notification(notification)
    return queue_event_email(
        recipient_user_id=snapshot.recipient_user_id, event_code=event_code,
        event_key=snapshot.event_key, actor_user_id=actor_user_id, notification_id=int(notification.id),
        notification_type=snapshot.notification_type, title=snapshot.title, message=snapshot.message,
        category=snapshot.category, presentation_type=snapshot.presentation_type, reference=snapshot.reference,
        source_type=snapshot.source_type, source_id=snapshot.source_id, target_action=snapshot.target_action,
        task_id=snapshot.task_id, task_message_id=snapshot.task_message_id,
    )

def _sender_connection(actor_user_id: int | None) -> UserEmailConnection | None:
    # Human-triggered workflow email uses the acting user's existing connected
    # Microsoft mailbox first. The designated APEX Notification Sender remains a
    # dependable fallback for system/automated events or an unconnected actor.
    if actor_user_id:
        actor_connection = db.session.execute(
            select(UserEmailConnection).where(
                UserEmailConnection.user_id == int(actor_user_id),
                UserEmailConnection.connection_status == EMAIL_CONNECTION_CONNECTED,
                UserEmailConnection.provider == EMAIL_PROVIDER_MICROSOFT,
            ).limit(1)
        ).scalar_one_or_none()
        if actor_connection is not None:
            return actor_connection
    return db.session.execute(
        select(UserEmailConnection).where(
            UserEmailConnection.is_notification_sender.is_(True),
            UserEmailConnection.connection_status == EMAIL_CONNECTION_CONNECTED,
            UserEmailConnection.provider == EMAIL_PROVIDER_MICROSOFT,
        ).limit(1)
    ).scalar_one_or_none()


def dispatch_delivery(delivery_id: int) -> bool:
    now = utcnow()
    row = db.session.execute(
        select(NotificationEmailDelivery).where(NotificationEmailDelivery.id == int(delivery_id)).with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if row is None or row.status in {STATUS_SENT, STATUS_NO_EMAIL, STATUS_FAILED_PERMANENT}:
        db.session.rollback()
        return False
    if row.attempt_count >= MAX_ATTEMPTS:
        row.status = STATUS_FAILED_PERMANENT
        row.last_error_code = "MAX_ATTEMPTS"
        row.last_error_summary = "Maximum email retry attempts reached."
        db.session.commit()
        return False
    if row.status == STATUS_SENDING:
        # A process can die after Microsoft accepts a message but before APEX
        # records SENT. Automatically retrying that ambiguous state can create a
        # duplicate email, so SENDING rows require explicit Admin diagnosis.
        db.session.rollback()
        return False
    recipient = db.session.get(User, int(row.recipient_user_id))
    if recipient is None or not recipient.is_active or recipient.access_status != "ACTIVE":
        row.status = STATUS_FAILED_PERMANENT
        row.last_error_code = "RECIPIENT_INACTIVE"
        row.last_error_summary = "Recipient is inactive or no longer available."
        db.session.commit()
        return False
    recipient_email = normalize_user_email(recipient.email)
    if not recipient_email:
        row.status = STATUS_NO_EMAIL
        row.last_error_code = "NO_EMAIL"
        row.last_error_summary = "Recipient has no valid email address."
        db.session.commit()
        return False
    if row.event_code in {"SHIPMENT_ETA_UPDATED", "SHIPMENT_DATES_UPDATED"}:
        # ETA is a human-triggered event. Never silently send via someone
        # else's designated/central notification mailbox.
        sender = db.session.execute(
            select(UserEmailConnection).where(
                UserEmailConnection.user_id == row.actor_user_id,
                UserEmailConnection.connection_status == EMAIL_CONNECTION_CONNECTED,
                UserEmailConnection.provider == EMAIL_PROVIDER_MICROSOFT,
            ).limit(1)
        ).scalar_one_or_none() if row.actor_user_id else None
    else:
        sender = _sender_connection(row.actor_user_id)
    if sender is None:
        row.status = STATUS_FAILED_RETRYABLE
        row.last_error_code = "NO_SENDER"
        row.last_error_summary = "No connected actor mailbox or APEX Notification Sender is currently available."
        row.next_attempt_at = now + timedelta(minutes=15)
        db.session.commit()
        return False
    row.status = STATUS_SENDING
    row.sender_connection_id = int(sender.id)
    row.attempt_count = int(row.attempt_count or 0) + 1
    row.last_attempt_at = now
    row.last_error_code = None
    row.last_error_summary = None
    db.session.commit()

    callbacks = {
        "MICROSOFT": str(current_app.config.get("MICROSOFT_OAUTH_REDIRECT_URI") or ""),
        "GOOGLE": str(current_app.config.get("GOOGLE_OAUTH_REDIRECT_URI") or ""),
    }
    try:
        result = send_user_email(
            user_id=int(sender.user_id), recipient=recipient_email, subject=row.subject,
            text_body=row.text_body, html_body=row.html_body, attachments=[], callback_uri_by_provider=callbacks,
        )
        fresh = db.session.get(NotificationEmailDelivery, int(delivery_id))
        if fresh is None:
            db.session.rollback()
            return False
        if result.success:
            fresh.status = STATUS_SENT
            fresh.sent_at = utcnow()
            fresh.next_attempt_at = None
            fresh.last_error_code = None
            fresh.last_error_summary = None
            db.session.commit()
            return True
        fresh.status = STATUS_FAILED_RETRYABLE if fresh.attempt_count < MAX_ATTEMPTS else STATUS_FAILED_PERMANENT
        fresh.last_error_code = "PROVIDER_ERROR"
        fresh.last_error_summary = str(result.error or "Email provider rejected the message.")[:1000]
        fresh.next_attempt_at = utcnow() + timedelta(minutes=min(60, 2 ** min(fresh.attempt_count, 5))) if fresh.status == STATUS_FAILED_RETRYABLE else None
        db.session.commit()
        return False
    except EmailNotConnectedError as exc:
        fresh = db.session.get(NotificationEmailDelivery, int(delivery_id))
        if fresh is not None:
            fresh.status = STATUS_FAILED_RETRYABLE if fresh.attempt_count < MAX_ATTEMPTS else STATUS_FAILED_PERMANENT
            fresh.last_error_code = "SENDER_RECONNECT_REQUIRED"
            fresh.last_error_summary = "Notification sender connection requires attention. Reconnect the mailbox and retry."
            fresh.next_attempt_at = utcnow() + timedelta(minutes=30) if fresh.status == STATUS_FAILED_RETRYABLE else None
            db.session.commit()
        else:
            db.session.rollback()
        return False
    except Exception as exc:
        db.session.rollback()
        fresh = db.session.get(NotificationEmailDelivery, int(delivery_id))
        if fresh is not None:
            fresh.status = STATUS_FAILED_RETRYABLE if fresh.attempt_count < MAX_ATTEMPTS else STATUS_FAILED_PERMANENT
            fresh.last_error_code = "UNEXPECTED_DELIVERY_ERROR"
            fresh.last_error_summary = "Unexpected email delivery error. Retry is available."
            fresh.next_attempt_at = utcnow() + timedelta(minutes=15) if fresh.status == STATUS_FAILED_RETRYABLE else None
            db.session.commit()
        return False


def dispatch_delivery_ids(delivery_ids) -> int:
    sent = 0
    for delivery_id in tuple(dict.fromkeys(int(value) for value in delivery_ids if value is not None)):
        if dispatch_delivery(delivery_id):
            sent += 1
    return sent


def dispatch_due_deliveries(*, limit: int = 20) -> int:
    now = utcnow()
    ids = tuple(db.session.execute(
        select(NotificationEmailDelivery.id).where(
            NotificationEmailDelivery.status.in_((STATUS_PENDING, STATUS_FAILED_RETRYABLE)),
            or_(NotificationEmailDelivery.next_attempt_at.is_(None), NotificationEmailDelivery.next_attempt_at <= now),
        ).order_by(NotificationEmailDelivery.created_at.asc(), NotificationEmailDelivery.id.asc()).limit(max(1, min(int(limit), 100)))
    ).scalars())
    db.session.rollback()
    return dispatch_delivery_ids(ids)


def designate_notification_sender(*, connection_id: int | None) -> None:
    selected = None
    if connection_id is not None:
        selected = db.session.execute(
            select(UserEmailConnection).where(UserEmailConnection.id == int(connection_id)).with_for_update()
        ).scalar_one_or_none()
        if selected is None:
            raise ValueError("Select an existing email connection.")
        if selected.provider != EMAIL_PROVIDER_MICROSOFT or selected.connection_status != EMAIL_CONNECTION_CONNECTED:
            raise ValueError("APEX Notification Sender must be a connected Microsoft 365 mailbox.")
    # Clear first and flush so PostgreSQL's partial unique index can never see
    # two designated senders during a sender switch.
    db.session.execute(update(UserEmailConnection).values(is_notification_sender=False))
    db.session.flush()
    if selected is not None:
        selected.is_notification_sender = True
        db.session.flush()
