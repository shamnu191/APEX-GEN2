"""Actual source-document descriptions, independent of master-data identities."""
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement, _options
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine


def po_metadata(user, order_id):
    # PO business descriptions live on its lines. Retrieve one authorized source
    # independently of the current item-search page, without loading a large PO.
    line = db.session.scalar(_line_statement(user).where(
        OperationsOrderLine.operations_order_id == order_id).options(*_options())
        .order_by(OperationsOrderLine.id).limit(1).execution_options(populate_existing=True))
    if line is None:
        from .services import DeliveryNoteError
        raise DeliveryNoteError('Select an active Sales PO from your authorized scope.')
    facility = line.facility_name or line.hospital or ''
    return {'id': str(line.operations_order_id), 'operations_order_id': str(line.operations_order_id),
        'po_number': line.order.external_po_number, 'customer_name': facility,
        'facility_name': facility, 'facility_type': line.facility_type.name if line.facility_type else '',
        'area': line.sales_area.name if line.sales_area else line.area or '', 'city': '',
        'delivery_mode': line.delivery_mode or '', 'destination': line.delivery_location or facility,
        'sales_representative': line.med_rep or (line.salesman_user.username if line.salesman_user else ''),
        'po_type': line.po_type.name if line.po_type else line.type or ''}
