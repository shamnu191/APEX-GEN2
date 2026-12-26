"""Manual invoice entry from authoritative Sales PO data; no stock mutations.

Excel imports and historical reconciliation retain their separate established
services. Every line accepted here is explicitly a NEW invoice contribution.
"""
from __future__ import annotations

from hashlib import sha256
from hmac import compare_digest, new as hmac_digest
import json
from decimal import Decimal
from math import ceil

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import joinedload

from apex_runtime.business_dates import actual
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import (
    delivery_cost_allowed, is_delivery_cost_item, item_cost_visibility_predicate,
)
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBookingHeader
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .destination import (entry_filter, line_destination, validate_destination,
                          destination_sql, source_family_sql)
from .operations_services import OPERATION_BY_KEY
from .services import (
    InvoiceValidationError, _can_access_line_with_scope, _load_locked_lines,
    canonical_financial_snapshot, clean_text, normalize_invoice_number,
    parse_positive_qty, save_invoice_groups,
    invoice_number_exists, validate_invoice_total, normalize_e_inv_number,
    direct_financial_snapshot, invoice_line_amounts, canonical_invoice_currency,
)

from .commitments import (invoice_source_credits, current_source_context,
    booking_id_from_payload, source_capacity_by_line_ids, financial_invoiceability, financial_capacity_by_line_ids)

MAX_MANUAL_LINES = 500
DIRECT_CUSTOMERS = 'direct_customers'
BIGINT_MAX = 9223372036854775807


def _identity(value, label):
    raw = str(value or '')
    if not raw.isascii() or not raw.isdigit() or len(raw) > 19 or not 0 < int(raw) <= BIGINT_MAX:
        raise InvoiceValidationError(f'Select a valid {label}.')
    return int(raw)


def _direct_metadata(payload):
    if payload.get('operation_type') != DIRECT_CUSTOMERS:
        return None
    result = {'operation_type': DIRECT_CUSTOMERS}
    for key, label, maximum in (('customer_name', 'Customer Name', 300), ('city', 'City', 180),
            ('customer_reference', 'Reference', 300)):
        raw = payload.get(key)
        if raw is not None and not isinstance(raw, str):
            raise InvoiceValidationError(f'{label} must be text.')
        value = (raw or '').strip()
        if len(value) > maximum: raise InvoiceValidationError(f'{label} must not exceed {maximum} characters.')
        if key != 'customer_reference' and not value: raise InvoiceValidationError(f'{label} is required.')
        result[key] = value or None
    supplied = payload.get('operations_order_id')
    result['operations_order_id'] = _identity(supplied, 'Sales PO') if supplied not in (None, '') else None
    return result


def _page(page, per_page):
    try:
        page, per_page = int(page or 1), int(per_page or 10)
    except (ValueError, TypeError):
        raise InvoiceValidationError('Page and items per page must be whole numbers.') from None
    return max(1, page), min(100, max(1, per_page))


def _search_pattern(query):
    term = clean_text(query, max_length=200)
    return '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%' if term else None


def _item_statement(user):
    authorize(user, 'invoices', edit=True)
    if scope_for_user(user).restricted:
        raise PermissionError('Direct invoicing without a PO requires permission to enter financial values. Choose an authorized Sales PO or ask authorized invoicing staff.')
    return select(Item).where(Item.is_active.is_(True), item_cost_visibility_predicate(user))


def _item_fingerprint(item):
    return _review_digest({'item_id': str(item.id), 'item_name': item.item_name,
        'item_code': item.item_code, 'nupco_code': item.nupco_code, 'active': item.is_active})


def item_options(user, query='', *, page=1, per_page=10):
    statement = _item_statement(user)
    pattern = _search_pattern(query)
    if pattern:
        statement = statement.where(or_(Item.item_name.ilike(pattern, escape='\\'),
            Item.item_code.ilike(pattern, escape='\\'), (Item.nupco_code.ilike(pattern, escape='\\') | Item.nupco_shared_code.ilike(pattern, escape='\\'))))
    page, per_page = _page(page, per_page)
    total = int(db.session.scalar(select(func.count()).select_from(statement.subquery())))
    pages = max(1, ceil(total / per_page)); page = min(page, pages)
    items = db.session.scalars(statement.order_by(Item.item_name, Item.id).limit(per_page).offset((page-1)*per_page))
    return {'results': [{'item_id': str(item.id), 'item_name': item.item_name, 'item_code': item.item_code,
        'nupco_code': item.nupco_code, 'nupco_shared_code': item.nupco_shared_code, 'currency': 'SAR', 'net_unit_price': None, 'vat_rate': None,
        'source_fingerprint': _item_fingerprint(item)} for item in items],
        'total': total, 'page': page, 'pages': pages, 'per_page': per_page, 'source_errors': []}


def review_token(user, purpose, document):
    """Signed review evidence, never a persisted draft or business record."""
    serializer = URLSafeTimedSerializer(current_app.secret_key, salt='invoice-review-0263')
    digest = _review_digest(document)
    return serializer.dumps({'actor': str(user.id), 'purpose': purpose, 'digest': digest})


def _review_digest(document):
    # Signed tokens are readable. Key the digest so users with hidden prices
    # cannot guess those prices offline from a public unkeyed review hash.
    secret = current_app.secret_key
    if isinstance(secret, str): secret = secret.encode()
    return hmac_digest(secret, json.dumps(document, sort_keys=True, separators=(',', ':'), default=str).encode(), sha256).hexdigest()


def validate_review_token(user, purpose, document, token):
    if not isinstance(token, str) or not token:
        raise InvoiceValidationError('Review the invoice summary before confirming.')
    serializer = URLSafeTimedSerializer(current_app.secret_key, salt='invoice-review-0263')
    try:
        saved = serializer.loads(token, max_age=3600)
    except (BadSignature, SignatureExpired):
        raise InvoiceValidationError('This invoice review expired or is invalid. Review the summary again.') from None
    digest = _review_digest(document)
    if not isinstance(saved, dict) or saved.get('actor') != str(user.id) or saved.get('purpose') != purpose or not compare_digest(str(saved.get('digest', '')), digest):
        raise InvoiceValidationError('Invoice information changed after review. Review the current summary before confirming.')


def _options():
    from ..po_types.models import POType
    return (joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item),
        joinedload(OperationsOrderLine.po_type).joinedload(POType.canonical_type), joinedload(OperationsOrderLine.facility_type),
        joinedload(OperationsOrderLine.sales_area), joinedload(OperationsOrderLine.salesman_user))


def _line_statement(user):
    stmt = (select(OperationsOrderLine)
        .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Item, Item.id == OperationsOrderLine.item_id)
        .where(OperationsOrder.po_status == 'Active', OperationsOrder.is_closed.is_(False),
            OperationsOrderLine.is_active.is_(True), OperationsOrderLine.is_cancelled.is_(False),
            OperationsOrderLine.line_type == 'NORMAL', Item.is_active.is_(True)))
    scope = operations_line_scope_predicate(user)
    if scope is not None: stmt = stmt.where(scope)
    cost = item_cost_visibility_predicate(user)
    if cost is not None: stmt = stmt.where(cost)
    return stmt


def orders(user, query, *, workflow=''):
    authorize(user, 'invoices', edit=True)
    query = clean_text(query, max_length=120)
    if not query: return []
    from ..po_types.models import POType
    workflow = entry_filter(workflow)
    # Compute financial capacity only inside this scoped PO search. All routes
    # spend the same effective quantity, including historical opening matches.
    from .aggregates import effective_invoiced_qty_subquery
    line = OperationsOrderLine
    matched = _line_statement(user).where(OperationsOrder.external_po_number.ilike('%' + query + '%'))
    billed = effective_invoiced_qty_subquery(line_ids=matched.with_only_columns(line.id))
    eligible = (matched.outerjoin(billed, billed.c.operations_order_line_id == line.id)
                .where(line.quantity > func.coalesce(billed.c.invoiced_qty, 0))
                .with_only_columns(line.operations_order_id))
    if workflow:
        eligible = eligible.outerjoin(POType, POType.id==OperationsOrderLine.po_type_id)
        eligible = eligible.where(destination_sql().not_in(('nupco','conflict')) if workflow=='direct_customers'
                                  else source_family_sql()==workflow)
    stmt = (select(OperationsOrder.id, OperationsOrder.external_po_number)
        .where(OperationsOrder.external_po_number.ilike('%' + query + '%'), OperationsOrder.id.in_(eligible))
        .order_by(OperationsOrder.external_po_number, OperationsOrder.id).limit(20))
    return [{'operations_order_id': str(identity), 'po_number': number} for identity, number in db.session.execute(stmt)]


def _context(line):
    from .line_workflows import canonical_operation, line_family
    operation = canonical_operation(line)
    family = line_family(line)
    return {
        'operation_type': operation, 'workflow_family': family,
        'route_label': {'asn':'ASN','marketplace':'Marketplace','rgr':'RGR','hospital':'Hospital','direct':'Direct'}.get(family,'Review'),
        'marketplace_asn_po': bool(operation == 'marketplace' and family == 'asn'),
        'po_type': (line.po_type.name if line.po_type else line.type) if operation != 'review' else 'Review Required',
        'delivery_mode': line.delivery_mode, 'delivery_location': line.delivery_location,
        'facility_name': line.facility_name or line.hospital,
        'facility_type': line.facility_type.name if line.facility_type else None,
        'area': line.sales_area.name if line.sales_area else line.area,
        'sales_rep': line.med_rep or (line.salesman_user.username if line.salesman_user else None),
        'sales_rep_user_id': str(line.salesman_user_id) if line.salesman_user_id else None,
        'hospital_store': line.hospital,
    }


def _fingerprint(line):
    # A freshly staged canonical value and its PostgreSQL Numeric reload may
    # differ only in Decimal scale. Identity tokens describe the exact value.
    def number(value):
        return None if value is None else format(Decimal(value).normalize(), 'f')
    values = {'line': str(line.id), 'po': str(line.operations_order_id), 'item': str(line.item_id),
        'po_number': line.order.external_po_number, 'line_number': line.line_number,
        'currency': line.order.currency, 'net_price': number(line.price_wo_vat), 'vat': number(line.vat_rate),
        'context': _context(line)}
    secret = current_app.secret_key
    if isinstance(secret, str): secret = secret.encode()
    # Restricted Sales users receive the opaque change token but no prices.
    # Keying it prevents price guessing from an otherwise public data hash.
    return hmac_digest(secret, json.dumps(values, sort_keys=True, separators=(',', ':')).encode(), sha256).hexdigest()


def _validate_booking_order(order_ids):
    identity = current_source_context().booking_header_id
    if identity:
        header = db.session.get(OperationsBookingHeader, identity)
        if header is None or set(order_ids) != {header.operations_order_id}:
            raise InvoiceValidationError('A booking invoice must belong to the same Sales PO.')


def order_lines(user, order_id, *, include_money=True, booking_header_id=None,
        query='', page=1, per_page=10, item_ids=None, workflow=''):
    """Search the entire selected PO, returning only one eligible server page.

    Quantity projections use canonical exact-line aggregates. Only scalar IDs
    and pricing eligibility are inspected for the selected PO; complete ORM
    relationships and browser rows are loaded for the requested page only.
    """
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    authorize(user, 'invoices', edit=True)
    page, per_page = _page(page, per_page)
    statement = _line_statement(user).where(OperationsOrderLine.operations_order_id == order_id)
    if item_ids is not None: statement = statement.where(OperationsOrderLine.item_id.in_(list(item_ids)))
    pattern = _search_pattern(query)
    if pattern:
        statement = statement.where(or_(Item.item_name.ilike(pattern, escape='\\'),
            Item.item_code.ilike(pattern, escape='\\'), (Item.nupco_code.ilike(pattern, escape='\\') | Item.nupco_shared_code.ilike(pattern, escape='\\')),
            OperationsOrderLine.line_number.ilike(pattern, escape='\\')))
    workflow = entry_filter(workflow)
    candidates = list(db.session.execute(statement.outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .with_only_columns(OperationsOrderLine.id, OperationsOrderLine.line_number,
            OperationsOrderLine.delivery_mode, OperationsOrderLine.delivery_location,
            source_family_sql().label('family'),
            OperationsOrderLine.price_wo_vat, OperationsOrderLine.vat_rate,
            OperationsOrder.currency,
            func.coalesce(POType.name, OperationsOrderLine.type).label('po_type'))
        .order_by(OperationsOrderLine.id)))
    tracking = tracking_quantity_snapshots_by_line_ids(line.id for line in candidates)
    with invoice_source_credits(booking_header_id=booking_header_id, financial_invoiceability=True):
        _validate_booking_order({order_id})
        available = source_capacity_by_line_ids(user, tracking)
    # The browsing list stays visible even if all free stock is booked. Booking
    # connections are chosen later on this exact PO Line.
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import unbilled_note_commitments_by_line_ids
    unbilled_notes = unbilled_note_commitments_by_line_ids(list(tracking))
    eligible, problems = [], []
    for line in candidates:
        if available.get(line.id, 0) <= 0: continue
        try:
            place = validate_destination(line)
            if workflow and (place=='nupco' if workflow=='direct_customers' else line.family!=workflow):
                continue
            if line.family == 'review':
                raise InvoiceValidationError('Record a supported canonical PO Type before invoicing.')
            if (line.price_wo_vat is None or line.vat_rate is None or not Decimal(line.price_wo_vat).is_finite()
                    or not Decimal(line.vat_rate).is_finite() or line.price_wo_vat < 0 or not 0 <= line.vat_rate <= 100):
                raise InvoiceValidationError('Canonical net Unit Price and VAT must be recorded before invoicing.')
            invoice_line_amounts(1, Decimal(line.price_wo_vat), Decimal(line.vat_rate))
            canonical_invoice_currency(line.currency)
        except InvoiceValidationError as exc:
            if len(problems) < 20: problems.append(str(exc) if str(exc).startswith(f'Line {line.line_number} ') else f'Line {line.line_number}: {exc}')
            continue
        eligible.append(line.id)
    total = len(eligible); pages = max(1, ceil(total / per_page)); page = min(page, pages)
    ids = eligible[(page-1)*per_page:page*per_page]
    lines = list(db.session.scalars(_line_statement(user).where(OperationsOrderLine.id.in_(ids))
        .options(*_options()).order_by(OperationsOrderLine.id))) if ids else []
    result = []
    for line in lines:
        finance = canonical_financial_snapshot(line, 1)
        result.append({
            'operations_order_id': str(line.operations_order_id), 'operations_line_id': str(line.id),
            'po_number': line.order.external_po_number, 'line_number': line.line_number,
            'item_id': str(line.item_id), 'item_name': line.item.item_name,
            'item_code': line.item.item_code, 'nupco_code': line.item.nupco_code, 'nupco_shared_code': line.item.nupco_shared_code,
            'remaining_qty': str(tracking[line.id].remaining_qty),
            'ordered_qty': str(tracking[line.id].quantity),
            'invoiced_qty': str(tracking[line.id].invoiced_qty),
            'booked_qty': str(tracking[line.id].booked_qty),
            'on_hold_qty': str(tracking[line.id].on_hold_qty),
            'invoiceable_qty': str(max(0, tracking[line.id].remaining_qty - int(unbilled_notes.get(line.id, 0)))),
            'max_qty': str(max(0, available[line.id])), 'currency': finance['currency'],
            'net_unit_price': str(finance['net_unit_price']) if include_money else None,
            'vat_rate': str(finance['vat_rate']) if include_money else None,
            'source_fingerprint': _fingerprint(line), **_context(line),
        })
    return {'results': result, 'source_errors': problems, 'total': total,
        'page': page, 'pages': pages, 'per_page': per_page,
        'operations_order_id': str(order_id), 'po_number': lines[0].order.external_po_number if lines else None}


def _normalize(payload):
    if not isinstance(payload, dict): raise InvoiceValidationError('Provide valid invoice information.')
    number, norm = normalize_invoice_number(payload.get('invoice_number'))
    normalize_e_inv_number(payload.get('e_inv_number'))
    direct = _direct_metadata(payload)
    no_po = bool(direct and not direct['operations_order_id'])
    try: when = actual(payload.get('invoice_date'), 'Invoice Date')
    except ValueError as exc: raise InvoiceValidationError(str(exc)) from None
    rows = payload.get('lines')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_MANUAL_LINES:
        raise InvoiceValidationError(f'Enter Invoice Qty on between 1 and {MAX_MANUAL_LINES:,} applicable item lines.')
    selected, seen = [], set()
    for row in rows:
        if not isinstance(row, dict): raise InvoiceValidationError('Invalid Invoice line.')
        raw = str(row.get('invoice_qty') if row.get('invoice_qty') is not None else '').strip()
        if not raw: continue
        if not raw.isascii() or not raw.isdigit():
            raise InvoiceValidationError('Invoice Quantity must be a whole positive number.')
        raw = raw.lstrip('0') or '0'
        if len(raw) > 19:
            raise InvoiceValidationError('Invoice Quantity exceeds the supported range.')
        if int(raw) == 0: continue
        qty = parse_positive_qty(raw)
        if no_po and row.get('operations_line_id') not in (None, ''):
            raise InvoiceValidationError('Choose the actual Sales PO before adding its lines to a Direct Customers invoice.')
        identity = str(row.get('item_id') if no_po else row.get('operations_line_id') or '')
        if not identity.isascii() or not identity.isdigit() or len(identity) > 19 or not 0 < int(identity) <= 9223372036854775807:
            raise InvoiceValidationError('Select a valid Item Master item.' if no_po else 'Select a valid canonical Sales PO line.')
        identity = int(identity)
        if identity in seen: raise InvoiceValidationError('Each item may appear only once in this invoice.' if no_po else 'Each Sales PO line may appear only once in this invoice.')
        if qty > 9223372036854775807: raise InvoiceValidationError('Invoice Quantity exceeds the supported range.')
        expected = row.get('source_fingerprint')
        if expected is not None and (not isinstance(expected, str) or len(expected) != 64
                or any(char not in '0123456789abcdef' for char in expected)):
            raise InvoiceValidationError('The PO source information is invalid. Select the PO again.')
        seen.add(identity)
        # No submitted mode or workflow field can turn manual creation into a
        # historical match or fabricate GR, upload, payment or delivery history.
        normalized = {'item_id' if no_po else 'operations_line_id': identity, 'invoice_qty': qty,
            'invoice_mode': 'NEW', 'source_fingerprint': expected}
        if no_po:
            finance = direct_financial_snapshot(qty, row.get('unit_price'), row.get('vat_rate'))
            normalized.update(unit_price=str(finance['net_unit_price']), vat_rate=str(finance['vat_rate']))
        selected.append(normalized)
    if not selected: raise InvoiceValidationError('Enter a positive Invoice Qty on at least one applicable item line.')
    return number, norm, when, selected


def _direct_selection(user, rows, *, lock=False):
    if current_source_context().booking_header_id:
        raise InvoiceValidationError('An invoice for an existing booking must use its actual Sales PO.')
    ids = [row['item_id'] for row in rows]
    statement = _item_statement(user).where(Item.id.in_(ids)).order_by(Item.id)
    if lock:
        statement = statement.with_for_update(read=True, of=Item).execution_options(populate_existing=True)
    selected = {item.id: item for item in db.session.scalars(statement)}
    if len(selected) != len(rows):
        raise InvoiceValidationError('One or more selected items are inactive, missing or outside your authorized scope.')
    finances = {}
    for row in rows:
        item = selected[row['item_id']]
        if row.get('source_fingerprint') is not None and not compare_digest(row['source_fingerprint'], _item_fingerprint(item)):
            raise InvoiceValidationError('Item Master information changed after selection. Select the item again and review the invoice.')
        finances[item.id] = direct_financial_snapshot(row['invoice_qty'], row['unit_price'], row['vat_rate'])
    validate_invoice_total(finance['total_value'] for finance in finances.values())
    return selected, finances


def _direct_review(number, when, rows, selected, finances, metadata, *, include_money=True):
    lines = []
    for row in rows:
        item = selected[row['item_id']]; finance = finances[item.id]
        lines.append({'operations_line_id': None, 'operations_order_id': None, 'item_id': str(item.id),
            'line_number': None, 'item_name': item.item_name, 'item_code': item.item_code, 'nupco_code': item.nupco_code,
            'invoice_qty': str(row['invoice_qty']), 'net_unit_price': str(finance['net_unit_price']) if include_money else None,
            'vat_rate': str(finance['vat_rate']) if include_money else None,
            'net_amount': str(finance['net_value']) if include_money else None,
            'vat_amount': str(finance['vat_value']) if include_money else None,
            'total_amount': str(finance['total_value']) if include_money else None,
            'source_fingerprint': _item_fingerprint(item), 'operation_type': DIRECT_CUSTOMERS, 'po_type': 'Direct Customers'})
    return {'invoice_number': number, 'invoice_date': when.isoformat(), 'currency': 'SAR',
        **metadata, 'operations_order_id': None, 'po_number': None, 'booking_header_id': None,
        'facility_name': metadata['customer_name'], 'area': metadata['city'], 'po_type': 'Direct Customers',
        'line_count': len(lines), 'total_qty': str(sum(row['invoice_qty'] for row in rows)), 'lines': lines,
        **{key: str(sum((f[field] for f in finances.values()), Decimal('0.000'))) if include_money else None
            for key, field in (('net_amount','net_value'),('vat_amount','vat_value'),('total_amount','total_value'))},
        'monetary_scale': 3, 'rounding': 'ROUND_HALF_UP'}


def _selection(user, rows, *, lock=False):
    ids = [r['operations_line_id'] for r in rows]
    selected = (_load_locked_lines(ids) if lock else
        {line.id: line for line in db.session.scalars(select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(ids)).options(*_options()))})
    if len(selected) != len(rows): raise InvoiceValidationError('One or more selected Sales PO lines no longer exist.')
    items = sorted({line.item_id for line in selected.values() if line.item_id})
    if lock and items:
        list(db.session.scalars(select(Item).where(Item.id.in_(items)).order_by(Item.id)
            .with_for_update(read=True, of=Item).execution_options(populate_existing=True)))
    # Reload all context in one query under the canonical parent/line locks.
    selected = {line.id: line for line in db.session.scalars(select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(sorted(selected))).options(*_options())
        .execution_options(populate_existing=True))}
    scope = scope_for_user(user)
    tracking = tracking_quantity_snapshots_by_line_ids(selected)
    available = source_capacity_by_line_ids(user, tracking, lock=lock)
    from .line_booking_entry import current_credits
    credits = current_credits()
    if credits is not None:
        # Canonical operational Remaining already subtracts active Booking,
        # On Hold, DOE and historical adjustments. Only the exact selected
        # booking lines may return credit to this one invoice transaction.
        base = source_capacity_by_line_ids(user, tracking, lock=lock, financial=False)
        financial = financial_capacity_by_line_ids(tracking)
        available = {identity: min(int(financial.get(identity, 0)),
            int(base.get(identity, 0)) + int(credits.get(identity, 0)))
            for identity in tracking}
    operations, currencies, orders = set(), set(), set()
    finances = {}
    for row in rows:
        line = selected[row['operations_line_id']]
        if not _can_access_line_with_scope(scope, line) or (not delivery_cost_allowed(user) and is_delivery_cost_item(line.item)):
            raise InvoiceValidationError('One or more selected PO lines are outside your authorized Sales scope.')
        if (not line.is_active or line.is_cancelled or line.line_type != 'NORMAL'
                or line.order.po_status != 'Active' or line.order.is_closed
                or line.item is None or not line.item.is_active):
            raise InvoiceValidationError('A selected Sales PO line is inactive, cancelled, closed or otherwise ineligible.')
        validate_destination(line)
        if row['source_fingerprint'] is not None and not compare_digest(row['source_fingerprint'], _fingerprint(line)):
            raise InvoiceValidationError('Sales PO information changed after selection. Select the PO again and review its current quantities and financial values.')
        maximum = max(0, available.get(line.id, 0))
        if row['invoice_qty'] > maximum:
            raise InvoiceValidationError(f'PO {line.order.external_po_number} / Line {line.line_number}: Invoiceable Qty is {maximum:,}; Invoice Qty is {row["invoice_qty"]:,}.')
        finance = canonical_financial_snapshot(line, row['invoice_qty'])
        currencies.add(finance['currency']); operations.add(_context(line)['operation_type'])
        orders.add(line.operations_order_id); finances[line.id] = finance
    if len(orders) != 1:
        raise InvoiceValidationError('Select items from one Sales PO for this invoice.')
    _validate_booking_order(orders)
    if 'review' in operations:
        invalid = next(line for line in selected.values() if _context(line)['operation_type'] == 'review')
        saved_type = (invalid.po_type.name if invalid.po_type else None) or invalid.type
        raise InvoiceValidationError(f'PO {invalid.order.external_po_number} / Line {invalid.line_number}: '
            f'unsupported or missing canonical PO Type {saved_type!r}. Correct this source PO line before invoicing.')
    if currencies != {'SAR'}:
        raise InvoiceValidationError('Manual invoices use SAR. Review the selected Sales PO currency before invoicing; currencies cannot be converted or relabelled here.')
    validate_invoice_total(finance['total_value'] for finance in finances.values())
    return selected, finances


def _review(number, when, rows, selected, finances, *, include_money=True):
    def text_total(values):
        return ', '.join(dict.fromkeys(str(value) for value in values if value)) or None
    lines = []
    for row in rows:
        line = selected[row['operations_line_id']]; finance = finances[line.id]
        lines.append({'operations_line_id': str(line.id), 'operations_order_id': str(line.operations_order_id),
            'item_id': str(line.item_id), 'line_number': line.line_number, 'item_name': line.item.item_name,
            'item_code': line.item.item_code, 'nupco_code': line.item.nupco_code, 'invoice_qty': str(row['invoice_qty']),
            'net_unit_price': str(finance['net_unit_price']) if include_money else None,
            'vat_rate': str(finance['vat_rate']) if include_money else None,
            'net_amount': str(finance['net_value']) if include_money else None,
            'vat_amount': str(finance['vat_value']) if include_money else None,
            'total_amount': str(finance['total_value']) if include_money else None,
            'source_fingerprint': _fingerprint(line), **_context(line)})
    return {'invoice_number': number, 'invoice_date': when.isoformat(), 'currency': 'SAR',
        'booking_header_id': str(current_source_context().booking_header_id) if current_source_context().booking_header_id else None,
        'operations_order_id': str(next(iter(selected.values())).operations_order_id),
        'po_number': next(iter(selected.values())).order.external_po_number,
        'facility_name': text_total(line['facility_name'] for line in lines),
        'area': text_total(line['area'] for line in lines),
        'po_type': lines[0]['po_type'] if len({line['po_type'] for line in lines}) == 1 else 'Multiple',
        'po_types': list(dict.fromkeys(line['po_type'] for line in lines)),
        'workflow_families':list(dict.fromkeys(line['workflow_family'] for line in lines)),
        'line_count': len(lines), 'total_qty': str(sum(r['invoice_qty'] for r in rows)),
        'net_amount': str(sum((f['net_value'] for f in finances.values()), Decimal('0.000'))) if include_money else None,
        'vat_amount': str(sum((f['vat_value'] for f in finances.values()), Decimal('0.000'))) if include_money else None,
        'total_amount': str(sum((f['total_value'] for f in finances.values()), Decimal('0.000'))) if include_money else None,
        'lines': lines, 'monetary_scale': 3, 'rounding': 'ROUND_HALF_UP'}


def _validate_direct_po_customer(customer_name, sources):
    # Existing free-text destinations are authoritative; no artificial customer
    # identity is introduced. The same actual destination supports delivery.
    normalized_customer = ' '.join(str(customer_name or '').split()).casefold()
    for source in sources:
        if validate_destination(source)=='nupco':
            raise InvoiceValidationError(f'Line {source.line_number} delivers to a NUPCO Store. Use ASN invoicing.')
        destination = next((str(value) for value in (source.facility_name, source.hospital)
            if value and str(value).strip()), '')
        if destination and normalized_customer != ' '.join(destination.split()).casefold():
            raise InvoiceValidationError('Customer Name must match the actual customer or facility on the selected Sales PO items.')


def _verify_filter(payload, evidence):
    route = entry_filter(payload.get('invoice_workflow'))
    if route in ('marketplace','asn'):
        for row in evidence['lines']:
            if row.get('workflow_family') != route:
                raise InvoiceValidationError(f"Line {row.get('line_number') or '—'} does not belong to the selected invoice workflow. Review its destination.")


def _review_selection(user, number, when, rows, metadata, *, lock=False, include_money=True):
    if metadata and not metadata['operations_order_id']:
        selected, finances = _direct_selection(user, rows, lock=lock)
        return _direct_review(number, when, rows, selected, finances, metadata, include_money=include_money)
    selected, finances = _selection(user, rows, lock=lock)
    if metadata:
        if {line.operations_order_id for line in selected.values()} != {metadata['operations_order_id']}:
            raise InvoiceValidationError('The selected items must belong to the chosen Sales PO.')
        _validate_direct_po_customer(metadata['customer_name'], selected.values())
    result = _review(number, when, rows, selected, finances, include_money=include_money)
    if metadata:
        result.update({**metadata, 'operations_order_id': str(metadata['operations_order_id']),
            'operation_type': DIRECT_CUSTOMERS, 'po_type': 'Direct Customers'})
    return result


def preview(user, payload, *, include_money=True):
    if isinstance(payload, dict) and (payload.get('booking_source') is not None or payload.get('booking_header_id') is not None):
        from .booking_creation import preview as booking_preview
        return booking_preview(user, payload, include_money=include_money)
    with financial_invoiceability():
        return _preview(user, payload, include_money=include_money)


def _preview(user, payload, *, include_money=True):
    authorize(user, 'invoices', edit=True)
    number, norm, when, rows = _normalize(payload)
    if invoice_number_exists(number): raise InvoiceValidationError('Invoice Number already exists.')
    metadata = _direct_metadata(payload)
    from .line_booking_entry import validate_selections, credit_scope
    credits, selections = validate_selections(user, rows, payload.get('line_bookings'), direct=bool(metadata))
    with credit_scope(credits if not metadata else None):
        evidence = _review_selection(user, number, when, rows, metadata)
    _verify_filter(payload, evidence)
    if not metadata:
        evidence['line_bookings'] = [{key: str(value) if key != 'booking_ref' else value for key,value in selection.items()}
            for selection in selections]
    evidence['e_inv_number'] = normalize_e_inv_number(payload.get('e_inv_number'))
    public = evidence
    if not include_money:
        public = {key: (None if key in ('net_amount', 'vat_amount', 'total_amount') else value)
            for key, value in evidence.items()}
        public['lines'] = [{key: (None if key in ('net_unit_price', 'vat_rate', 'net_amount', 'vat_amount', 'total_amount') else value)
            for key, value in line.items()} for line in evidence['lines']]
    return {'review': public, 'review_token': review_token(user, 'create', evidence)}


def create(user, payload):
    if isinstance(payload, dict) and (payload.get('booking_source') is not None or payload.get('booking_header_id') is not None):
        from .booking_creation import create as booking_create
        return booking_create(user, payload)
    with financial_invoiceability():
        return _create(user, payload)


def _create(user, payload):
    authorize(user, 'invoices', edit=True)
    number, norm, when, rows = _normalize(payload)
    e_inv_number = normalize_e_inv_number(payload.get('e_inv_number'))
    metadata = _direct_metadata(payload)
    action = None
    if payload.get('request_key') is not None:
        try:
            action, replay = begin_action(user, 'invoice_manual_create', {
                'request_key': payload['request_key'], 'invoice_number': number,
                'invoice_date': when.isoformat(), 'e_inv_number': e_inv_number, 'lines': rows,
                'direct_customer': metadata,
                'booking_header_id': current_source_context().booking_header_id,
                'line_bookings': payload.get('line_bookings')})
        except ValueError as exc: raise InvoiceValidationError(str(exc)) from None
        if replay:
            from .operations_services import _load_invoice
            _load_invoice(user, int(action.result['invoice_id']))
            return dict(action.result)
    key = int.from_bytes(sha256(('invoice-number:' + norm).encode()).digest()[:8], 'big', signed=True)
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})
    from .line_booking_entry import validate_selections, credit_scope, lock_selected_sources, invoice_selections
    requested_connections = invoice_selections(rows, payload.get('line_bookings'), direct=bool(metadata))
    lock_selected_sources(requested_connections)
    # Lock Sales PO / line identities first, as the existing invoice and booking
    # writers do. Then lock each exact booking row and recheck its remaining
    # uninvoiced balance before writing the invoice and its financial overlap.
    credits, selections = validate_selections(user, rows, requested_connections)
    with credit_scope(credits if not metadata else None):
        evidence = _review_selection(user, number, when, rows, metadata, lock=True)
    locked_credits, locked_selections = validate_selections(user, rows, requested_connections, lock=True)
    if locked_credits != credits or locked_selections != selections:
        raise InvoiceValidationError('The selected active booking quantities changed. Reopen Select Booking and review this invoice.')
    _verify_filter(payload, evidence)
    if not metadata:
        evidence['line_bookings'] = [{key: str(value) if key != 'booking_ref' else value for key,value in selection.items()}
            for selection in locked_selections]
    evidence['e_inv_number'] = e_inv_number
    if metadata or payload.get('review_token') is not None:
        validate_review_token(user, 'create', evidence, payload.get('review_token'))
    group = {'invoice_number': number, 'e_inv_number': e_inv_number,
        'invoice_date': when, 'currency': 'SAR', 'lines': rows}
    if metadata: group.update(metadata)
    invoice = save_invoice_groups(groups=[group], actor_user=user, bulk=False)[0]
    if selections:
        from .line_booking_entry import apply_selections
        apply_selections(user, invoice, selections)
    if metadata and metadata['operations_order_id']:
        from .operations_services import ensure_workflow, record_history
        from SIERRA_HEALTHCARE.app.core.timezone import utcnow
        invoice.customer_name = metadata['customer_name']; invoice.city = metadata['city']
        invoice.customer_reference = metadata['customer_reference']
        workflow = ensure_workflow(invoice, user)
        workflow.resolved_operation_type = DIRECT_CUSTOMERS
        for line in invoice.lines:line.workflow_family_snapshot='direct'
        workflow.classification_reason = 'Explicit reviewed Direct Customers invoice with its actual Sales PO.'
        workflow.classified_by_user_id = user.id; workflow.classified_at = utcnow()
        workflow.pending_since = invoice.created_at; workflow.last_status = 'pod_pending'
        record_history(invoice, user, 'DIRECT_CUSTOMERS_DETAILS_RECORDED', {}, metadata)
    if current_source_context().booking_header_id:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import apply_booking_invoice_allocations
        apply_booking_invoice_allocations(user, current_source_context().booking_header_id, invoice)
    if selections or current_source_context().booking_header_id:
        from .asn_links import apply_pending
        apply_pending(user)
    result = {'invoice_id': str(invoice.id), 'invoice_number': invoice.invoice_number,
        'e_inv_number': invoice.e_inv_number}
    if action is not None: action.result = result
    return result
