"""Read-only Request Report HTTP views and complete filtered Excel export."""
from contextlib import contextmanager
from datetime import date

from flask import Blueprint, abort, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import Session

from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
from SIERRA_HEALTHCARE.app.core.pagination import Page
from SIERRA_HEALTHCARE.app.core.queue_sort import current_order
from SIERRA_HEALTHCARE.app.core.report_snapshot import report_snapshot
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize

from .presentation import (COLUMNS, DELIVERY_STATUSES, FILTER_KEYS, REQUEST_TYPES,
                           SUMMARY_FIELDS, TEXT_FILTERS, display_value, export_value)
from . import services


bp = Blueprint("request_report", __name__, url_prefix="/operations/request-report",
               template_folder="templates")


@contextmanager
def _report_session():
    """One read-only snapshot, without compiling thousands of short JIT paths.

    The source/authorization projection is deliberately shared across historical
    routes. On a small App Platform CPU its JIT compilation costs substantially
    more than executing the indexed query. This setting lives only for this
    report transaction; business sessions and server configuration are unchanged.
    """
    with report_snapshot() as connection, Session(bind=connection, autoflush=False,
                                                 expire_on_commit=False) as session:
        connection.exec_driver_sql("SET LOCAL jit = off")
        yield session


@bp.record_once
def register_presentation(state):
    # Reuse each workspace's existing preference stores; no report settings table.
    from apex_runtime.list_pagination import LISTS
    from SIERRA_HEALTHCARE.app.core.queue_sort import QUEUES
    LISTS.setdefault("request_report.index", "page")
    QUEUES.setdefault("request_report.index", ())


@bp.before_request
@login_required
def access():
    try:
        authorize(current_user, "operations_request_report")
    except PermissionError as exc:
        abort(403, description=str(exc))


@bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.context_processor
def report_context():
    return {"rr_display": display_value,
            "page_navigation": {"kind": "main", "list_url": url_for("request_report.index"),
                "back_url": url_for("auth.module_hub", module_key="operations"),
                "label": "Operations", "workspace": "healthcare", "endpoint": request.endpoint}}


def _filters():
    values = {key: request.args.get(key, "").strip()[:250] for key in FILTER_KEYS}
    for start, end in (("request_date_from", "request_date_to"),
                       ("delivery_date_from", "delivery_date_to")):
        for key in (start, end):
            if values[key]:
                try:
                    date.fromisoformat(values[key])
                except ValueError:
                    abort(400, description="Enter a valid report date.")
        if values[start] and values[end] and values[start] > values[end]:
            abort(400, description="The report start date must not follow its end date.")
    return {key: value for key, value in values.items() if value and value != "all"}


def _sort():
    value = request.args.get("queue_order") or request.args.get("sort") or current_order()
    return "oldest" if value == "oldest" else "newest"


@bp.get("/")
def index():
    filters = _filters()
    per_page = list_size()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    order = _sort()
    with _report_session() as session:
        data = services.report_page(current_user, filters, page=page, per_page=per_page,
                                    sort=order, session=session)
    pagination = Page(data["rows"], data["page"], data["per_page"], data["total_lines"])
    return render_template("request_report/index.html", report=data, pagination=pagination,
                           columns=COLUMNS, filters=filters, order=order, summary_fields=SUMMARY_FIELDS,
                           text_filters=TEXT_FILTERS, request_types=REQUEST_TYPES,
                           delivery_statuses=DELIVERY_STATUSES)


@bp.get("/summary")
def summary():
    with _report_session() as session:
        values = services.report_summary(current_user, _filters(), session=session)
    return render_template("request_report/_summary.html", summary=values,
                           summary_fields=SUMMARY_FIELDS)


@bp.get("/<source_kind>/<source_id>/<source_line_id>/details")
def details(source_kind, source_id, source_line_id):
    if source_kind not in {"drq", "drq_header", "celiac_intake", "asn", "direct_invoice", "direct_note"} or any(
        not value.isascii() or not value.isdecimal() or len(value) > 19
        or not 0 < int(value) <= 9223372036854775807 for value in (source_id, source_line_id)
    ):
        abort(404)
    with _report_session() as session:
        try:
            row = services.report_details(current_user, source_kind, source_id, source_line_id,
                                          session=session)
        except PermissionError as exc:
            abort(403, description=str(exc))
        except (LookupError, ValueError):
            abort(404)
    if not row:
        abort(404)
    return render_template("request_report/details.html", row=row)


@bp.get("/export.xlsx")
def export():
    from apex_runtime.report_filters import validate
    validate(fields=(*FILTER_KEYS, 'origin_workspace', 'sort', 'action_required'),
             choices={'request_frequency': ('first', 'repeated', 'all')})
    filters = _filters()
    order = _sort()
    headers = [column["label"] for column in COLUMNS]
    reference_columns = [c["label"] for c in COLUMNS if c["format"] != "number"]
    with _report_session() as session:
        summary = services.report_summary(current_user, filters, session=session)
        rows = (tuple(export_value(row, column) for column in COLUMNS)
                for row in services.iter_export_rows(current_user, filters, sort=order, session=session))
        file = xlsx_response_bytes(headers, rows, report_name="Request Report", sheet_name="Request Report",
            filters={key.replace("_", " ").title(): value for key, value in filters.items()},
            summary_metrics=[("Unique Requests", summary.get("total_requests", 0)),
                             ("Report Rows", summary.get("total_lines", 0)),
                             ("Recorded Source Item Lines", summary.get("recorded_item_lines", summary.get("total_lines", 0))),
                             ("Requests Without Recorded Item Lines", summary.get("requests_without_recorded_lines", 0))],
            text_columns=reference_columns,
            wrap_columns=[c["label"] for c in COLUMNS if c["wrap_allowed"]],
            column_widths={c["label"]: min(48, max(13, c["default_width"] / 7)) for c in COLUMNS})
    return send_file(file, as_attachment=True, download_name="APEX_Request_Report.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
