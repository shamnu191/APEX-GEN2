"""Authorized requester choices for the Celiac intake.

The signed choice is a compact fingerprint of the rows offered to this user.
A new transaction always resolves and locks the live membership before saving.
"""
from hashlib import sha256
from types import SimpleNamespace

from itsdangerous import URLSafeTimedSerializer, BadData
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder as Order, OperationsOrderLine as Line, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from .celiac import authorized_area_statement, eligible_celiac_lines_statement, _positive
from .models import CeliacHospital
from .services import DeliveryRequestValidationError


def hospitals(user, search=''):
    stmt = select(CeliacHospital).where(CeliacHospital.is_active.is_(True))
    if scope_for_user(user).restricted:
        stmt = stmt.where(CeliacHospital.area_id.in_(
            authorized_area_statement(user).with_only_columns(SalesArea.id).order_by(None)))
    if search.strip():
        stmt = stmt.where(CeliacHospital.name.icontains(search.strip()[:300], autoescape=True))
    return stmt.options(joinedload(CeliacHospital.area)).order_by(CeliacHospital.name_key, CeliacHospital.id)


def hospital_for(user, hospital_id, *, lock=False):
    stmt = hospitals(user).where(CeliacHospital.id == _positive(hospital_id, 'Celiac Hospital'))
    if lock:
        stmt = stmt.with_for_update(of=CeliacHospital, read=True).execution_options(populate_existing=True)
    row = db.session.scalar(stmt)
    if row is None:
        raise DeliveryRequestValidationError('Choose an active Celiac Hospital in your authorized Sales Area.')
    return row


def internal_ref():
    return func.btrim(func.coalesce(Line.hospital_internal_po, ''))


def label(number, internal):
    return f'{number} - {internal}' if internal else number


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='celiac-intake-po-0344')


def fingerprint(pairs):
    return sha256(''.join(f'{entry}/{item};' for entry, item in pairs).encode('ascii')).hexdigest()


def choices(user, hospital, search, page):
    context = SimpleNamespace(requested_by=user, celiac_area_id=hospital.area_id)
    internal = internal_ref()
    stmt = eligible_celiac_lines_statement(context).order_by(None)
    if search.strip():
        term = search.strip()[:180]
        stmt = stmt.where(or_(Order.external_po_number.icontains(term, autoescape=True),
                              internal.icontains(term, autoescape=True)))
    stmt = stmt.with_only_columns(Order.id, Order.external_po_number, internal.label('internal'),
        func.jsonb_agg(aggregate_order_by(func.jsonb_build_array(Line.id, Line.item_id), Line.id)).label('members'),
        maintain_column_froms=True).group_by(Order.id, Order.external_po_number, internal)
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    pages = max(1, (total + 9) // 10)
    page = page if 1 <= page <= pages else 1
    rows = db.session.execute(stmt.order_by(Order.id.desc(), internal).limit(10).offset((page - 1) * 10))
    items = []
    signer = _signer()
    for order_id, external, ref, members in rows:
        token = signer.dumps(dict(user=str(user.id), hospital=str(hospital.id), area=str(hospital.area_id),
            version=hospital.updated_at.isoformat(), po=str(order_id), internal=ref, external=external,
            fingerprint=fingerprint(members)))
        items.append(dict(id=str(order_id), text=label(external, ref), po_number=external, internal_po=ref,
                          area_name=hospital.area.name, line_count=len(members), token=token))
    return dict(items=items, total=total, pages=pages, page=page, has_more=page < pages)


def read_choice(user, token, hospital_id, area_id, po_id):
    try:
        selected = _signer().loads(str(token or ''), max_age=86400)
    except BadData:
        raise DeliveryRequestValidationError('Choose the Sales PO again for this hospital.') from None
    if (selected['user'], selected['hospital'], selected['area'], selected['po']) != (
            str(user.id), str(hospital_id), str(area_id), str(po_id)):
        raise DeliveryRequestValidationError('The hospital or Sales PO changed. Choose the Sales PO again.')
    return selected


def lock_selection(owner, hospital, selected):
    from .celiac_quantities import _source_lines
    if str(hospital.area_id) != selected['area'] or hospital.updated_at.isoformat() != selected['version']:
        raise DeliveryRequestValidationError('This hospital mapping changed. Select the hospital and Sales PO again.')
    context = SimpleNamespace(requested_by=owner, celiac_area_id=hospital.area_id,
                              celiac_internal_po=selected['internal'])
    entries = _source_lines(context, int(selected['po']), owner, lock=True)
    if (not entries or entries[0].order.external_po_number != selected['external']
            or fingerprint(sorted((row.id, row.item_id) for row in entries)) != selected['fingerprint']):
        raise DeliveryRequestValidationError(
            'This Sales PO is closed or its eligible lines changed. Select the hospital and Sales PO again.')
    return entries

