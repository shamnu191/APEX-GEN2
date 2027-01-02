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

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, delivery_cost_item_predicate
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, item_template_bytes, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.forms import ItemForm, ItemUploadForm
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.items.product_images import delete_product_image, image_key, product_image_source, save_optimized_product_image
from SIERRA_HEALTHCARE.app.modules.items.queries import item_list_statement
from SIERRA_HEALTHCARE.app.modules.items.services import (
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

from . import excel_units, unit_review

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


def _preview_dir() -> Path:
    from SIERRA_HEALTHCARE.app.independent.database import target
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


def _save_preview(rows, *, mapping=False) -> str:
    _cleanup_old_previews()
    token = secrets.token_hex(24)
    payload = {"schema": 3, "scope": list(excel_units.visible_scope(current_user)), "user_id": int(current_user.id), "created": time.time(),
               "rows": [dict(pending_header=row) for row in rows] if mapping else [row.as_dict() for row in rows]}
    _preview_path(token).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return token


def _load_preview(token: str) -> list[dict]:
    path = _preview_path(token)
    if not path.is_file():
        raise ItemValidationError("This import preview has expired. Upload the Excel file again.")
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ItemValidationError("This import preview could not be read. Upload the Excel file again.") from None
    if not isinstance(rows, dict) or rows.get("schema") != 3 or time.time() - rows.get("created", 0) > 86400:
        raise ItemValidationError("This preview expired. Upload the workbook again for a current comparison.")
    if rows.get("user_id") != int(current_user.id):
        raise ItemValidationError("This import preview belongs to another user.")
    if rows.get("scope") != list(excel_units.visible_scope(current_user)):
        raise ItemValidationError("Your access has changed. Upload the items for a fresh review.")
    rows = rows.get("rows")
    if not isinstance(rows, list):
        raise ItemValidationError("This import preview could not be read. Upload the Excel file again.")
    return rows


from . import attributes, flavours

def _item_payload(item: Item, *, can_edit: bool) -> dict:
    from apex_runtime.product_supplier import matches_catalog
    return {
        "id": str(item.id),
        "flavours": [flavours.serial(row) for row in item.flavours],
        "item_version": unit_review.revision(item) if can_edit else None,
        "stock_uom": item.stock_uom, "stock_label": stock_label(item.stock_uom), "stock_confirmed":item.stock_confirmed,
        "factory_order_uom": item.factory_order_uom,
        "catalog_product": bool(item.supplier and matches_catalog(item.supplier.name)),
        "item_ref": item.item_ref,
        "item_code": item.item_code,
        "nupco_code": item.nupco_code or "",
        "review_missing":attributes.review(item),
        **{k:attributes.show(getattr(item,k)) for k in attributes.LABELS},
        "item_name": item.item_name,
        "item_type": item.item_type_master.code if item.item_type_master else item.item_type,
        "item_type_id": str(item.item_type_id) if item.item_type_id else None,
        "item_type_name": item.item_type_master.name if item.item_type_master else item.item_type,
        "supplier_id": str(item.supplier_id),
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
        from SIERRA_HEALTHCARE.app.core.facets import item_master_facets
        return item_master_facets(current_user)
    q = request.args.get("q", "").strip()
    status_filter = str(request.args.get("status", "") or "").strip().upper()
    if status_filter not in {"ACTIVE", "INACTIVE", "REVIEW"}:
        status_filter = ""
    page = request.args.get("page", 1, type=int)
    items_page = paginate(item_list_statement(q, status=status_filter, user=current_user), page=page)
    # Keep custom labels bounded to this authorized page. No lookup per item.
    custom_codes = {row.stock_uom for row in items_page.items if (row.stock_uom or '').startswith('CUS-')}
    if custom_codes:
        from flask import g
        g._stock_custom_names = {code:code for code in custom_codes}
        g._stock_custom_names.update(db.session.execute(unit_query(
            "SELECT code,name FROM stock_custom_units WHERE code=ANY(:codes)"),
            dict(codes=sorted(custom_codes))).all())
    permissions = module_permissions(current_user, "items")
    item_types = []  # Modal choices load only when the user enables editing.
    return render_template(
        "items/list.html",
        items_page=items_page,
        q=q,
        status_filter=status_filter,
        item_permissions=permissions,
        auto_open_item=request.args.get("open_item", type=int),
        item_types=item_types, review_fields=attributes.review, item_value=attributes.show,
    )


from apex_runtime.stock_units import catalog as stock_catalog, label as standard_label
from sqlalchemy import text as unit_query

def stock_label(code):
    if str(code).startswith('CUS-'):
        from flask import g
        names=getattr(g,'_stock_custom_names',{})
        if code not in names:
            names[code]=db.session.scalar(unit_query("SELECT name FROM stock_custom_units WHERE code=:code"),dict(code=code)) or code
            g._stock_custom_names=names
        return names[code]
    return excel_units.display(code)

def unit_caption(code, label):
    return excel_units.display(code)


@bp.context_processor
def stock_context():
    return dict(stock_label=stock_label,stock_common=[(code, unit_caption(code, stock_catalog()[0][code][0]))
            for code in dict.fromkeys(['KGM','KGS',*list(stock_catalog()[0])[:16]])],
        raw_type_ids=[str(i) for i in db.session.scalars(select(ItemType.id).where(ItemType.raw_material))])

@bp.get("/lookup/stock-units")
@login_required
@item_view_required
def stock_lookup():
    from itertools import islice
    q=request.args.get('q','')[:100].strip().casefold()
    rows = stock_catalog()[0]
    ranked = dict.fromkeys(['KGM','KGS', *rows])
    entries = list(islice(([code, unit_caption(code,rows[code][0])] for code in ranked
        if q in rows[code][1] or q in unit_caption(code,rows[code][0]).casefold()), 40))
    custom=db.session.execute(unit_query("SELECT code,name FROM stock_custom_units WHERE strpos(identity_key,:q)>0 ORDER BY id LIMIT 10"),dict(q=q))
    return dict(rows=entries+[[c,n+' — Custom'] for c,n in custom])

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
    from apex_runtime.product_supplier import matches_catalog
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
        "supplier_id": str(row.id), "catalog_product": matches_catalog(row.name), "supplier_ref": row.supplier_ref, "supplier_name": row.name,
        "supplier_email": row.email, "rep_name": row.rep_name or "", "contact_number": row.contact_number or "", "address": row.address or "",
    } for row in rows])


@bp.route("/add", methods=["GET", "POST"])
@login_required
@item_edit_required
def add_item():
    form = ItemForm()
    active_types = list(db.session.execute(select(ItemType).where(ItemType.is_active.is_(True)).order_by(ItemType.code.asc())).scalars())
    form.item_type_id.choices = [(0, "Unassigned")] + [(row.id, f"{row.code} — {row.name}") for row in active_types if row.code != 'UNASSIGNED']
    if form.validate_on_submit():
        saved_image = None
        try:
            if form.product_image.data:
                raise ItemValidationError('Use the Product Photo upload in Item Details.')
            item = create_item(
                actor_id=current_user.id,
                item_code=form.item_code.data,
                nupco_code=form.nupco_code.data, **attributes.read(request.form),
                item_name=form.item_name.data,
                item_type_id=form.item_type_id.data,
                supplier_id=form.supplier_id.data,
                stock_uom=request.form.get("stock_uom"), factory_order_uom=request.form.get("factory_order_uom"),
                product_image_path=saved_image,
            )
            if request.headers.get('X-Item-Attachments')=='save':
                return jsonify(ok=True,id=str(item.id),reference=item.item_ref,url=url_for('items.list_items',open_item=item.id))
            flash(f"Item {item.item_ref} created successfully.", "success")
            return redirect(url_for("items.list_items"))
        except (ItemValidationError, ItemDuplicateError) as exc:
            if saved_image:
                delete_product_image(saved_image)
            flash(str(exc), "error")
        except Exception:
            if saved_image:
                delete_product_image(saved_image)
            raise
    if request.method=='POST' and request.headers.get('X-Item-Attachments')=='save':
        from flask import get_flashed_messages
        errors=get_flashed_messages(category_filter=['error'])
        return jsonify(ok=False,message=' '.join([*errors,*[x for messages in form.errors.values() for x in messages]]) or 'Check the item fields.'),400
    from apex_runtime.documents.service import lock_requirements, allow, now
    from apex_runtime.documents.registry import applicable, Owner
    from apex_runtime.documents.settings import Actor
    actor = Actor('healthcare',current_user.id,bool(current_user.is_admin))
    rules,_ = lock_requirements('products', lock=False)
    product_files = {r['field']:dict(required=applicable(r, now()),formats=r['policy']['formats'])
                     for r in rules if r['enabled'] and all(
                         allow(action,actor,Owner('new',True),r['policy']) for action in ('view','upload'))}
    return render_template("items/form.html", form=form, item=None, product_files=product_files,
                           supplier_lookup_url=url_for("items.lookup_suppliers"))


@bp.get("/<int:item_id>/details")
@login_required
@item_view_required
def item_details(item_id: int):
    # Primary-key lookup retrieves only the requested Item, never the full table.
    item = db.session.execute(select(Item).options(
        joinedload(Item.supplier), joinedload(Item.item_type_master),
        joinedload(Item.flavours)).where(Item.id == item_id)).unique().scalar_one_or_none()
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
        action = data.get('stock_action')
        if action and action not in ('review_label', excel_units.CONFIRM):
            raise ItemValidationError('Use this action only to correct a label with unchanged quantities.')
        if any(k in data for k in ('conversion_factor','convert','convert_qty','stock_conversion','new_qty','rescale')):
            raise ItemValidationError('Quantity conversions require a separate reviewed stock operation.')
        if action == 'review_label':
            draft = unit_review.review(item, current_user.id, data.get('stock_uom'), data.get('item_version'))
            response = jsonify(ok=True, unit_review=draft)
            response.headers['Cache-Control'] = 'no-store'
            return response
        upload = request.files.get("product_image") if is_multipart else None
        remove_image = _parse_boolean(data.get("remove_product_image"))
        if remove_image or (upload is not None and str(upload.filename or '').strip()):
            raise ItemValidationError('Use Product Photo in the Documents section. Existing images are retained.')

        update_kwargs = dict(
            actor_id=current_user.id,
            item_code=data.get("item_code",item.item_code),
            nupco_code=data.get("nupco_code",item.nupco_code), **attributes.read(data),
            item_name=data.get("item_name",item.item_name),
            item_type_id=data.get("item_type_id", item.item_type_id),
            supplier_id=data.get("supplier_id", item.supplier_id),
            stock_uom=data.get("stock_uom"), factory_order_uom=data.get("factory_order_uom"),
            is_active=item.is_active if "is_active" not in data else _parse_boolean(data.get("is_active")),
            edit_reason=data.get("edit_reason"),
            flavour_rows=data.get("flavours"), item_version=data.get("item_version"), stock_action=action, review_token=data.get("review_token"),
        )
        if image_changed:
            update_kwargs["product_image_path"] = new_image
        update_item(item, **update_kwargs)
    except (ItemValidationError, ItemDuplicateError) as exc:
        if image_changed and new_image:
            delete_product_image(new_image)
        return jsonify({"ok": False, "message": str(exc)}), 400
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
            item_code=request.form.get("item_code"),
            nupco_code=request.form.get("nupco_code",item.nupco_code), **attributes.read(request.form),
            item_name=request.form.get("item_name"),
            item_type_id=request.form.get("item_type_id", item.item_type_id),
            supplier_id=request.form.get("supplier_id", item.supplier_id),
            stock_uom=request.form.get("stock_uom"), factory_order_uom=request.form.get("factory_order_uom"),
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
        return jsonify({"ok": False, "message": str(exc)}), 400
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
    suppliers = db.session.execute(
        select(Supplier.id, Supplier.name).where(Supplier.is_active.is_(True))
        .order_by(Supplier.name, Supplier.id)).all()
    item_types = db.session.execute(
        select(ItemType.id, ItemType.code, ItemType.name).where(ItemType.is_active.is_(True))
        .order_by(ItemType.code, ItemType.id)).all()
    # The immutable values above are all the workbook needs. Release the
    # database connection before building the 1,000 styled input rows.
    db.session.rollback()
    output = item_template_bytes(
        suppliers=[{"supplier_id": str(row.id), "company_name": row.name} for row in suppliers],
        item_types=[{
            "item_type_id": str(row.id), "code": row.code, "name": row.name,
            "display": f"{row.code} — {row.name}",
        } for row in item_types],
    )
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
    from .excel_import import HeaderChoice,compare
    form = ItemUploadForm()
    if request.method=='POST' and request.form.get('mapping_token'):
        token=request.form['mapping_token']
        try:
            saved=_load_preview(token)
            meaning=request.form.get('meaning')
            if meaning not in ('shared','trade') or not all('pending_header' in r for r in saved):
                raise ItemValidationError('Choose one meaning for the NUPCO Code column.')
            raw=[r['pending_header'] for r in saved]
            if meaning=='trade':
                for row in raw:
                    row['nupco_code'],row['nupco_shared_code']=row['nupco_shared_code'],''
            comparison=compare(raw,actor_id=current_user.id)[0]
            destination=_save_preview(comparison.rows)
            _preview_path(token).unlink(missing_ok=True)
            return redirect(url_for('items.import_preview',token=destination))
        except ItemValidationError as exc:
            flash(str(exc),'error')
            return redirect(url_for('items.upload_items'))
    if form.validate_on_submit():
        upload = form.file.data
        safe_name = secure_filename(upload.filename or "items.xlsx")
        token = secrets.token_hex(24)
        temp_path = _preview_dir() / f"upload-{token}-{safe_name}"
        upload.save(temp_path)
        try:
            preview = validate_import_file(temp_path, actor_id=current_user.id)
            preview_token = _save_preview(preview.rows)
        except HeaderChoice as exc:
            return render_template('items/mapping.html',mapping_token=_save_preview(exc.rows,mapping=True))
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
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    try:
        rows = _load_preview(token)
    except ItemValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("items.upload_items"))
    if any('pending_header' in row for row in rows):
        return render_template('items/mapping.html',mapping_token=token)
    preview = ImportPreview(tuple(ImportRow(**{**row, "errors": tuple(row.get("errors") or ())}) for row in rows))
    state = request.args.get("validation", "")
    if state=="review":
        matching=[row for row in preview.rows if row.missing]
    elif state in {"valid", "invalid"}:
        matching = [row for row in preview.rows if row.valid == (state == "valid")]
    elif state in {"new", "updated", "unchanged", "error"}:
        matching = [row for row in preview.rows if row.status == state]
    else:
        matching = preview.rows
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
        rows = _load_preview(token)
    except ItemValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("items.upload_items"))
    try:
        if any(k in request.form for k in ('conversion_factor','convert','convert_qty','stock_conversion','new_qty','rescale')):
            raise ItemValidationError('The Item Master upload cannot convert quantities.')
        import_valid_rows(rows, actor_id=current_user.id, edit_reason=request.form.get("edit_reason"),
                          stock_action=request.form.get("stock_action"), preview_token=token)
    except ItemValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("items.import_preview", token=token))
    # The database has committed. Failure to delete an expired file must not
    # turn a successful upload into a second attempt.
    try:
        _preview_path(token).unlink(missing_ok=True)
    except OSError:
        current_app.logger.warning("Item preview cleanup deferred.")
    counts = {key: sum(r["status"] == key for r in rows) for key in ("new", "updated", "unchanged", "error")}
    flash(f"New {counts['new']} · Updated {counts['updated']} · Rejected — No changes {counts['unchanged']} · Errors {counts['error']}.", "success")
    return redirect(url_for("items.list_items"))


@bp.get("/export.xlsx")
@login_required
@item_view_required
def export_items():
    from apex_runtime.report_filters import validate
    validate(choices={'status': ('ACTIVE', 'INACTIVE', 'REVIEW')}, fields=())
    q = request.args.get("q", "").strip()
    status_filter = str(request.args.get("status", "") or "").strip().upper()
    if status_filter not in {"ACTIVE", "INACTIVE", "REVIEW"}:
        status_filter = ""
    stmt = item_list_statement(q, status=status_filter, user=current_user)
    custom_units=dict(db.session.execute(unit_query('SELECT code,name FROM stock_custom_units')).all())
    from sqlalchemy.orm import selectinload
    result = db.session.scalars(stmt.options(selectinload(Item.flavours)).execution_options(
        stream_results=True, max_row_buffer=500)).yield_per(500)
    def rows():
        for item in result:
            yield (
                item.item_code,item.nupco_shared_code,item.nupco_code,item.item_name,
                item.item_type_master.code if item.item_type_master else item.item_type,
                item.supplier.name if item.supplier else item.manufacturer,
                item.pack_size, attributes.excel_value(item.pallet_capacity), attributes.excel_value(item.product_net_weight),
                excel_units.display(item.stock_uom,custom_units) if item.stock_uom else None,
                item.barcode,item.sfda,item.shelf_life_days,item.item_ref,item.factory_order_uom,
                "Active" if item.is_active else "Inactive",None,None,None,
                item.supplier.email if item.supplier else item.email,
                format_business_datetime(item.created_at),format_business_datetime(item.updated_at))
            for child in item.flavours:
                yield (child.code,None,None,flavours.stock_name(item,child),
                       *([None]*11),"Active" if child.is_active else "Inactive",
                       item.item_ref,str(child.id),child.name,None,None,None)
    output = xlsx_response_bytes(
        [
            "Item Code",
            "NUPCO Code", "NUPCO Trade Code", "Item Name", "Item Type","Supplier",
            "Pack Size","Pallet Capacity","Product Net Weight","Stock UOM","Barcode","SFDA","Shelf Life (days)",
            "Item ID","Factory Order UOM","Status","Parent Item ID","Flavour ID","Flavour Name",
            "Supplier Email (Current)","Created Date (Asia/Riyadh)","Updated Date (Asia/Riyadh)",
        ],
        rows(),
        text_columns=("Item ID","Item Code","NUPCO Code","NUPCO Trade Code","Barcode","SFDA","Pack Size","Parent Item ID","Flavour ID"),
        report_name="Items Report", column_widths={"Pallet Capacity":27,"Product Net Weight":27},
        sheet_name="Items",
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
