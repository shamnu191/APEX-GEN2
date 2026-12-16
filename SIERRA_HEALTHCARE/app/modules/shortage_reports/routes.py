from __future__ import annotations

from flask import Blueprint, abort, render_template, request, send_file
from flask_login import current_user, login_required

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.shortage_reports.queries import shortage_report_by_id_statement, shortage_report_export_statement, shortage_report_statement

bp = Blueprint("shortage_reports", __name__, url_prefix="/shortage-reports", template_folder="templates")
shortage_view_required = permission_required("shortage_reports", "view")


@bp.get("/")
@login_required
@shortage_view_required
def list_reports():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import shortage_facets
        return shortage_facets(current_user)
    q = request.args.get("q", "").strip()
    source = request.args.get("source", "").strip().upper()
    if source not in {"", "PURCHASE", "DIRECT"}:
        source = ""
    page = request.args.get("page", 1, type=int)
    report_page = paginate(shortage_report_statement(q, source_type=source), page=page)
    return render_template("shortage_reports/list.html", report_page=report_page, q=q, source=source)


@bp.get("/export.xlsx")
@login_required
@shortage_view_required
def export_reports():
    from apex_runtime.report_filters import validate
    validate(choices={'source': ('PURCHASE', 'DIRECT')}, fields=())
    q = request.args.get("q", "").strip()
    source = request.args.get("source", "").strip().upper()
    if source not in {"", "PURCHASE", "DIRECT"}:
        source = ""
    result = db.session.execute(shortage_report_export_statement(q, source_type=source).execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    rows = (
        (
            row.shortage_ref,
            "Purchase" if row.source_type == "PURCHASE" else "Direct",
            row.po_ref or "",
            row.dispatch_ref or "",
            row.shipment_ref or "",
            row.receipt_ref or "",
            row.supplier_name or "",
            row.item_code,
            row.nupco_code or "",
            row.item_name,
            int(row.expected_qty),
            int(row.good_qty),
            int(row.damage_qty),
            int(row.missing_qty),
            row.reported_by or "System / former user",
            format_business_datetime(row.recorded_at),
        )
        for row in result
    )
    output = xlsx_response_bytes(
        [
            "Shortage Report ID", "Source", "PO Number", "Dispatch ID", "Shipment ID", "Receipt ID",
            "Supplier Name", "Item Code", "NUPCO Code", "Item Name", "Expected Quantity", "Good Quantity",
            "Damage Quantity", "Missing Quantity", "Reported By", "Reported Date",
        ],
        rows,
        report_name="Shortage Report",
        sheet_name="Shortage Report",
        filters={"Search": q or None, "Source": source or None},
        summary_metrics=[
            ("SHORTAGE REPORTS", EXCEL_RECORD_COUNT),
            ("TOTAL MISSING QUANTITY", '=SUM(N9:N1048576)/2'),
        ],
        total_columns=["Missing Quantity"],
    )
    add_audit_event(
        module="shortage_reports",
        action="shortage_report_exported",
        summary="Shortage Reports Excel report was exported.",
        entity_type="shortage_report_export",
        metadata={"search": q or None, "source": source or None},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Shortage_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.get("/<int:report_id>")
@login_required
@shortage_view_required
def view_report(report_id: int):
    row = db.session.execute(shortage_report_by_id_statement(report_id)).scalar_one_or_none()
    if row is None:
        abort(404)
    return render_template("shortage_reports/view.html", shortage=row)
