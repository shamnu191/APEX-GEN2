from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def booking(user, pk):
    from .services import get_header
    from .access import require_action
    if not module_permissions(user,'operations_asn').view:
        abort(403)
    obj = get_header(user, pk)
    try:
        require_action(user, 'create')
        edit = True
    except PermissionError:
        edit = False
    return Owner(obj.asn_number, edit, obj.header.created_at)


DOCUMENTS = (Module('asn', 'ASN Booking', 'asn_booking_headers', booking, (
    Field('booking', 'ASN'), Field('attachments', 'Attachments', generic=True)),blueprints=('delivery_schedule',)),)
