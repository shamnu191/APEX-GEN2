"""Hospital Master + Hospital Codes; one canonical DB and no eager combination materialization."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

import hashlib
import io
from math import ceil

from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from flask_login import current_user, login_required
from sqlalchemy import and_, func, or_, select
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital, HospitalItemCode
from SIERRA_HEALTHCARE.app.modules.hospitals.services import (HospitalError, commit_workbook, iter_scoped_rows, make_workbook,
    preview_workbook, save_hospital, scoped_items, scoped_hospitals, set_code, iter_assigned_rows, LOOKUP_LIMIT)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier

hospital_list_bp = Blueprint("hospitals", __name__, url_prefix="/masters/hospitals", template_folder="templates")
hospital_codes_bp = Blueprint("hospital_codes", __name__, url_prefix="/masters/hospital-codes", template_folder="templates")


def _yes(value):
    return str(value or "").lower() in {"1", "true", "on", "yes"}


def _response_error(exc):
    db.session.rollback()
    return jsonify(ok=False, message=str(exc)), 400


def _excel(data, filename):
    return send_file(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name=filename)



def _filtered_list_hospitals(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get("q", "").strip()
    status = args.get("status", "")
    order = args.get("sort", "name")
    stmt = select(Hospital)
    if q: stmt = stmt.where(Hospital.name.ilike(f"%{q}%"))
    if status == "ACTIVE": stmt = stmt.where(Hospital.is_active.is_(True))
    if status == "INACTIVE": stmt = stmt.where(Hospital.is_active.is_(False))
    sort_by = {"name": Hospital.name, "created": Hospital.created_at, "updated": Hospital.updated_at, "status": Hospital.is_active}.get(order, Hospital.name)
    direction = args.get("direction", "asc")
    stmt = stmt.order_by(sort_by.desc() if direction == "desc" else sort_by.asc(), Hospital.id.asc())
    return stmt, q, status


@hospital_list_bp.get("/")
@login_required
@permission_required("hospital_list", "view")
def list_hospitals():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_hospitals(a)[0], {'status': enum('ACTIVE','INACTIVE')})
    stmt, q, status = _filtered_list_hospitals(request.args)
    page = paginate(stmt, page=request.args.get("page", 1, type=int))
    return render_template("hospitals/list.html", page=page, q=q, status_filter=status, can_edit=module_permissions(current_user, "hospital_list").edit)


@hospital_list_bp.get("/<int:hospital_id>/details")
@login_required
@permission_required("hospital_list", "view")
def hospital_details(hospital_id):
    row = db.get_or_404(Hospital, hospital_id)
    return jsonify(ok=True, hospital={"id": row.id, "name": row.name, "is_active": row.is_active, "created": format_business_date(row.created_at), "updated": format_business_date(row.updated_at)})


@hospital_list_bp.post("/create")
@login_required
@permission_required("hospital_list", "edit")
def create_hospital():
    data = request.get_json(silent=True) or request.form
    try:
        row = save_hospital(name=data.get("name"), active=_yes(data.get("is_active", True)), actor_id=current_user.id)
        return jsonify(ok=True, id=row.id)
    except HospitalError as exc: return _response_error(exc)


@hospital_list_bp.post("/<int:hospital_id>/update")
@login_required
@permission_required("hospital_list", "edit")
def update_hospital(hospital_id):
    data = request.get_json(silent=True) or request.form
    try:
        row = save_hospital(hospital_id=hospital_id, name=data.get("name"), active=_yes(data.get("is_active", True)), actor_id=current_user.id)
        return jsonify(ok=True, id=row.id)
    except HospitalError as exc: return _response_error(exc)


@hospital_list_bp.get("/export")
@login_required
@permission_required("hospital_list", "view")
def export_hospitals():
    from apex_runtime.report_filters import validate
    validate(choices={'status': ('ACTIVE', 'INACTIVE'), 'direction': ('desc', 'asc'),
        'sort': ('created', 'updated', 'name', 'status')})
    from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes
    stmt, _, _ = _filtered_list_hospitals(request.args)
    rows = ((h.name, "Active" if h.is_active else "Inactive", format_business_date(h.created_at), format_business_date(h.updated_at)) for h in db.session.scalars(stmt).yield_per(500))
    return _excel(xlsx_response_bytes(["Hospital Name", "Status", "Created Date", "Updated Date"], rows, report_name="Hospital List", sheet_name="Hospitals"), "APEX_Hospital_List.xlsx")


def _selection_filters(args=None):
    args = request.args if args is None else args
    def optional_int(name):
        value = str(args.get(name, "")).strip()
        if not value: return None
        try:
            num = int(value)
            if num <= 0: raise ValueError
            return num
        except ValueError: raise HospitalError(f"Invalid {name} filter.") from None
    return dict(hospital_id=optional_int("hospital_id"), supplier_id=optional_int("supplier_id"), item_type_id=optional_int("item_type_id"), q=args.get("q", "").strip()[:200])


def _coded_stmt(filters, status):
    """SQL-only filtering: assigned mappings across hospitals, or Item LEFT JOIN for one selected hospital."""
    hid = filters["hospital_id"]
    q = filters["q"]
    if hid is not None:
        stmt = (select(Item, HospitalItemCode.hospital_code, HospitalItemCode.id)
                .outerjoin(HospitalItemCode, and_(HospitalItemCode.item_id == Item.id, HospitalItemCode.hospital_id == hid)))
        if status == "ASSIGNED": stmt = stmt.where(HospitalItemCode.id.is_not(None))
        elif status == "MISSING": stmt = stmt.where(HospitalItemCode.id.is_(None))
    else:
        stmt = select(Item, HospitalItemCode.hospital_code, HospitalItemCode.id).join(HospitalItemCode, HospitalItemCode.item_id == Item.id)
        if status == "MISSING":
            raise HospitalError("Select a Hospital to filter items missing a code.")
    if filters["supplier_id"]: stmt = stmt.where(Item.supplier_id == filters["supplier_id"])
    if filters["item_type_id"]: stmt = stmt.where(Item.item_type_id == filters["item_type_id"])
    if q: stmt = stmt.where(or_(Item.item_code.ilike(f"%{q}%"), (Item.nupco_code.ilike(f"%{q}%") | Item.nupco_shared_code.ilike(f"%{q}%")), Item.item_name.ilike(f"%{q}%"), HospitalItemCode.hospital_code.ilike(f"%{q}%")))
    return stmt


def _ordered_codes(filters, status):
    stmt = _coded_stmt(filters, status)
    order_key = request.args.get("sort", "item")
    column = {"code": Item.item_code, "nupco": Item.nupco_code, "item": Item.item_name, "hospital_code": HospitalItemCode.hospital_code}.get(order_key, Item.item_name)
    stmt = stmt.order_by(column.asc(), Item.id.asc())
    if not filters["hospital_id"]:
        stmt = stmt.join(Hospital, Hospital.id == HospitalItemCode.hospital_id).add_columns(HospitalItemCode.hospital_id, Hospital.name)
    return stmt.order_by(HospitalItemCode.id.asc())


def _paginate_tuples(stmt, page_requested):
    total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    pages = max(1, ceil(total / per_page))
    page_number = page_requested if 1 <= page_requested <= pages else 1
    rows = db.session.execute(stmt.limit(per_page).offset((page_number - 1) * per_page)).all()
    return Page(items=rows, page=page_number, per_page=per_page, total=total)


@hospital_codes_bp.get("/")
@login_required
@permission_required("hospital_codes", "view")
def list_codes():
    if request.args.get('_facets') == '1':
        from SIERRA_HEALTHCARE.app.core.facets import hospital_code_facets
        return hospital_code_facets(current_user)
    try:
        filters = _selection_filters()
        status = str(request.args.get("code_status", "ALL")).upper()
        if status not in {"ALL", "ASSIGNED", "MISSING"}: status = "ALL"
        stmt = _ordered_codes(filters, status)
        page = _paginate_tuples(stmt, request.args.get("page", 1, type=int))
    except HospitalError as exc:
        return render_template("hospitals/error.html", message=str(exc)), 400
    hospital_search = request.args.get("hospital_search", "").strip()[:100]
    # Filter options load on demand through the existing scoped facet API.
    # Only the selected Hospital and this page's labels are needed initially.
    selected = db.session.get(Hospital, filters["hospital_id"]) if filters["hospital_id"] else None
    hospitals = [selected] if selected is not None else []
    suppliers = db.session.execute(select(Supplier.id, Supplier.name).where(
        Supplier.id == filters["supplier_id"])).all() if filters["supplier_id"] else []
    item_types = db.session.execute(select(ItemType.id, ItemType.name).where(
        ItemType.id == filters["item_type_id"])).all() if filters["item_type_id"] else []
    hospital_names = ({selected.id:selected.name} if selected is not None else
                      {int(row[3]):row[4] for row in page.items})
    permission = module_permissions(current_user, "hospital_codes")
    return render_template("hospitals/codes.html", page=page, filters=filters, status_filter=status, hospitals=hospitals, selected_hospital=selected,
        suppliers=suppliers, item_types=item_types, hospital_search=hospital_search, can_edit=permission.edit, can_import=module_permissions(current_user, "hospital_codes_import").edit,
        can_export=module_permissions(current_user, "hospital_codes_export").view, hospital_names=hospital_names)


@hospital_codes_bp.get("/<int:mapping_id>/details")
@login_required
@permission_required("hospital_codes", "view")
def code_details(mapping_id):
    row = db.get_or_404(HospitalItemCode, mapping_id)
    return jsonify(ok=True, mapping={"id": row.id, "hospital_id": row.hospital_id, "item_id": row.item_id, "hospital_code": row.hospital_code})


@hospital_codes_bp.get("/lookup-items")
@login_required
@permission_required("hospital_codes", "view")
def lookup_items():
    q = request.args.get("q", "").strip()
    if not q: return jsonify(ok=True, items=[], page=1, pages=1)
    stmt = scoped_items(q=q[:100])
    page = paginate(stmt, page=request.args.get("page", 1, type=int))
    return jsonify(ok=True, items=[{"id": row.id, "code": row.item_code, "nupco": row.nupco_code or "", "nupco_shared_code": row.nupco_shared_code or "", "name": row.item_name} for row in page.items], page=page.page, pages=page.pages)


@hospital_codes_bp.get("/lookup-hospitals")
@login_required
@permission_required("hospital_codes", "view")
def lookup_hospitals():
    q = request.args.get("q", "").strip()
    stmt = select(Hospital).where(Hospital.is_active.is_(True))
    if q: stmt = stmt.where(Hospital.name.ilike(f"%{q[:100]}%"))
    page = paginate(stmt.order_by(Hospital.name), page=request.args.get("page", 1, type=int))
    return jsonify(ok=True, hospitals=[{"id": row.id, "name": row.name} for row in page.items], page=page.page, pages=page.pages)


@hospital_codes_bp.post("/create")
@login_required
@permission_required("hospital_codes", "edit")
def create_code():
    data = request.get_json(silent=True) or request.form
    try:
        row = set_code(hospital_id=int(data.get("hospital_id")), item_id=int(data.get("item_id")), code=data.get("hospital_code"), actor_id=current_user.id)
        return jsonify(ok=True, id=row.id)
    except (HospitalError, ValueError, TypeError) as exc: return _response_error(exc)


@hospital_codes_bp.post("/<int:mapping_id>/update")
@login_required
@permission_required("hospital_codes", "edit")
def update_code(mapping_id):
    data = request.get_json(silent=True) or request.form
    row = db.get_or_404(HospitalItemCode, mapping_id)
    try:
        saved = set_code(hospital_id=row.hospital_id, item_id=row.item_id, code=data.get("hospital_code"), mapping_id=mapping_id, expected_code=data.get("expected_code"), actor_id=current_user.id)
        return jsonify(ok=True, id=saved.id)
    except HospitalError as exc: return _response_error(exc)


def _excel_catalog(filters):
    """Current master data for native XLSX dropdowns, independent of code rows."""
    hospital_stmt = scoped_hospitals(filters['hospital_id'])
    item_stmt = scoped_items(supplier_id=filters['supplier_id'], item_type_id=filters['item_type_id'], q=filters['q'])
    nh = db.session.scalar(select(func.count()).select_from(hospital_stmt.order_by(None).subquery())) or 0
    ni = db.session.scalar(select(func.count()).select_from(item_stmt.order_by(None).subquery())) or 0
    if nh > LOOKUP_LIMIT or ni > LOOKUP_LIMIT:
        raise HospitalError(f"Dropdown list too large ({nh:,} hospitals / {ni:,} items). Narrow the filters to {LOOKUP_LIMIT:,} entries or fewer.")
    hospitals = db.session.scalars(hospital_stmt).all()
    items = db.session.scalars(item_stmt).all()
    return hospitals, items


@hospital_codes_bp.get("/template")
@login_required
@permission_required("hospital_codes_export", "view")
def download_template():
    try:
        filters = _selection_filters()
        hospitals, items = _excel_catalog(filters)
        # Blank dropdown rows by default; prefill remains opt-in for edits.
        prefill = str(request.args.get('prefill', '')).lower() in ('1','true','yes')
        existing_rows = iter_scoped_rows(**filters, status='ASSIGNED') if prefill else ()
        return _excel(make_workbook(hospitals=hospitals, items=items, rows=existing_rows), 'APEX_Hospital_Codes_Template.xlsx')
    except HospitalError as exc: return render_template('hospitals/error.html', message=str(exc)), 400


@hospital_codes_bp.get("/export")
@login_required
@permission_required("hospital_codes_export", "view")
def export_codes():
    from apex_runtime.report_filters import validate
    validate(ids=('hospital_id', 'supplier_id', 'item_type_id'), choices={'code_status': ('ALL', 'MISSING', 'ASSIGNED'),
        'sort': ('code', 'nupco', 'item', 'hospital_code')})
    try:
        filters = _selection_filters()
        hospitals, items = _excel_catalog(filters)
        status = str(request.args.get('code_status', 'ALL')).upper()
        if status not in {'ALL','ASSIGNED','MISSING'}: status = 'ALL'
        # Use the exact list projection, including search by Hospital Code,
        # a selected hospital's missing rows and the applied column order.
        from .services import EXPORT_LIMIT
        statement = _ordered_codes(filters, status)
        count = db.session.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
        if count > EXPORT_LIMIT:
            raise HospitalError(f"Narrow the selection to {EXPORT_LIMIT:,} rows or fewer.")
        if filters['hospital_id']:
            statement = statement.join(Hospital, Hospital.id == filters['hospital_id'])
        report = statement.with_only_columns(Hospital, Item, HospitalItemCode.hospital_code, maintain_column_froms=True)
        rows = db.session.execute(report.execution_options(yield_per=500))
        return _excel(make_workbook(hospitals=hospitals, items=items, rows=rows, template=False), 'APEX_Hospital_Codes_Export.xlsx')
    except HospitalError as exc: return render_template('hospitals/error.html', message=str(exc)), 400


def _read_upload():
    obj = request.files.get("file")
    if not obj or not str(obj.filename or "").lower().endswith(".xlsx"):
        raise HospitalError("Select the generated .xlsx template.")
    content = obj.read(12 * 1024 * 1024 + 1)
    if not content or len(content) > 12 * 1024 * 1024:
        raise HospitalError("Workbook is empty or larger than 12 MB.")
    return content


@hospital_codes_bp.post("/import/preview")
@login_required
@permission_required("hospital_codes_import", "edit")
def preview_import():
    try:
        content = _read_upload()
        result = preview_workbook(io.BytesIO(content))
        result.pop("changes", None)
        from itsdangerous import URLSafeTimedSerializer
        fingerprint = hashlib.sha256(content).hexdigest()
        preview_token = URLSafeTimedSerializer(business_signing_key(), salt="apex-hospital-import-preview").dumps([current_user.id, fingerprint])
        return jsonify(ok=True, **result, fingerprint=fingerprint, preview_token=preview_token)
    except HospitalError as exc: return _response_error(exc)


@hospital_codes_bp.post("/import/commit")
@login_required
@permission_required("hospital_codes_import", "edit")
def commit_import():
    try:
        content = _read_upload()
        fingerprint = str(request.form.get("fingerprint") or "")
        token = str(request.form.get("preview_token") or "")
        from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
        try:
            prior = URLSafeTimedSerializer(business_signing_key(), salt="apex-hospital-import-preview").loads(token, max_age=1800)
        except (BadSignature, SignatureExpired):
            raise HospitalError("Import preview expired. Preview the workbook again.") from None
        if not fingerprint or len(fingerprint) != 64 or prior != [current_user.id, fingerprint]:
            raise HospitalError("Preview the exact workbook before importing.")
        counts = commit_workbook(io.BytesIO(content), actor_id=current_user.id, expected_hash=fingerprint)
        return jsonify(ok=True, counts=counts, message="Hospital Codes imported successfully.")
    except HospitalError as exc: return _response_error(exc)
