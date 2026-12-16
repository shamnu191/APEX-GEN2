from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.delivery_cost_access import delivery_cost_allowed, delivery_cost_item_predicate
from SIERRA_LIFE.app.core.excel import excel_report_filename, xlsx_response_bytes
from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_LIFE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.items.forms import ItemForm, ItemUploadForm
from SIERRA_LIFE.app.modules.items.models import Item, MeasurementUnit
from SIERRA_LIFE.app.modules.items.excel import item_template_bytes
from SIERRA_LIFE.app.modules.items.units import option as unit_option, search_units
from SIERRA_LIFE.app.modules.item_types.models import ItemType
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.items.product_images import delete_product_image, image_key, product_image_source, save_optimized_product_image
from SIERRA_LIFE.app.modules.items.queries import item_list_statement
from SIERRA_LIFE.app.modules.items.services import (
    ImportRow,
    ImportPreview,
    ItemDuplicateError,
    ItemValidationError,
    create_item,
    deactivate_item,
    import_valid_rows,
    update_item,
    remove_item,
    validate_import_file,
)

bp = Blueprint("items", __name__, url_prefix="/items", template_folder="templates")
item_view_required = permission_required("items", "view")
item_edit_required = permission_required("items", "edit")


@bp.before_request
def protect_delivery_cost_item():
    """A deep link cannot bypass the same Item policy as lists and exports."""
    if not current_user.is_authenticated or delivery_cost_allowed(current_user):
        return None
    item_id = (request.view_args or {}).get("item_id")
    if item_id is not None and db.session.scalar(select(Item.id).where(
        Item.id == item_id, delivery_cost_item_predicate(),
    )) is not None:
        abort(404)
    return None


@bp.before_request
def classified_master_entry():
    """Keep historical links and lookups, retire the old generic write surface."""
    if not current_user.is_authenticated:
        return None
    endpoint = request.endpoint or ""
    if endpoint in ("items.lookup_item_types", "items.lookup_units", "items.product_image_file"):
        return None
    if request.method not in ("GET","HEAD"):
        abort(410)
    from ..flow.master_models import FactoryItem
    from ..flow.common import can
    item_id = (request.view_args or {}).get("item_id") or request.args.get("open_item",type=int)
    if item_id and 0 < item_id <= 9223372036854775807:
        profile = db.session.get(FactoryItem, item_id)
        return redirect(url_for("flow.master_details",kind=profile.kind.lower() if profile else "finished", item_id=item_id))
    target = "flow.finished_products" if can(("masters","bom")) else "flow.raw_materials"
    return redirect(url_for(target, q=request.args.get("q","")[:300]))


def _preview_dir() -> Path:
    from SIERRA_LIFE.app.independent.database import target
    path = Path(current_app.instance_path) / target() / "item_import_previews"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup_old_previews(max_age_seconds: int = 24 * 60 * 60) -> None:
    cutoff = time.time() - max_age_seconds
    for path in _preview_dir().glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _preview_path(token: str) -> Path:
    if len(token) != 48 or any(ch not in "0123456789abcdef" for ch in token):
        raise ItemValidationError("Invalid or expired import preview.")
    return _preview_dir() / f"{token}.json"


def _save_preview(rows: tuple[ImportRow, ...], *, edit_reason=None) -> str:
    _cleanup_old_previews()
    token = secrets.token_hex(24)
    payload = {"user_id": int(current_user.id), "rows": [row.as_dict() for row in rows], "edit_reason": edit_reason}
    _preview_path(token).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return token


def _load_preview(token: str, *, include_metadata=False):
    path = _preview_path(token)
    if not path.is_file():
        raise ItemValidationError("This import preview has expired. Upload the Excel file again.")
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ItemValidationError("This import preview could not be read. Upload the Excel file again.") from None
    edit_reason = None
    if isinstance(rows, dict):
        if rows.get("user_id") != int(current_user.id):
            raise ItemValidationError("This import preview belongs to another user.")
        edit_reason = rows.get("edit_reason")
        rows = rows.get("rows")
    if not isinstance(rows, list):
        raise ItemValidationError("This import preview could not be read. Upload the Excel file again.")
    return (rows, edit_reason) if include_metadata else rows


def _item_payload(item: Item, *, can_edit: bool) -> dict:
    return {
        "id": str(item.id),
        "item_ref": item.item_ref,
        "item_code": item.item_code,
        "nupco_code": item.nupco_code,
        "item_name": item.item_name,
        "item_type": item.item_type_master.code if item.item_type_master else item.item_type,
        "item_type_id": str(item.item_type_id) if item.item_type_id is not None else None,
        "item_type_name": item.item_type_master.name if item.item_type_master else item.item_type,
        "supplier_id": str(item.supplier_id),
        "uom_id": str(item.uom_id) if item.uom_id is not None else None,
        "uom_name": item.uom.name if item.uom else "",
        "uom_display": item.uom_display,
        "uom_label": unit_option(item.uom)["label"] if item.uom else item.uom_display,
        "uom_code": item.uom.code if item.uom else "",
        "uom_kind": item.uom.kind if item.uom else None,
        "uom_is_custom": bool(item.uom and item.uom.kind == "CUSTOM"),
        "uom_legacy_value": item.uom_legacy_value,
        "uom_correction_required": bool(item.uom_correction_required),
        "uom_needs_review": bool(item.uom_correction_required),
        "supplier_name": item.supplier.name if item.supplier else item.manufacturer,
        "supplier_email": item.supplier.email if item.supplier else item.email,
        "supplier_rep_name": item.supplier.rep_name if item.supplier and item.supplier.rep_name else "",
        "supplier_contact_number": item.supplier.contact_number if item.supplier and item.supplier.contact_number else "",
        "supplier_address": item.supplier.address if item.supplier and item.supplier.address else "",
        "manufacturer": item.supplier.name if item.supplier else item.manufacturer,
        "email": item.supplier.email if item.supplier else item.email,
        "has_product_image": bool(item.product_image_path),
        "product_image_url": (url_for("items.product_image_file", image_key=image_key(item.product_image_path)) if image_key(item.product_image_path) else None),
        "is_active": bool(item.is_active),
        "status": "Active" if item.is_active else "Inactive",
        "created_at": format_business_date(item.created_at),
        "updated_at": format_business_date(item.updated_at),
        "can_edit": bool(can_edit),
        "can_remove": bool(can_edit),  # current Edit permission; ready for a dedicated remove permission later
    }


def _parse_boolean(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on", "active"}


@bp.get("/")
@login_required
@item_view_required
def list_items():
    if request.args.get("_facets") == "1":
        from SIERRA_LIFE.app.core.facets import item_master_facets
        return item_master_facets(current_user)
    q = request.args.get("q", "").strip()
    status_filter = str(request.args.get("status", "") or "").strip().upper()
    if status_filter not in {"ACTIVE", "INACTIVE"}:
        status_filter = ""
    page = request.args.get("page", 1, type=int)
    items_page = paginate(item_list_statement(q, status=status_filter, user=current_user), page=page)
    permissions = module_permissions(current_user, "items")
    item_types = []  # Modal choices load only when the user enables editing.
    return render_template(
        "items/list.html",
        items_page=items_page,
        q=q,
        status_filter=status_filter,
        item_permissions=permissions,
        auto_open_item=request.args.get("open_item", type=int),
        item_types=item_types,
    )


@bp.get("/lookup/item-types")
@login_required
@item_edit_required
def lookup_item_types():
    q = str(request.args.get("q") or "").strip()[:300]
    stmt = select(ItemType.id, ItemType.code, ItemType.name).where(ItemType.is_active.is_(True))
    if q:
        pattern = "%" + q + "%"
        stmt = stmt.where(or_(ItemType.code.ilike(pattern), ItemType.name.ilike(pattern)))
    rows = list(db.session.execute(stmt.order_by(ItemType.code, ItemType.id).limit(51)))
    return jsonify(ok=True, results=[{"id": str(row.id), "label": f"{row.code} — {row.name}"} for row in rows[:50]], more=len(rows) > 50)


@bp.get("/lookup/suppliers")
@login_required
@item_edit_required
def lookup_suppliers():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(results=[])
    pattern = f"%{q}%"
    rows = list(db.session.execute(
        select(Supplier).where(
            Supplier.is_active.is_(True),
            or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern), Supplier.rep_name.ilike(pattern), Supplier.supplier_ref.ilike(pattern)),
        ).order_by(Supplier.name.asc(), Supplier.id.asc()).limit(20)
    ).scalars())
    return jsonify(results=[{
        "supplier_id": str(row.id), "supplier_ref": row.supplier_ref, "supplier_name": row.name,
        "supplier_email": row.email, "rep_name": row.rep_name or "", "contact_number": row.contact_number or "", "address": row.address or "",
    } for row in rows])


@bp.get("/lookup/units")
@login_required
@item_edit_required
def lookup_units():
    results, more = search_units(request.args.get("q", ""))
    response = jsonify(ok=True, results=results, more=more, has_more=more)
    # Private lookup results change immediately after a custom unit is saved.
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.route("/add", methods=["GET", "POST"])
@login_required
@item_edit_required
def add_item():
    form = ItemForm()
    uom_choices = []
    if form.validate_on_submit():
        try:
            item = create_item(actor_id=current_user.id, item_code=form.item_code.data,
                               item_name=form.item_name.data, supplier_id=form.supplier_id.data,
                               uom_id=form.uom_id.data, custom_unit_name=form.custom_unit_name.data)
            flash(f"Item {item.item_ref} created successfully.", "success")
            return redirect(url_for("items.list_items"))
        except (ItemValidationError, ItemDuplicateError) as exc:
            uom_choices = exc.choices
            flash(str(exc), "error")
    supplier_record = None
    uom_record = None
    for value, model, key in ((form.supplier_id.data, Supplier, "supplier"), (form.uom_id.data, MeasurementUnit, "unit")):
        raw = str(value or "")
        if raw.isascii() and raw.isdigit() and 0 < int(raw) <= 9223372036854775807:
            record = db.session.get(model, int(raw))
            if key == "supplier": supplier_record = record
            else: uom_record = record
    return render_template("items/form.html", form=form, item=None,
                           supplier_lookup_url=url_for("items.lookup_suppliers"), supplier_record=supplier_record,
                           uom_record=uom_record, uom_selected_text=unit_option(uom_record)["label"] if uom_record else "",
                           uom_choices=uom_choices)


@bp.get("/<int:item_id>/details")
@login_required
@item_view_required
def item_details(item_id: int):
    # Primary-key lookup retrieves only the requested Item, never the full table.
    item = db.session.execute(select(Item).options(joinedload(Item.supplier), joinedload(Item.item_type_master), joinedload(Item.uom)).where(Item.id == item_id)).scalar_one_or_none()
    if item is None: abort(404)
    permissions = module_permissions(current_user, "items")
    return jsonify({"ok": True, "item": _item_payload(item, can_edit=permissions.edit)})


@bp.post("/<int:item_id>/update")
@login_required
@item_edit_required
def update_item_popup(item_id: int):
    item = db.get_or_404(Item, item_id)
    is_multipart = bool(request.files) or str(request.content_type or "").startswith("multipart/form-data")
    data = request.form if is_multipart else (request.get_json(silent=True) or request.form)
    old_image = item.product_image_path
    new_image = None
    image_changed = False
    try:
        if not _parse_boolean(data.get("edit_enabled")):
            return jsonify({"ok": False, "message": "Enable Edit before saving changes."}), 400
        upload = request.files.get("product_image") if is_multipart else None
        remove_image = _parse_boolean(data.get("remove_product_image"))
        if upload is not None and str(upload.filename or "").strip() and remove_image:
            return jsonify({"ok": False, "message": "Choose either Replace Image or Remove Image, not both."}), 400
        if upload is not None and str(upload.filename or "").strip():
            new_image = save_optimized_product_image(upload)
            image_changed = True
        elif remove_image and old_image:
            new_image = None
            image_changed = True

        update_kwargs = dict(
            actor_id=current_user.id,
            item_code=data.get("item_code", item.item_code),
            nupco_code=data.get("nupco_code", item.nupco_code),
            item_name=data.get("item_name", item.item_name),
            uom_id=data.get("uom_id", item.uom_id),
            custom_unit_name=data.get("custom_unit_name"),
            item_type_id=data.get("item_type_id", item.item_type_id),
            supplier_id=data.get("supplier_id", item.supplier_id),
            is_active=item.is_active if "is_active" not in data else _parse_boolean(data.get("is_active")),
            edit_reason=data.get("edit_reason"),
        )
        if image_changed:
            update_kwargs["product_image_path"] = new_image
        update_item(item, **update_kwargs)
    except (ItemValidationError, ItemDuplicateError) as exc:
        if image_changed and new_image:
            delete_product_image(new_image)
        return jsonify({"ok": False, "message": str(exc), "choices": exc.choices}), 400
    except Exception:
        if image_changed and new_image:
            delete_product_image(new_image)
        raise

    if image_changed and old_image and old_image != item.product_image_path:
        delete_product_image(old_image)
    return jsonify(
        {
            "ok": True,
            "message": f"Item {item.item_ref} updated successfully.",
            "item": _item_payload(item, can_edit=True),
        }
    )


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@login_required
@item_edit_required
def edit_item(item_id: int):
    """Compatibility route for Phase 2 links/tests; UI editing is now modal-only."""
    item = db.get_or_404(Item, item_id)
    if request.method == "GET":
        return redirect(url_for("items.list_items", open_item=item_id))

    # Keep old form POSTs working while enforcing the same server-side Edit permission.
    try:
        update_item(
            item,
            actor_id=current_user.id,
            item_code=request.form.get("item_code", item.item_code),
            nupco_code=request.form.get("nupco_code", item.nupco_code),
            item_name=request.form.get("item_name", item.item_name),
            uom_id=request.form.get("uom_id", item.uom_id),
            custom_unit_name=request.form.get("custom_unit_name"),
            item_type_id=request.form.get("item_type_id", item.item_type_id),
            supplier_id=request.form.get("supplier_id", item.supplier_id),
            is_active=item.is_active,
            edit_reason=request.form.get("edit_reason"),
        )
        flash(f"Item {item.item_ref} updated successfully.", "success")
    except (ItemValidationError, ItemDuplicateError) as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("items.list_items"))


@bp.post("/<int:item_id>/deactivate")
@login_required
@item_edit_required
def deactivate(item_id: int):
    """Legacy compatibility endpoint; normal status changes happen in the modal."""
    item = db.get_or_404(Item, item_id)
    try:
        deactivate_item(item, actor_id=current_user.id, edit_reason=request.form.get("edit_reason"))
    except ItemValidationError as exc:
        flash(str(exc), "error")
        return redirect(request.referrer or url_for("items.list_items"))
    flash(f"Item {item.item_ref} deactivated.", "success")
    return redirect(request.referrer or url_for("items.list_items"))


@bp.post("/<int:item_id>/remove")
@login_required
@item_edit_required
def remove_item_record(item_id: int):
    item = db.get_or_404(Item, item_id)
    data = request.get_json(silent=True) or request.form
    reason = data.get("reason")
    password = data.get("password")
    if not str(reason or "").strip():
        return jsonify({"ok": False, "message": "Reason for removal is required."}), 400
    if not str(password or ""):
        return jsonify({"ok": False, "message": "Current Password is required."}), 400
    if not verify_current_password(current_user, password):
        return jsonify({"ok": False, "message": "Password verification failed."}), 400
    try:
        remove_item(item, actor_id=current_user.id, removal_reason=reason)
    except (ItemValidationError, ItemDuplicateError) as exc:
        return jsonify({"ok": False, "message": str(exc), "choices": exc.choices}), 400
    return jsonify({
        "ok": True,
        "message": f"Item {item.item_ref} removed from future use.",
        "item": _item_payload(item, can_edit=True),
    })


@bp.get("/product-images/<path:image_key>")
@login_required
def product_image_file(image_key: str):
    # Product images are ERP assets, not public static files.  The key is generated
    # by the server and resolved inside this workspace's configured storage.
    source = product_image_source(f"product_images/{image_key}")
    if source is None:
        abort(404)
    payload, mimetype = source
    response = send_file(payload, mimetype=mimetype, conditional=True, max_age=86400)
    response.cache_control.public = False
    response.cache_control.private = True
    response.vary.add("Cookie")
    return response


@bp.get("/template.xlsx")
@login_required
@item_view_required
def download_template():
    suppliers = list(db.session.execute(
        select(Supplier).where(Supplier.is_active.is_(True)).order_by(Supplier.name.asc(), Supplier.id.asc())
    ).scalars())
    units = list(db.session.scalars(select(MeasurementUnit).where(MeasurementUnit.is_active.is_(True))
                                   .order_by(MeasurementUnit.priority, MeasurementUnit.name, MeasurementUnit.id)))
    output = item_template_bytes(suppliers=suppliers, units=units)
    return send_file(
        output,
        as_attachment=True,
        download_name="Item_Master_Upload_Template.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/upload", methods=["GET", "POST"])
@login_required
@item_edit_required
def upload_items():
    form = ItemUploadForm()
    if form.validate_on_submit():
        upload = form.file.data
        safe_name = secure_filename(upload.filename or "items.xlsx")
        token = secrets.token_hex(24)
        temp_path = _preview_dir() / f"upload-{token}-{safe_name}"
        upload.save(temp_path)
        try:
            preview = validate_import_file(temp_path, edit_reason=form.edit_reason.data)
            preview_token = _save_preview(preview.rows, edit_reason=form.edit_reason.data)
        except ItemValidationError as exc:
            flash(str(exc), "error")
            return render_template("items/upload.html", form=form)
        finally:
            temp_path.unlink(missing_ok=True)
        return redirect(url_for("items.import_preview", token=preview_token))
    return render_template("items/upload.html", form=form)


@bp.get("/upload/preview/<token>")
@login_required
@item_edit_required
def import_preview(token):
    from SIERRA_LIFE.app.core.pagination import Page
    try:
        rows = _load_preview(token)
    except ItemValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("items.upload_items"))
    preview = ImportPreview(tuple(ImportRow(**{**row, "errors": tuple(row.get("errors") or ())}) for row in rows))
    state = request.args.get("validation", "")
    matching = [row for row in preview.rows if state not in {"valid", "invalid"} or row.valid == (state == "valid")]
    page_number = max(1, request.args.get("preview_page", 1, type=int) or 1)
    if page_number > max(1, (len(matching) + 49) // 50):
        page_number = 1
    page = Page(matching[(page_number-1)*50:page_number*50], page_number, 50, len(matching))
    return render_template("items/preview.html", preview=preview, preview_token=token, preview_page=page, validation=state)


@bp.post("/upload/confirm")
@login_required
@item_edit_required
def confirm_upload():
    token = request.form.get("preview_token", "")
    try:
        rows, edit_reason = _load_preview(token, include_metadata=True)
        valid_rows = [row for row in rows if not row.get("errors")]
        created = import_valid_rows(valid_rows, actor_id=current_user.id, edit_reason=edit_reason)
        _preview_path(token).unlink(missing_ok=True)
        flash(f"Imported {len(created)} Item(s) successfully.", "success")
        return redirect(url_for("items.list_items"))
    except (ItemValidationError, ItemDuplicateError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("items.upload_items"))


@bp.get("/export.xlsx")
@login_required
@item_view_required
def export_items():
    from apex_runtime.report_filters import validate
    validate(choices={'status': ('ACTIVE', 'INACTIVE')}, fields=())
    q = request.args.get("q", "").strip()
    status_filter = str(request.args.get("status", "") or "").strip().upper()
    if status_filter not in {"ACTIVE", "INACTIVE"}:
        status_filter = ""
    stmt = item_list_statement(q, status=status_filter, user=current_user)
    result = db.session.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).scalars().yield_per(1000)
    rows = ((item.item_code, item.item_name, item.uom_export_value,
             item.supplier.name if item.supplier else item.manufacturer) for item in result)
    output = xlsx_response_bytes(
        ["Item Code", "Item Name", "Unit of Measurement", "Supplier Name"], rows,
        report_name="Items Report", sheet_name="Items",
        filters={"Search": q or None, "Status": status_filter.title() if status_filter else None},
    )
    add_audit_event(
        module="items",
        action="item_exported",
        summary="Item List Excel report was exported.",
        entity_type="item_report",
        metadata={"search": q or None, "status": status_filter or None},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Items_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
