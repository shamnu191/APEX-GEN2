"""Resolve fulfilment on one permanent PO line. Never read the PO header or customer."""
import re

from sqlalchemy import and_, case, func, or_

from ..operations.models import OperationsOrderLine as Line

# Word boundaries deliberately exclude names such as NUPCOX. A facility name,
# customer, purchasing authority or hospital code alone is not a destination.
_SEPARATOR = r'[^a-z0-9ء-ي]+'
_NUPCO = (r'(^| )(nupco *(central |regional )?(w *h|ware *houses?|stores?|distribution cent(er|re)|dc)'
          r'|(w *h|ware *house|store) nupco|(مستودع|مستودعات|مخزن|مخازن) نوبكو|نوبكو (مستودع|مستودعات|مخزن|مخازن))( |$)|^nupco$')
_HOSPITAL = r'(^| )(hospital *(w *h|ware *house|store)|مستودع المستشفى)( |$)|^(hospital|مستشفى)$'


def _clean(value):
    return re.sub(_SEPARATOR, ' ', str(value or '').lower()).strip()


def destination(mode, location):
    fields = (_clean(mode), _clean(location))
    nupco = any(re.search(_NUPCO, value) for value in fields)
    hospital = any(re.search(_HOSPITAL, value) for value in fields)
    if nupco and hospital:
        return 'conflict'
    return 'nupco' if nupco else 'hospital' if hospital else 'other'


def line_destination(line):
    return destination(getattr(line, 'delivery_mode', None), getattr(line, 'delivery_location', None))


def validate_destination(line):
    from .services import InvoiceValidationError
    result = line_destination(line)
    if result == 'conflict':
        raise InvoiceValidationError(f'Line {line.line_number} has conflicting Delivery Mode and Delivery Location. '
                                     'Correct the delivery destination on this Sales PO line before invoicing.')
    return result


def destination_sql():
    def matches(pattern):
        return or_(*(func.btrim(func.regexp_replace(func.lower(func.coalesce(col,'')),
            _SEPARATOR, ' ', 'g')).op('~')(pattern) for col in (Line.delivery_mode, Line.delivery_location)))
    nupco, hospital = matches(_NUPCO), matches(_HOSPITAL)
    return case((and_(nupco,hospital),'conflict'), (nupco,'nupco'), (hospital,'hospital'), else_='other')


def source_family_sql():
    """For eligible, unissued sources only. Issued reports use line snapshots."""
    from .line_workflows import canonical_source_operation_expr
    from .operations_services import OPERATIONS
    mode = destination_sql()
    base = case({key:family for key,_,family in OPERATIONS},
                value=canonical_source_operation_expr(), else_='review')
    return case((mode=='conflict','review'), (mode=='nupco','asn'), else_=base)


def entry_filter(value):
    from .services import InvoiceValidationError
    key = str(value or '').strip().lower()
    if key not in ('', 'asn','marketplace','direct_customers'):
        raise InvoiceValidationError('Choose an available invoice workflow.')
    return key
