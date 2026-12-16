from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from werkzeug.utils import secure_filename

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, location_template_bytes, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.forms import LocationForm, LocationUploadForm
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.aisle_storage import location_presentation, storage_edit_version, update_aisle_storage
from SIERRA_HEALTHCARE.app.modules.locations.queries import location_list_statement
from SIERRA_HEALTHCARE.app.modules.locations.services import ImportPreview, ImportRow, LocationDuplicateError, LocationValidationError, create_location, import_valid_rows, remove_location, update_location, validate_import_file
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouses.services import active_warehouses

bp = Blueprint("locations", __name__, url_prefix="/locations", template_folder="templates")
location_view_required = permission_required("locations", "view")
location_edit_required = permission_required("locations", "edit")


def _preview_dir() -> Path:
    from SIERRA_HEALTHCARE.app.independent.database import target
    root = Path(current_app.instance_path)
    if target() == 'life':
        root = root / 'sierra_life'
    path = root / "location_import_previews"; path.mkdir(parents=True, exist_ok=True); return path

def _cleanup_old_previews(max_age_seconds: int = 24 * 60 * 60) -> None:
    cutoff=time.time()-max_age_seconds
    for path in _preview_dir().glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff: path.unlink(missing_ok=True)
        except OSError: pass

def _preview_path(token: str) -> Path:
    if len(token)!=48 or any(ch not in "0123456789abcdef" for ch in token): raise LocationValidationError("Invalid or expired import preview.")
    return _preview_dir()/f"{token}.json"

def _save_preview(rows: tuple[ImportRow,...]) -> str:
    _cleanup_old_previews(); token=secrets.token_hex(24)
    _preview_path(token).write_text(json.dumps({'version':2,'actor_id':int(current_user.id),'rows':[row.as_dict() for row in rows]},ensure_ascii=False),encoding="utf-8")
    return token

def _load_preview(token: str) -> list[dict]:
    path=_preview_path(token)
    if not path.is_file(): raise LocationValidationError("This import preview has expired. Upload the Excel file again.")
    try: value=json.loads(path.read_text(encoding="utf-8"))
    except (OSError,json.JSONDecodeError): raise LocationValidationError("This import preview could not be read. Upload the Excel file again.") from None
    if isinstance(value,list):return value
    if not isinstance(value,dict) or value.get('actor_id')!=int(current_user.id) or not isinstance(value.get('rows'),list):
        raise LocationValidationError('This import preview belongs to another user or is no longer valid.')
    return value['rows']


def _location_payload(location: Location, *, can_edit: bool) -> dict:
    warehouse=location.warehouse
    code=warehouse.warehouse_code if warehouse else location.main_location
    return {
        "id": int(location.id), "location_ref": location.location_ref,
        "warehouse_id": int(location.warehouse_id) if location.warehouse_id is not None else None,
        "warehouse_code": code, "warehouse_name": warehouse.warehouse_name if warehouse else "Legacy / Unmapped",
        "warehouse_rack_based": bool(warehouse.is_rack_based) if warehouse else bool(location.rack),
        "main_location": location.main_location, "rack": location.rack or "", "level": location.level or "",
        "level_display": location.level or "Not Applicable",
        "location_kind": location.location_kind, "aisle_name": location.aisle_name or "",
        "aisle_purpose": location.aisle_purpose or "", "allocation_eligible": bool(location.allocation_eligible),
        "display_location": location.display_name,
        "is_active": bool(location.is_active), "status": "Active" if location.is_active else "Inactive",
        "created_at": format_business_date(location.created_at), "updated_at": format_business_date(location.updated_at),
        "can_edit": bool(can_edit and (not location.is_system or location.location_kind == LOCATION_KIND_AISLE)),
        "can_remove": bool(can_edit and not location.is_system),
        **location_presentation(location),
        "storage_edit_version": storage_edit_version(location) if location.location_kind == LOCATION_KIND_AISLE else None,
    }


def _parse_boolean(value) -> bool:
    if isinstance(value,bool): return value
    if value is None: return False
    return str(value).strip().lower() in {"1","true","yes","on","active"}


def _warehouse_choices() -> list[tuple[int,str]]:
    return [(row.id, f"{row.warehouse_code} — {row.warehouse_name}") for row in active_warehouses()]


@bp.get("/")
@login_required
@location_view_required
def list_locations():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import location_facets
        return location_facets(current_user)
    q=request.args.get("q","").strip(); status_filter=str(request.args.get("status","") or "").strip().upper()
    if status_filter not in {"ACTIVE","INACTIVE"}: status_filter=""
    warehouse_id=request.args.get("warehouse_id",type=int)
    locations_page=paginate(location_list_statement(q,status=status_filter,warehouse_id=warehouse_id),page=request.args.get("page",1,type=int))
    return render_template("locations/list.html",locations_page=locations_page,q=q,status_filter=status_filter,warehouse_filter=warehouse_id,warehouses=list(db.session.scalars(select(Warehouse).where(Warehouse.id==warehouse_id,Warehouse.is_active.is_(True)))) if warehouse_id else [],location_permissions=module_permissions(current_user,"locations"),auto_open_location=request.args.get("open_location",type=int),location_presentation=location_presentation)


@bp.route("/add",methods=["GET","POST"])
@login_required
@location_edit_required
def add_location():
    form=LocationForm(); form.warehouse_id.choices=_warehouse_choices()
    if form.validate_on_submit():
        try:
            location=create_location(actor_id=current_user.id,warehouse_id=form.warehouse_id.data,rack=form.rack.data,level=form.level.data,
                location_kind=form.location_kind.data,holding_name=form.holding_name.data)
            flash(f"Location {location.location_ref} created successfully.","success"); return redirect(url_for("locations.list_locations"))
        except (LocationValidationError,LocationDuplicateError) as exc: flash(str(exc),"error")
    warehouse_config={str(row.id):{"code":row.warehouse_code,"is_rack_based":bool(row.is_rack_based)} for row in active_warehouses()}
    return render_template("locations/form.html",form=form,warehouse_config=warehouse_config)


@bp.get("/<int:location_id>/details")
@login_required
@location_view_required
def location_details(location_id:int):
    location=db.get_or_404(Location,location_id); _=location.warehouse
    return jsonify({"ok":True,"location":_location_payload(location,can_edit=module_permissions(current_user,"locations").edit),"warehouses":[{"id":row.id,"code":row.warehouse_code,"name":row.warehouse_name,"is_rack_based":bool(row.is_rack_based)} for row in active_warehouses()]})


@bp.post("/<int:location_id>/update")
@login_required
@location_edit_required
def update_location_popup(location_id:int):
    location=db.get_or_404(Location,location_id); data=request.get_json(silent=True) or request.form
    if not _parse_boolean(data.get("edit_enabled")): return jsonify({"ok":False,"message":"Enable Edit before saving changes."}),400
    try:
        if location.location_kind == LOCATION_KIND_AISLE:
            # Storage approval only. Geometry/name/status remain in their current
            # Layout Designer workflow; no duplicate Location is created here.
            location = update_aisle_storage(location, actor_id=current_user.id,
                storage_use=data.get("storage_use"), edit_reason=data.get("edit_reason"),
                expected_version=data.get("storage_edit_version"))
        else:
            update_location(location,actor_id=current_user.id,warehouse_id=data.get("warehouse_id"),rack=data.get("rack"),level=data.get("level"),is_active=location.is_active if "is_active" not in data else _parse_boolean(data.get("is_active")),edit_reason=data.get("edit_reason"))
    except (LocationValidationError,LocationDuplicateError) as exc: return jsonify({"ok":False,"message":str(exc)}),400
    _=location.warehouse
    return jsonify({"ok":True,"message":f"Location {location.location_ref} updated successfully.","location":_location_payload(location,can_edit=True)})


@bp.post("/<int:location_id>/remove")
@login_required
@location_edit_required
def remove_location_record(location_id:int):
    location=db.get_or_404(Location,location_id); data=request.get_json(silent=True) or request.form; reason=data.get("reason"); password=data.get("password")
    if not str(reason or "").strip(): return jsonify({"ok":False,"message":"Reason for removal is required."}),400
    if not str(password or ""): return jsonify({"ok":False,"message":"Current Password is required."}),400
    if not verify_current_password(current_user,password): return jsonify({"ok":False,"message":"Password verification failed."}),400
    try: remove_location(location,actor_id=current_user.id,removal_reason=reason)
    except (LocationValidationError,LocationDuplicateError) as exc: return jsonify({"ok":False,"message":str(exc)}),400
    return jsonify({"ok":True,"message":f"Location {location.location_ref} removed from future use.","location":_location_payload(location,can_edit=True)})


@bp.get("/template.xlsx")
@login_required
@location_view_required
def download_template():
    warehouses=[{"warehouse_id":row.id,"warehouse_code":row.warehouse_code,"warehouse_name":row.warehouse_name,"is_rack_based":bool(row.is_rack_based)} for row in active_warehouses()]
    return send_file(location_template_bytes(warehouses=warehouses),as_attachment=True,download_name="location_import_template.xlsx",mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/upload",methods=["GET","POST"])
@login_required
@location_edit_required
def upload_locations():
    form=LocationUploadForm()
    if form.validate_on_submit():
        upload=form.file.data; safe_name=secure_filename(upload.filename or "locations.xlsx"); token=secrets.token_hex(24); temp_path=_preview_dir()/f"upload-{token}-{safe_name}"; upload.save(temp_path)
        try: preview=validate_import_file(temp_path); preview_token=_save_preview(preview.rows)
        except LocationValidationError as exc: flash(str(exc),"error"); return render_template("locations/upload.html",form=form)
        finally: temp_path.unlink(missing_ok=True)
        return redirect(url_for('locations.upload_preview',token=preview_token))
    return render_template("locations/upload.html",form=form)


@bp.get('/upload/preview/<token>')
@login_required
@location_edit_required
def upload_preview(token):
    try:rows=tuple(ImportRow(**row) for row in _load_preview(token))
    except LocationValidationError as exc:flash(str(exc),'error');return redirect(url_for('locations.upload_locations'))
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page=list_size()
    total=len(rows);page=max(1,request.args.get('page',1,type=int) or 1)
    if (page-1)*per_page>=total:page=1
    window=Page(list(rows[(page-1)*per_page:page*per_page]),page,per_page,total)
    return render_template('locations/preview.html',preview=ImportPreview(rows),preview_page=window,preview_token=token)


@bp.post("/upload/confirm")
@login_required
@location_edit_required
def confirm_upload():
    token=request.form.get("preview_token","")
    try:
        rows=_load_preview(token); created=import_valid_rows([row for row in rows if not row.get("errors")],actor_id=current_user.id); _preview_path(token).unlink(missing_ok=True)
        flash(f"Imported {len(created)} Location(s) successfully.","success"); return redirect(url_for("locations.list_locations"))
    except (LocationValidationError,LocationDuplicateError) as exc: flash(str(exc),"error"); return redirect(url_for("locations.upload_locations"))


@bp.get("/export.xlsx")
@login_required
@location_view_required
def export_locations():
    from apex_runtime.report_filters import validate
    validate(ids=('warehouse_id',), choices={'status': ('ACTIVE', 'INACTIVE')}, fields=())
    q=request.args.get("q","").strip(); status_filter=str(request.args.get("status","") or "").strip().upper(); warehouse_id=request.args.get("warehouse_id",type=int)
    if status_filter not in {"ACTIVE","INACTIVE"}: status_filter=""
    result=db.session.execute(location_list_statement(q,status=status_filter,warehouse_id=warehouse_id).execution_options(stream_results=True, max_row_buffer=1000)).scalars().yield_per(1000)
    rows=((location.location_ref,location.warehouse_code,location.warehouse.warehouse_name if location.warehouse else "Legacy / Unmapped",location.rack or "",location.level or "",location.display_name,"Active" if location.is_active else "Inactive",format_business_datetime(location.created_at),format_business_datetime(location.updated_at)) for location in result)
    output=xlsx_response_bytes(["Location ID","Warehouse Code","Warehouse Name","Rack","Level","Display Location","Status","Created Date (Asia/Riyadh)","Updated Date (Asia/Riyadh)"],rows,report_name="Location Master Report",sheet_name="Locations",filters={"Search":q or None,"Status":status_filter.title() if status_filter else None,"Warehouse ID":warehouse_id})
    add_audit_event(module="locations",action="location_exported",summary="Location Master Excel report was exported.",entity_type="location_report",metadata={"search":q or None,"status":status_filter or None,"warehouse_id":warehouse_id},actor_id=current_user.id); db.session.commit()
    return send_file(output,as_attachment=True,download_name=excel_report_filename("Location_Master_Report"),mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
