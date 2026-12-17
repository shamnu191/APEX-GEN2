"""Healthcare Celiac hospital mappings. Hospital List codes stay independent."""
import unicodedata

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from apex_runtime.overlap import stage
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital
from SIERRA_HEALTHCARE.app.modules.hospitals.services import hospital_name, HospitalError
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope, scope_for_user
from .group_rules import positive_int64
from .models import CeliacHospital

bp = Blueprint('celiac_hospitals', __name__, url_prefix='/masters/celiac-hospitals', template_folder='templates')


@bp.before_request
def available():
    if stage() == 'bridge':
        abort(404, description='Celiac Hospital will be available after the database upgrade.')


def _areas():
    stmt = select(SalesArea)
    if scope_for_user(current_user).restricted:
        source = select(OperationsOrderLine.id).where(
            OperationsOrderLine.area_id == SalesArea.id, OperationsOrderLine.is_active.is_(True))
        stmt = stmt.where(exists(apply_operations_scope(source, current_user).correlate(SalesArea)))
    return stmt.order_by(func.lower(SalesArea.name), SalesArea.id)


def _visible():
    return select(CeliacHospital).where(
        CeliacHospital.area_id.in_(_areas().with_only_columns(SalesArea.id).order_by(None)))


def _render(values=None, error=None):
    q = request.args.get('q', '').strip()[:300]
    status = request.args.get('status', '')
    can_edit = module_permissions(current_user, 'celiac_hospitals').edit
    stmt = _visible().join(SalesArea, SalesArea.id == CeliacHospital.area_id).options(joinedload(CeliacHospital.area))
    if q:
        stmt = stmt.where(or_(CeliacHospital.name.icontains(q, autoescape=True),
                              SalesArea.name.icontains(q, autoescape=True)))
    if status in ('ACTIVE', 'INACTIVE'):
        stmt = stmt.where(CeliacHospital.is_active.is_(status == 'ACTIVE'))
    page = paginate(stmt.order_by(CeliacHospital.name_key, SalesArea.name, CeliacHospital.id),
                    request.args.get('page', 1, type=int))
    if values is None and can_edit and request.args.get('edit'):
        try:
            identity = positive_int64(request.args.get('edit'), 'Hospital')
        except ValueError:
            abort(404)
        row = db.session.scalar(_visible().where(CeliacHospital.id == identity))
        if row is None:
            abort(404)
        values = {'id': str(row.id), 'name': row.name, 'area_id': str(row.area_id),
                  'is_active': 'yes' if row.is_active else 'no', 'version': row.updated_at.isoformat()}
    return render_template('delivery_requests/celiac_hospitals.html', page=page, q=q, status=status,
        can_edit=can_edit, values=values or {}, error=error,
        areas=list(db.session.scalars(_areas())) if can_edit else []), 400 if error else 200


@bp.get('/')
@login_required
@permission_required('celiac_hospitals', 'view')
def index():
    return _render()


def _snapshot(row):
    return dict(name=row.name, area_id=str(row.area_id), is_active=row.is_active,
                hospital_id=str(row.hospital_id) if row.hospital_id else None)


def _save(values):
    area_id = positive_int64(values.get('area_id'), 'Sales Area')
    if db.session.scalar(_areas().where(SalesArea.id == area_id)) is None:
        raise ValueError('Select a valid Sales Area.')
    name = hospital_name(unicodedata.normalize('NFC', values.get('name', '')))
    if any(unicodedata.category(c) in {'Cc', 'Cs'} for c in name):
        raise ValueError('Enter a valid Hospital Name.')
    if values.get('is_active') not in ('yes', 'no'):
        raise ValueError('Choose Active or Inactive.')
    if values.get('id'):
        row = db.session.scalar(_visible().where(CeliacHospital.id == positive_int64(values['id'], 'Hospital'))
                                .with_for_update())
        if row is None:
            abort(404)
        if row.updated_at.isoformat() != values.get('version'):
            raise ValueError('This hospital changed. Reopen the record to review the current details.')
        before = _snapshot(row)
    else:
        row = CeliacHospital(created_by_user_id=current_user.id)
        before = None
    # Exact, unique Hospital List matches may retain their source identity.
    # There is no inferred association from a partial name or a historic PO.
    row.hospital_id = db.session.scalar(select(Hospital.id).where(Hospital.name_key == name.casefold()))
    row.name, row.name_key, row.area_id = name, name.casefold(), area_id
    row.updated_by_user_id, row.is_active = current_user.id, values['is_active'] == 'yes'
    db.session.add(row)
    db.session.flush()
    add_audit_event(module='celiac_hospitals', action='updated' if before else 'created',
        summary=f'Celiac Hospital {row.name} saved.', entity_type='celiac_hospital',
        entity_id=row.id, actor_id=current_user.id, metadata={'before': before, 'after': _snapshot(row)})
    db.session.commit()


@bp.post('/save')
@login_required
@permission_required('celiac_hospitals', 'edit')
def save():
    values = request.form.to_dict()
    try:
        _save(values)
    except IntegrityError as exc:
        db.session.rollback()
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None) != 'uq_celiac_hospitals_area_name':
            raise
        return _render(values, 'This hospital already exists in the selected area.')
    except (ValueError, HospitalError) as exc:
        db.session.rollback()
        return _render(values, str(exc))
    flash('Celiac Hospital saved.', 'success')
    return redirect(url_for('celiac_hospitals.index', q=values['name'].strip()))

