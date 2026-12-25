"""Live authorization and bounded lookup-window reconciliation.

A signed cursor describes only one previously returned window (10/20 rows).
Each synchronization queries PostgreSQL again, compares exact field hashes,
and returns changed rows and explicit removed IDs. This deliberately avoids
timestamp-only watermarks, an unbounded change journal, duplicate master data,
and missing deletions or records that move into/out of a search window.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from flask import current_app, g, request
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import case, func, or_, select
from sqlalchemy.engine import make_url

from SIERRA_HEALTHCARE.app.core.permissions import PERMISSION_KEYS
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.security import has_any_permission, module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse

DATASET_VERSION = 2
CURSOR_MAX_AGE = 86400
DATASETS = ("sales_items", "inventory_items", "receipt_warehouses", "receipt_locations")
SAFE_LOCATION_FIELDS = frozenset({"id", "warehouse_id", "warehouse_code", "location_ref", "main_location", "rack", "level", "location_kind", "aisle_name", "label", "storage_eligible", "position_code", "eligibility_note"})


class LookupError(ValueError):
    pass


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def _sales_entry_allowed(user):
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import sales_profile_for_user
    permission = module_permissions(user, "operations_order_tracking")
    if user.is_admin or user.staff_access:
        return permission.edit
    profile = sales_profile_for_user(user)
    sales_request = profile is not None and profile.sales_role in {"SALESMAN", "SUPERVISOR"}
    return permission.view if sales_request else permission.edit


def cache_context(user):
    """Per-request context only. No authorization is cached across requests."""
    if hasattr(g, "apex_lookup_context"):
        return g.apex_lookup_context
    if not user.is_authenticated or not user.is_active or user.access_status != "ACTIVE" or user.must_change_password:
        raise PermissionError("Sign in with an active authorized account.")
    from SIERRA_HEALTHCARE.app.core.workspaces import HEALTHCARE, current_workspace, workspace_entitled
    workspace = current_workspace()
    if not workspace_entitled(user, workspace):
        raise PermissionError("This workspace is no longer authorized. Sign in or return to an authorized workspace.")
    permissions = [(key, module_permissions(user, key).view, module_permissions(user, key).edit)
                   for key in sorted(PERMISSION_KEYS)]
    allowed = []
    # These four approved datasets belong to Healthcare workflows. Factory
    # lists remain live, scoped PostgreSQL reads; no Factory dataset is copied
    # into a Healthcare cache or approved implicitly by the account flag.
    if workspace == HEALTHCARE and _sales_entry_allowed(user):
        allowed.append("sales_items")
    # Preserve BOTH the existing endpoint policy and its route decorator.
    if workspace == HEALTHCARE and module_permissions(user, "inventory").edit and has_any_permission(user, (("direct_stock_entry", "edit"), ("inventory", "edit"))):
        allowed.append("inventory_items")
    if workspace == HEALTHCARE and module_permissions(user, "warehouse_receipt").edit:
        allowed.extend(("receipt_warehouses", "receipt_locations"))
    profile = getattr(user, "sales_profile", None)
    scope = _digest({"user": str(user.id), "auth": user.auth_version, "admin": user.is_admin,
                     "delivery_cost_policy": "0132-staff-only",
                     "workspace": workspace, "factory_account": bool(user.is_factory_account),
                     "staff": user.staff_access, "permissions": permissions, "datasets": allowed,
                     "sales": [str(profile.id), profile.sales_role, profile.active, profile.enabled,
                               str(profile.supervisor_user_id or "")] if profile is not None else None})
    url = make_url(current_app.config["SQLALCHEMY_DATABASE_URI"])
    environment = current_app.config.get("BROWSER_CACHE_DEPLOYMENT_ID") or "|".join((
        current_app.config.get("APP_BASE_URL") or request.host_url.rstrip("/"),
        str(url.host or ""), str(url.port or 5432), str(url.database or ""), request.script_root))
    deployment = hmac.new(str(current_app.secret_key).encode(), environment.encode(), hashlib.sha256).hexdigest()[:32]
    context = {"ok": True, "user_id": str(user.id), "deployment": deployment, "workspace": workspace,
               "scope": scope, "schema": str(current_app.config.get("BROWSER_CACHE_SCHEMA_VERSION", "0125.1")),
               "version": DATASET_VERSION, "dataset_version": DATASET_VERSION,
               "asset_version": current_app.extensions["apex_asset_manifest"]["version"],
               "enabled": bool(current_app.config.get("BROWSER_CACHE_ENABLED", True)),
               "allowed_datasets": allowed, "max_queries": 60, "max_entries": 1200,
               "max_bytes": 1048576, "max_age_seconds": CURSOR_MAX_AGE}
    from apex_runtime.business_cache import augment_context
    context = augment_context(context, 'SIERRA_HEALTHCARE', 'healthcare')
    g.apex_lookup_context = context
    return context


def normalized_params(dataset, args):
    allowed = {"q", "cursor"}
    if dataset == "sales_items":
        allowed.add("mode")
    if dataset in {"receipt_warehouses", "receipt_locations"}:
        allowed.add("page")
    if dataset == "receipt_locations":
        allowed.add("warehouse_id")
    if set(args) - allowed or any(len(args.getlist(key)) != 1 for key in args):
        raise LookupError("Unsupported or repeated lookup parameter.")
    q = str(args.get("q", "")).strip()
    max_query = 512 if dataset == "receipt_locations" else 160
    if len(q) > max_query:
        raise LookupError(f"Search is limited to {max_query} characters.")
    params = {"q": q}
    if dataset == "sales_items":
        mode = str(args.get("mode", "name")).lower().strip()
        if mode not in {"name", "nupco"}:
            raise LookupError("Choose an Item name/code or NUPCO lookup.")
        params["mode"] = mode
    if dataset in {"receipt_warehouses", "receipt_locations"}:
        try:
            page = int(args.get("page", 1))
        except (TypeError, ValueError):
            raise LookupError("Invalid lookup page.") from None
        if not 1 <= page <= 20000:
            raise LookupError("Lookup page is outside the bounded range.")
        params["page"] = page
    if dataset == "receipt_locations":
        try:
            warehouse_id = int(args.get("warehouse_id", ""))
        except (TypeError, ValueError):
            raise LookupError("Select a receiving Warehouse.") from None
        if not 0 < warehouse_id <= 9223372036854775807:
            raise LookupError("Select a receiving Warehouse.")
        params["warehouse_id"] = str(warehouse_id)
    return params


def lookup_window(dataset, params, *, user=None):
    q = params["q"]
    if dataset in {"sales_items", "inventory_items"}:
        if not q:
            return [], {}
        # Match the established workflow's search semantics and stable ordering.
        if dataset == "sales_items":
            pattern, exact = f"%{q}%", q.casefold()
            if params["mode"] == "nupco":
                predicate = (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))
                ordering = (case((or_(func.lower(Item.nupco_code)==exact, func.lower(Item.nupco_shared_code)==exact), 0), else_=1), Item.nupco_code, Item.id)
            else:
                predicate = or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)))
                ordering = (case((func.lower(Item.item_name) == exact, 0), else_=1), Item.item_name, Item.id)
            columns = (Item.id, Item.item_code, Item.item_name, Item.nupco_code, Item.nupco_shared_code, Item.item_type)
        else:
            normalized = q.casefold()
            predicate = or_(*(func.lower(col).like(normalized + "%") for col in (Item.item_code, Item.nupco_code, Item.nupco_shared_code)))
            ordering = (case((func.lower(Item.item_code) == normalized, 0), else_=1), Item.item_code, Item.id)
            columns = (Item.id, Item.item_code, Item.item_name, Item.nupco_code, Item.nupco_shared_code)
        rows = db.session.execute(select(*columns).where(Item.is_active.is_(True), predicate,
            item_cost_visibility_predicate(user)).order_by(*ordering).limit(20)).mappings().all()
        return [dict(row, id=str(row["id"])) for row in rows], {}
    if dataset == "receipt_warehouses":
        from SIERRA_HEALTHCARE.app.core.pagination import paginate
        stmt = select(Warehouse).where(Warehouse.is_active.is_(True))
        if q:
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            stmt = stmt.where(or_(Warehouse.warehouse_code.ilike(pattern, escape="\\"), Warehouse.warehouse_name.ilike(pattern, escape="\\")))
        page = paginate(stmt.order_by(Warehouse.warehouse_code, Warehouse.id), params["page"], per_page=10)
        records = [{"id": str(row.id), "label": f"{row.warehouse_code} — {row.warehouse_name}"} for row in page.items]
        return records, {"page": page.page, "pages": page.pages, "total": page.total,
                         "has_next": page.has_next, "has_prev": page.has_prev}
    if dataset == "receipt_locations":
        from SIERRA_HEALTHCARE.app.modules.locations.lookup import location_lookup_page
        warehouse = db.session.get(Warehouse, int(params["warehouse_id"]))
        if warehouse is None or not warehouse.is_active:
            raise LookupError("Select an active receiving Warehouse.")
        data = location_lookup_page(warehouse, query=q, page=params["page"], receipt=True)
        records = [{key: (str(value) if key in {"id", "warehouse_id"} else value)
                    for key, value in record.items() if key in SAFE_LOCATION_FIELDS}
                   for record in data["results"]]
        metadata = {key: value for key, value in data.items() if key not in {"ok", "results", "exact_match_id"}}
        metadata["warehouse_id"] = str(warehouse.id)
        return records, metadata
    raise LookupError("This dataset is not approved for browser caching.")


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="apex-approved-lookup-window-0125")


def reconcile_window(dataset, params, context, records, metadata, cursor="", *, revision=None):
    """Pure bounded reconciliation. A cursor never grants access to any row."""
    identity = {key: context[key] for key in ("user_id", "deployment", "workspace", "scope", "schema", "dataset_version")}
    identity.update(dataset=dataset, query=_digest(params))
    signature = _digest(identity)
    previous = None
    if cursor and len(cursor) <= 8192:
        try:
            value = _signer().loads(cursor, max_age=CURSOR_MAX_AGE)
            if (isinstance(value, dict) and value.get("identity") == signature
                    and isinstance(value.get("rows"), dict) and len(value["rows"]) <= 20
                    and all(isinstance(key, str) and key.isdigit() and isinstance(val, str) and len(val) == 24
                            for key, val in value["rows"].items())):
                previous = value["rows"]
        except BadData:
            pass
    hashes = {str(row["id"]): _digest(row)[:24] for row in records}
    order = [str(row["id"]) for row in records]
    etag = _digest([signature, hashes, order, metadata])
    response = {"ok": True, **identity, "mode": "delta" if previous is not None else "snapshot",
                "records": [row for row in records if previous is None or previous.get(str(row["id"])) != hashes[str(row["id"])]],
                "removed": [key for key in previous or {} if key not in hashes], "order": order,
                "meta": metadata, "etag": etag, "reset": bool(cursor and previous is None),
                "cursor": _signer().dumps({"identity": signature, "rows": hashes, "revision": revision, "etag": etag})}
    return response, previous is not None


def lookup_revision(dataset):
    # Only the four bounded, label-only datasets use this fast path. The
    # owning workspace's permission context is checked separately every time.
    from apex_runtime.selective_cache import LOOKUP_SOURCES
    from apex_runtime.business_cache import _revision
    try:
        with db.session.begin_nested():
            return _revision(db, {'sources': LOOKUP_SOURCES[dataset]})
    except Exception:
        return None


def unchanged_lookup(dataset, params, context, cursor, revision, etags):
    if not revision or not cursor or len(cursor) > 8192:
        return None
    identity = {key: context[key] for key in ('user_id','deployment','workspace','scope','schema','dataset_version')}
    identity.update(dataset=dataset, query=_digest(params))
    try:
        value = _signer().loads(cursor, max_age=CURSOR_MAX_AGE)
        if (isinstance(value, dict) and value.get('identity') == _digest(identity)
                and value.get('revision') == revision and isinstance(value.get('etag'), str)
                and etags.contains(value['etag'])):
            return value['etag']
    except BadData:
        pass
    return None
