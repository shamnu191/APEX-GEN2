"""Factory user scope; Sierra classification comes from Supplier Master name."""
from datetime import datetime

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import exists, or_, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission
from SIERRA_HEALTHCARE.app.core.security import admin_required, module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
from SIERRA_HEALTHCARE.app.modules.factory.models import FactorySupplierAccess
from SIERRA_HEALTHCARE.app.modules.factory.routing import FACTORY_PERMISSION, CONFIRMED_PERMISSION

bp=Blueprint("factory_access",__name__,url_prefix="/masters/suppliers")


@bp.before_request
def central_scope_only():
    from flask import url_for
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    if WORKSPACE != 'healthcare':
        from flask import abort
        abort(404)
    return jsonify(ok=False,message='Factory supplier access is managed in Healthcare Admin → Sierra Life User Permissions.',url=url_for('independent.life_permissions')),409


def _same_version(submitted, current):
    # PostgreSQL may return the saved instant in Asia/Riyadh while the previous
    # write's in-memory value was UTC. Offset spelling must not create a false
    # concurrent-edit conflict; a different instant still fails closed.
    if not isinstance(submitted,str):
        return False
    try:
        return datetime.fromisoformat(submitted)==current
    except ValueError:
        return False


def _configuration(supplier):
    rows=db.session.execute(select(FactorySupplierAccess.user_id,User.username).join(User,User.id==FactorySupplierAccess.user_id)
        .where(FactorySupplierAccess.supplier_id==supplier.id,FactorySupplierAccess.is_active.is_(True)).order_by(User.username,User.id)).all()
    return {"supplier_id":str(supplier.id),"is_sierra_factory":is_sierra_supplier(supplier),
        "scope_help":"Factory module permission covers active Sierra suppliers by default. Once a user's supplier assignments have been configured, only their active assignments are allowed; removing their final assignment denies all Factory suppliers.",
        "updated_at":supplier.updated_at.isoformat(),"users":[{"id":str(row.user_id),"username":row.username} for row in rows]}


@bp.get("/<int:supplier_id>/factory-access")
@login_required
@admin_required
def details(supplier_id):
    return jsonify(ok=True,configuration=_configuration(db.get_or_404(Supplier,supplier_id)))


@bp.get("/factory-users")
@login_required
@admin_required
def lookup_users():
    q=str(request.args.get("q","")).strip()[:100]
    eligible=exists(select(UserModulePermission.id).where(UserModulePermission.user_id==User.id,
        UserModulePermission.permission_key.in_((FACTORY_PERMISSION,CONFIRMED_PERMISSION)),
        or_(UserModulePermission.can_view.is_(True),UserModulePermission.can_edit.is_(True))))
    stmt=select(User.id,User.username).where(User.is_active.is_(True),User.access_status=="ACTIVE",
        User.is_factory_account.is_(True),eligible)
    if q:
        needle=q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")
        stmt=stmt.where(User.username.ilike(f"%{needle}%",escape="\\"))
    rows=db.session.execute(stmt.order_by(User.username,User.id).limit(21)).all()
    return jsonify(ok=True,users=[{"id":str(row.id),"username":row.username} for row in rows[:20]],has_more=len(rows)>20)


@bp.post("/<int:supplier_id>/factory-access")
@login_required
@admin_required
def update_access(supplier_id):
    data=request.get_json(silent=True) or {}
    try:
        ids=data.get("user_ids",[])
        if not isinstance(ids,list) or len(ids)>500:raise ValueError("Select valid existing Factory users.")
        ids={int(value) for value in ids}
        reason=str(data.get("reason") or "").strip()
        if not reason or len(reason)>1000:raise ValueError("Enter a reason of 1 to 1,000 characters.")
        supplier=db.session.execute(select(Supplier).where(Supplier.id==supplier_id).with_for_update()
            .execution_options(populate_existing=True)).scalar_one_or_none()
        if supplier is None:raise ValueError("Supplier was not found.")
        if not _same_version(data.get("expected_updated_at"),supplier.updated_at):
            return jsonify(ok=False,message="The Supplier changed. Reopen it before updating Factory access."),409
        if ids and (not supplier.is_active or not is_sierra_supplier(supplier)):
            raise ValueError("Assign Factory users to an active Supplier whose canonical name contains SIERRA.")
        users=list(db.session.execute(select(User).where(User.id.in_(ids))).scalars()) if ids else []
        if len(users)!=len(ids) or any(not user.is_active or user.access_status!="ACTIVE" or
                not any(module_permissions(user,key).view for key in (FACTORY_PERMISSION,CONFIRMED_PERMISSION)) for user in users):
            raise ValueError("Each selected user must be active and have Factory Order Request or Confirmed Orders permission.")
        before=_configuration(supplier)
        current={row.user_id:row for row in db.session.execute(select(FactorySupplierAccess).where(FactorySupplierAccess.supplier_id==supplier_id)).scalars()}
        for uid,row in current.items():row.is_active=uid in ids
        for uid in ids-set(current):db.session.add(FactorySupplierAccess(user_id=uid,supplier_id=supplier_id,created_by=current_user.id))
        supplier.updated_by=current_user.id;supplier.updated_at=utcnow()
        db.session.flush()
        after=_configuration(supplier)
        add_audit_event(module="factory",action="factory_supplier_access_updated",summary=f"Factory supplier access updated for {supplier.supplier_ref}.",
            entity_type="supplier",entity_id=supplier.id,reference=supplier.supplier_ref,actor_id=current_user.id,
            metadata={"before":before,"after":after,"reason":reason})
        db.session.commit()
        return jsonify(ok=True,configuration=after,message="Factory users saved. Sierra routing is automatic from the Supplier name.")
    except (ValueError,TypeError) as exc:
        db.session.rollback();return jsonify(ok=False,message=str(exc)),400
    except Exception:
        db.session.rollback();raise
