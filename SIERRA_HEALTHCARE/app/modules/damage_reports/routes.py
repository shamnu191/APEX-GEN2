from __future__ import annotations

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.queries import (
    damage_report_by_id_statement,
    damage_report_export_statement,
    damage_report_statement,
)

bp = Blueprint("damage_reports", __name__, url_prefix="/damage-reports", template_folder="templates")
damage_view_required = permission_required("damage_reports", "view")


def _payload(row):
    """Serialize Purchase or Direct damage without inventing missing source roots."""
    from ..warehouse_receipts.evidence import for_damage
    receipt = row.warehouse_receipt
    direct_line = row.inbound_receipt_line
    direct_receipt = direct_line.receipt if direct_line else None
    po = row.purchase_order
    dispatch = row.dispatch
    shipment = row.shipment
    item = row.item
    shipment_line = receipt.shipment_line if receipt else None
    incoming_batch = receipt.incoming_batch if receipt and receipt.incoming_batch_id else None
    incoming_line = incoming_batch.line if incoming_batch else None
    incoming_shipment = incoming_line.handover if incoming_line else None

    if incoming_batch is not None:
        source_qty = int(incoming_batch.quantity)
    elif shipment_line is not None:
        source_qty = int(shipment_line.shipped_qty or 0)
    elif shipment is not None:
        source_qty = int(shipment.shipped_qty or 0)
    elif direct_line is not None:
        source_qty = int(direct_line.received_qty or 0)
    else:
        source_qty = 0

    good_qty = int(receipt.accepted_qty or 0) if receipt else int(direct_line.good_qty or 0) if direct_line else 0
    received_at = receipt.created_at if receipt else direct_line.created_at if direct_line else row.reported_at
    receipt_ref = receipt.receipt_ref if receipt else direct_receipt.receipt_ref if direct_receipt else None
    source_type = "Sierra Life Shipment" if incoming_shipment is not None else "Purchase Shipment" if shipment is not None else "Direct Stock" if direct_receipt is not None else "Legacy"
    return {
        "id": row.id,
        "evidence_id": str(for_damage(row.id) or ""),
        "damage_ref": row.damage_ref,
        "source_type": source_type,
        "po_ref": po.po_ref if po else incoming_line.source_po_reference if incoming_line else None,
        "dispatch_ref": dispatch.dispatch_ref if dispatch else incoming_shipment.dispatch_reference if incoming_shipment else None,
        "shipment_ref": shipment.shipment_ref if shipment else incoming_shipment.source_reference if incoming_shipment else None,
        "incoming_handover_id": str(incoming_shipment.id) if incoming_shipment else None,
        "source_workspace": "life" if incoming_shipment else "healthcare",
        "source_shipment_id": str(incoming_shipment.source_shipment_id) if incoming_shipment else None,
        "receipt_ref": receipt_ref,
        "supplier_name": (po.supplier_name_snapshot if po else item.manufacturer if item else None),
        "item_code": item.item_code if item else None,
        "item_name": item.item_name if item else None,
        "nupco_code": (item.nupco_code or "") if item else "",
        "source_qty": source_qty,
        "shipment_qty": source_qty,
        "good_qty": good_qty,
        "damage_qty": int(row.damage_qty or 0),
        "remarks": row.remarks or "",
        "reported_by": row.reporter.username if row.reporter else "System / former user",
        "reported_at": format_business_date(row.reported_at) if row.reported_at else None,
        "received_date": format_business_date(received_at) if received_at else None,
        "batch": receipt.batch if receipt and receipt.batch else None,
        "mfg_date": receipt.mfg_date.isoformat() if receipt and receipt.mfg_date else None,
        "exp_date": receipt.exp_date.isoformat() if receipt and receipt.exp_date else None,
        "inventory_ref": receipt.inventory_receipt.display_reference if receipt and receipt.inventory_receipt else None,
    }


@bp.get("/")
@login_required
@damage_view_required
def list_reports():
    q = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)
    report_page = paginate(damage_report_statement(q), page=page)
    return render_template("damage_reports/list.html", report_page=report_page, q=q)


@bp.get("/<int:report_id>")
@login_required
@damage_view_required
def view_report(report_id: int):
    row = db.session.execute(damage_report_by_id_statement(report_id)).scalar_one_or_none()
    if row is None:
        abort(404)
    try:
        return render_template("damage_reports/view.html", damage=_payload(row))
    except Exception:
        current_app.logger.exception("Damage Report %s detail serialization failed", report_id)
        abort(500)


@bp.get("/<int:report_id>/details")
@login_required
@damage_view_required
def report_details(report_id: int):
    row = db.session.execute(damage_report_by_id_statement(report_id)).scalar_one_or_none()
    if row is None:
        abort(404)
    try:
        return jsonify({"ok": True, "damage": _payload(row)})
    except Exception:
        current_app.logger.exception("Damage Report %s details serialization failed", report_id)
        return jsonify(ok=False, message="Damage Report details could not be loaded because its historical receipt relationships are incomplete."), 500


@bp.get("/export.xlsx")
@login_required
@damage_view_required
def export_reports():
    from apex_runtime.report_filters import validate
    validate(fields=())
    q = request.args.get("q", "").strip()
    result = db.session.execute(damage_report_export_statement(q).execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    rows = (
        (
            row.damage_ref,
            row.po_ref,
            row.dispatch_ref,
            row.shipment_ref,
            row.warehouse_receipt_ref or row.direct_receipt_ref,
            row.supplier_name or "",
            row.item_code,
            row.nupco_code or "",
            row.item_name,
            int(row.damage_qty),
            row.remarks,
            row.reported_by or "System / former user",
            format_business_datetime(row.reported_at),
        )
        for row in result
    )
    output = xlsx_response_bytes(
        [
            "Damage Report ID", "PO Number", "Dispatch ID", "Shipment ID", "Receipt ID", "Supplier Name",
            "Item Code", "NUPCO Code", "Item Name", "Damage Quantity", "Remarks", "Reported By", "Reported Date",
        ],
        rows,
        report_name="Damage Report",
        sheet_name="Damage Report",
        filters={"Search": q or None},
        summary_metrics=[
            ("DAMAGE REPORTS", EXCEL_RECORD_COUNT),
            ("TOTAL DAMAGE QUANTITY", '=SUM(J9:J1048576)/2'),
        ],
        total_columns=["Damage Quantity"],
    )
    add_audit_event(
        module="damage_reports",
        action="damage_report_exported",
        summary="Damage Reports Excel report was exported.",
        entity_type="damage_report_export",
        metadata={"search": q or None},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Damage_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
