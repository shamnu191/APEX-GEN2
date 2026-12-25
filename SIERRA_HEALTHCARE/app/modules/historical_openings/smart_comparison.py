"""Saved, normalized Sales PO comparisons on the existing import protocol.

This module writes preview metadata only. Canonical Sales Orders are changed
exclusively by smart_commit after an explicit, fresh confirmation.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import select, func, text, insert, delete, tuple_

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.upload_contracts import MAX_XLSX_COLUMNS
from SIERRA_HEALTHCARE.app.modules.operations import importing as legacy
from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import REFERENCE_ONLY_REVISED_FIELDS
from SIERRA_HEALTHCARE.app.modules.operations.columns import OPERATIONS_COLUMNS, line_value
from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import validate_entry, line_type, money
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.po_status import normalize_po_status, preview_transition
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.upload_sales import resolve_sales_rows
from SIERRA_HEALTHCARE.app.modules.operations.doe_import import (
    DOE_FIELDS, active_entries_by_line, plan_target, proposed_context, validate_target, public_plan)
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import (OpeningImportBatch as Batch, OpeningImportRow as Stage,
                     SalesPOImportChange as Change)
from .rules import OpeningValidationError, MAX_IMPORT_ROWS, quantity
from .import_classifications import normalize_excel_delivery_mode, resolve_upload_facility_types
from .importing import (_existing_context, _clean_json, _fingerprint, _error,
                        LINE_FIELDS, RELATION_FIELDS, chunks_iter)

CLEAR_MARKER = '[CLEAR]'
TEXT_FIELDS = frozenset({'area', 'hospital', 'delivery_location', 'facility_name', 'moh_code', 'hospital_code',
                        'hospital_internal_po', 'tender', 'remarks'})
CLEAR_FIELDS = TEXT_FIELDS | {'schedule_date', 'po_type', 'supervisor', 'med_rep', 'delivery_mode', 'facility_type'}
CORRECTION_FIELDS = frozenset({'delivered', 'historical_remaining_adjustment', 'opening_invoiced_overlap_qty', 'is_cancelled'})
EDITABLE_FIELDS = TEXT_FIELDS | CORRECTION_FIELDS | {'delivery_mode', 'facility_type_id', 'quantity', 'invoiced_qty', 'price_wo_vat', 'vat_rate', 'schedule_date',
    'po_type_id', 'supervisor_user_id', 'salesman_user_id', 'supervisor', 'med_rep',
    'adjustment_value', 'adjustment_description'}
LABELS = {c.key: c.label for c in OPERATIONS_COLUMNS}
LABELS.update(historical_remaining_qty='Historical Remaining', is_cancelled='Line Status', historical_remaining_adjustment='Historical Remaining Adjustment', facility_type_id='Facility Type', delivery_mode='Delivery Mode', quantity='Quantity', price_wo_vat='Unit Price', po_type_id='PO Type',
              supervisor_user_id='Supervisor', salesman_user_id='Sales Representative',
              adjustment_value='Penalty Value', adjustment_description='Penalty Description',
              entry_value='VALUE', vat_amount='VAT AMOUNT',
              doe_unit_price_difference='DOE Unit Price Difference', doe_value='DOE Value',
              penalty_report_description='Penalty Description')
REFERENCE_FIELDS = frozenset({'po_type_id', 'facility_type_id', 'supervisor_user_id', 'salesman_user_id'})
DECIMAL_FIELDS = frozenset({'price_wo_vat', 'price_w_vat', 'adjustment_value', 'entry_value', 'vat_amount', 'doe_unit_price_difference', 'doe_value'})
INTEGER_FIELDS = frozenset({'quantity', 'vat_rate', 'doe_qty', 'invoiced_qty', 'booked', 'on_hold', 'delivered', 'remaining'})
READ_ONLY_FIELDS = (frozenset(legacy.DERIVED_INPUT_KEYS) - {'invoiced_qty', 'doe_qty'}) | {'remaining', 'stock_availability_qty', 'line_type', 'update_date'} | REFERENCE_ONLY_REVISED_FIELDS
DERIVED_FIELDS = frozenset({'historical_remaining_qty', 'remaining', 'price_w_vat', 'vat_amount', 'stock_availability_qty', 'product_description', *legacy.TOTAL_KEYS})


class StaleComparison(OpeningValidationError):
    """The saved comparison is no longer an approvable description of the DB."""


class PatchConflict(OpeningValidationError):
    """Submitted patch columns cannot describe one consistent canonical edit."""


def require_import_actor(actor):
    if (scope_for_user(actor).restricted or not module_permissions(actor, 'operations_order_tracking').edit
            or not getattr(actor, 'is_active', False) or getattr(actor, 'access_status', 'ACTIVE') != 'ACTIVE'):
        raise OpeningValidationError('Authorized Staff/Admin Sales Orders Edit access is required for this import.')


def display_value(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, 'f')
    return str(value)


def digest(value):
    return hashlib.sha256(json.dumps(value, default=display_value, sort_keys=True,
                                    separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def parse_smart_cells(cells, mapping, excel_row, *, id_column=None, patch_version=1):
    """Parse literals without interpreting blank optional cells as edits."""
    source = {'excel_row': excel_row, 'provided_fields': [], 'clear_fields': [],
              '_input_fields': sorted(mapping)}
    if patch_version >= 2:
        source.update(patch_version=patch_version, uploaded_fields=sorted(mapping))
    errors = []
    for key, index in mapping.items():
        cell = cells[index] if index < len(cells) else None
        raw = cell.value if cell is not None else None
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            source[key] = None
            continue
        source['provided_fields'].append(key)
        label = LABELS.get(key, key.replace('_', ' ').title())
        try:
            if key in REFERENCE_ONLY_REVISED_FIELDS:
                raise OpeningValidationError(f'{label} is a reference-only export field. Leave it blank on upload; use Add Penalty in the authorized Sales PO details.')
            if getattr(cell, 'data_type', '') == 'f':
                raise OpeningValidationError(f'{label} must be a literal value, not an Excel formula.')
            if isinstance(raw, str) and raw.strip() == CLEAR_MARKER:
                if key not in CLEAR_FIELDS:
                    raise OpeningValidationError(f'{label} cannot be cleared by Excel. Use its authorized business workflow.')
                source['clear_fields'].append(key)
                value = None
            elif key == 'line_status':
                value = str(raw).strip().casefold()
                if value not in {'active', 'cancelled'}:
                    raise OpeningValidationError('Line Status must be Active or Cancelled.')
                value = value.title()
            elif key == 'po_status':
                value = normalize_po_status(raw)
            elif key == 'delivery_mode':
                value = normalize_excel_delivery_mode(raw)
            elif key == 'facility_type':
                value = ' '.join(str(raw).split())
                if len(value) > 120:
                    raise OpeningValidationError('Facility Type must be 120 characters or fewer.')
            elif key == 'nupco_code':
                value = (legacy._text_with_limit(cell, label, 64, identifier=True)
                         if isinstance(raw,str) and not (raw.strip().isascii() and raw.strip().isdigit()) else legacy.nupco_identifier(cell))
            elif key in legacy.CODE_KEYS:
                value = legacy._text_with_limit(cell, label, legacy.TEXT_LENGTHS.get(key), identifier=True)
            elif key in INTEGER_FIELDS and key != 'vat_rate':
                value = quantity(raw, label, optional=True, signed=False)
            elif key == 'doe_unit_price_difference':
                from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_services import _rate
                value = _rate(str(raw).strip().replace(',', ''))
            elif key == 'doe_value':
                from decimal import InvalidOperation, localcontext
                try:
                    with localcontext() as context:
                        context.prec = 50
                        value = Decimal(str(raw).strip().replace(',', ''))
                        if isinstance(raw, bool) or not value.is_finite() or abs(value) >= Decimal('1e35') or value != value.quantize(Decimal('0.001')):
                            raise InvalidOperation
                        value = value.quantize(Decimal('0.001'))
                except (InvalidOperation, ValueError):
                    raise OpeningValidationError('DOE Value must be finite with no more than three decimal places and fit the existing financial precision.') from None
            elif key in DECIMAL_FIELDS or key in legacy.TOTAL_KEYS:
                value = money(raw, label, signed=True)
            elif key == 'vat_rate':
                value = legacy._vat_from_cell(cell)
            elif key in {'schedule_date', 'update_date'}:
                value = legacy._date_from_cell(cell, label)
            elif key == 'line_type':
                value = line_type(raw)
            else:
                value = legacy._text_with_limit(cell, label, legacy.TEXT_LENGTHS.get(key, 4000))
            source[key] = value
        except (ValueError, TypeError) as exc:
            source[key] = None
            errors.append(_error(excel_row, label, raw, str(exc)))
    required = ('po_number', 'line_number') if patch_version >= 2 else ('po_number', 'line_number', 'quantity')
    for key in required:
        if source.get(key) is None:
            errors.append(_error(excel_row, LABELS[key], '', f'{LABELS[key]} is required.'))
    # Optional exported ID is evidence against an accidental rename, never a
    # substitute matching key or a client-selected UPDATE target.
    if id_column is not None and id_column < len(cells):
        cell = cells[id_column]
        if cell.value not in (None, ''):
            try:
                raw = legacy._identifier_from_cell(cell, 'Existing ID')
                if not raw or not raw.isdigit() or not 0 < int(raw) <= 9223372036854775807:
                    raise OpeningValidationError('Existing ID must be a positive canonical BIGINT.')
                source['source_record_id'] = raw
            except ValueError as exc:
                errors.append(_error(excel_row, 'Existing ID', cell.value, str(exc)))
    source['provided_fields'].sort()
    source['clear_fields'].sort()
    return source, errors


def iter_smart_workbook(data, *, metadata=None):
    from .xlsx_stream import checked_source
    wb = load_workbook(checked_source(data), read_only=True, data_only=False, keep_links=False)
    try:
        ws = wb.active
        if (ws.max_column or 0) > MAX_XLSX_COLUMNS or (ws.max_row or 0) > MAX_IMPORT_ROWS + 12:
            raise OpeningValidationError('Sales Orders upload supports at most 100,000 rows and 64 columns.')
        from .smart_columns import patch_header_mapping, PATCH_VERSION
        header_row, mapping, detected, raw_headers = patch_header_mapping(ws)
        if metadata is not None:
            metadata.update(detected)
        id_column = mapping.pop('id', None)
        count = 0
        for n, cells in enumerate(ws.iter_rows(min_row=header_row + 1, max_col=MAX_XLSX_COLUMNS), header_row + 1):
            if all(cell.value is None or isinstance(cell.value, str) and not cell.value.strip() for cell in cells):
                continue
            if header_row > 1 and 'po_number' in mapping and 'line_number' in mapping and str(cells[mapping['po_number']].value or '').strip().upper() == 'TOTAL' and cells[mapping['line_number']].value in (None, ''):
                continue
            count += 1
            if count > MAX_IMPORT_ROWS:
                raise OpeningValidationError('Sales Orders upload supports at most 100,000 data rows.')
            source, errors = parse_smart_cells(cells, mapping, n, id_column=id_column, patch_version=PATCH_VERSION)
            if count == 1 and detected['header_errors']:
                # Retain a downloadable invalid snapshot instead of discarding
                # the unknown-heading evidence. One affected row fences the
                # entire atomic import; the UI also shows the file-level errors.
                source['header_errors'] = detected['header_errors']
                errors = detected['header_errors'] + errors
            unnamed = []
            for index, cell in enumerate(cells):
                if (index >= len(raw_headers) or not raw_headers[index]) and cell.value not in (None, ''):
                    unnamed.append({'column': index + 1, 'value': display_value(cell.value)})
                    errors.append(_error(n, f'Column {index + 1}', cell.value,
                        'This populated column has no heading. Use an exact official heading or remove the column.'))
            if unnamed:
                source['unnamed_columns'] = unnamed
            yield source, errors
        if not count:
            raise OpeningValidationError('No Sales Orders data rows were found.')
    finally:
        wb.close()


def _record_hash(line, po_number, snap, opening, parent_id=None):
    if line is None:
        return digest({'exists': False, 'operations_order_id': parent_id, 'po_number': po_number})
    values = {c.name: getattr(line, c.name) for c in OperationsOrderLine.__table__.columns}
    values['po_number'] = po_number
    values['po_status'] = line.order.po_status
    # The preserved legacy flag has no effect on invoice routing.
    values['order_updated_at'] = line.order.updated_at
    values['commitments'] = [snap.invoiced_qty, snap.booked_qty, snap.on_hold_qty, snap.doe_qty, snap.opening_delivered_qty] if snap else None
    values['opening'] = [opening.opening.id, opening.opening.version,
                         opening.opening.original_po_qty, opening.opening.imported_remaining_qty] if opening else None
    return digest(values)


def _new_amounts(row):
    if row.get('delivered') not in (None, 0):
        raise OpeningValidationError('Delivered is obsolete for historical corrections. Use INVOICED QTY in the current 38-column template.')
    target=row.get('invoiced_qty')
    ordered=row.get('quantity')
    doe = (row.get('_doe_plan') or {}).get('quantity', 0)
    historical_remaining=ordered-target if target is not None and ordered is not None else (
        row['remaining'] + doe if row.get('remaining') is not None else None)
    amounts=validate_entry(kind=row.get('line_type'),qty=ordered,remaining=historical_remaining,
        unit_price=row.get('price_wo_vat'),vat_rate=row.get('vat_rate'),value=row.get('entry_value'),
        vat_amount=row.get('vat_amount'),description=row.get('adjustment_description'))
    if target is not None and (target<0 or target>int(ordered or 0)):
        raise OpeningValidationError('Invoiced Qty must be between zero and Ordered Qty.')
    adjustment=0
    if target is not None and row.get('remaining') is not None:
        if not 0<=row['remaining']<=ordered:raise OpeningValidationError('Remaining Qty must be between zero and Ordered Qty.')
        adjustment=row['remaining']-(historical_remaining-doe)
    row.update(line_type=amounts.line_type,quantity=amounts.quantity,opening_delivered_qty=0,delivered=0,
        opening_invoiced_overlap_qty=0,historical_remaining_adjustment=adjustment,
        imported_remaining_qty=amounts.remaining_snapshot,historical_invoiced_qty=amounts.historical_invoiced,
        remaining=int(amounts.quantity or 0)-int(amounts.historical_invoiced or 0)-doe+adjustment,
        vat_rate=amounts.vat_rate,price_wo_vat=amounts.unit_price,price_w_vat=amounts.unit_price_with_vat,
        adjustment_value=amounts.adjustment_value,adjustment_description=amounts.adjustment_description,
        entry_value=amounts.value,vat_amount=amounts.vat_amount,entry_indicator=amounts.indicator)
    return amounts


def _value_type(field):
    if field in REFERENCE_FIELDS:
        return 'reference'
    if field in DECIMAL_FIELDS or field in legacy.TOTAL_KEYS:
        return 'decimal'
    if field in INTEGER_FIELDS or field in {'historical_remaining_adjustment', 'historical_remaining_qty'}:
        return 'integer'
    if field == 'schedule_date':
        return 'date'
    return 'text'


def _change(field, old, new, *, old_label=None, new_label=None):
    kind = 'NEW_REMARKS' if field == 'remarks' and not old and new else 'REMARKS_CHANGED' if field == 'remarks' else 'UPDATE_REQUIRED'
    if field == 'delivered':
        kind = 'DELIVERED_UPDATED'
    elif field == 'is_cancelled':
        kind = 'LINE_CANCELLED' if new else 'LINE_ACTIVATED'
    elif field == 'po_status':
        kind = 'PO_STATUS_UPDATED'
    if new is None:
        kind = 'CLEARED'
    return dict(field_name=field, column_label=LABELS.get(field, field), value_type=_value_type(field),
                change_type=kind, old_value=display_value(old if old_label is None else old_label),
                new_value=display_value(new if new_label is None else new_label))


def _proposed_remaining(proposed, snap, *, historical=False):
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_value
    plan=proposed.get('_quantity_correction')
    if plan:return plan['historical_remaining'] if historical else plan['remaining']
    balance=remaining_qty_value(proposed.get('quantity'),snap.invoiced_qty,snap.booked_qty,
        snap.on_hold_qty,(proposed.get('_doe_plan') or {}).get('quantity',snap.doe_qty),snap.opening_delivered_qty,
        proposed.get('historical_remaining_adjustment'),snap.opening_invoiced_overlap_qty,snap.delivered_qty,snap.historical_invoiced_qty)
    return balance if historical or not proposed.get('is_cancelled') else 0


def _patch_physical_fields(source, line):
    provided = set(source.get('provided_fields', []))
    allowed = provided & EDITABLE_FIELDS
    for entered, actual in (('po_type', 'po_type_id'), ('facility_type', 'facility_type_id'), ('supervisor', 'supervisor_user_id'),
                            ('med_rep', 'salesman_user_id')):
        if entered in provided:
            allowed.add(actual)
    if {'remaining', 'invoiced_qty'} & provided:
        allowed.update({'historical_remaining_adjustment', 'opening_invoiced_overlap_qty'})
    if 'line_status' in provided:
        allowed.add('is_cancelled')
    if line.line_type == 'PENALTY' and 'entry_value' in provided:
        allowed.add('adjustment_value')
    allowed -= {'supervisor', 'med_rep', 'delivered'}
    # Historical imports can retain a name without a canonical assignment.
    # An explicit clear may remove that label; omitted/same-ID labels still
    # remain immutable. Do not invent an account solely to clear legacy text.
    for display, relation in (('supervisor', 'supervisor_user_id'), ('med_rep', 'salesman_user_id')):
        if display in source.get('clear_fields', []) and getattr(line, relation) is None:
            allowed.add(display)
    return allowed


def _patch_effects(source, proposed, line, snap):
    """Report actual calculated consequences without making them SQL inputs."""
    old_qty, new_qty = line.quantity, proposed.get('quantity')
    old_price, new_price = line.price_w_vat, proposed.get('price_w_vat')
    commitments = snap.invoiced_qty + snap.booked_qty + snap.on_hold_qty + snap.doe_qty
    old_values = {'remaining': snap.remaining_qty, 'price_w_vat': old_price}
    new_values = {'remaining': _proposed_remaining(proposed, snap), 'price_w_vat': new_price}
    if line.is_cancelled or proposed.get('is_cancelled'):
        old_values['historical_remaining_qty'] = snap.historical_remaining_qty
        new_values['historical_remaining_qty'] = _proposed_remaining(proposed, snap, historical=True)
    for field, old_count, new_count in (
        ('total_price', old_qty, new_qty),
        ('total_price_on_hold', snap.on_hold_qty, snap.on_hold_qty),
        ('total_price_booked', snap.booked_qty, snap.booked_qty),
        ('total_price_delivered', int(line.delivered or 0), int(proposed.get('delivered') or 0)),
        ('total_price_remaining', snap.remaining_qty, new_values['remaining']),
    ):
        old_values[field] = OperationsOrderLine._total(old_price, old_count)
        new_values[field] = OperationsOrderLine._total(new_price, new_count)
    if line.line_type == 'PENALTY':
        old_values['total_price'] = line.total_price
        new_values['total_price'] = Decimal(proposed.get('adjustment_value') or 0).quantize(Decimal('0.001'))
        old_values['vat_amount'] = new_values['vat_amount'] = Decimal('0.000')
        if line.item_id is None and line.adjustment_description != proposed.get('adjustment_description'):
            old_values['product_description'] = line.product_description
            new_values['product_description'] = proposed.get('adjustment_description')
    else:
        def tax(price, net, qty):
            if price is None or net is None:
                return Decimal('0.000') if qty == 0 else None
            return ((price - net) * int(qty or 0)).quantize(Decimal('0.001'))
        old_values['vat_amount'] = tax(old_price, line.price_wo_vat, old_qty)
        new_values['vat_amount'] = tax(new_price, proposed.get('price_wo_vat'), new_qty)
    if old_values['remaining'] != new_values['remaining']:
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import stock_coverage
        available = getattr(line, 'stock_availability_qty', None)
        old_values['stock_availability_qty'] = stock_coverage(available, old_values['remaining']).label
        new_values['stock_availability_qty'] = stock_coverage(available, new_values['remaining']).label
    effects = []
    for field in sorted(old_values):
        old, new = old_values[field], new_values[field]
        if old == new:
            continue
        change = _change(field, old, new)
        change['change_type'] = 'DERIVED_EFFECT'
        if field == 'remaining' and (line.is_cancelled or proposed.get('is_cancelled')):
            change['column_label'] = 'Operational Remaining Requirement'
        elif field in {'remaining', 'historical_remaining_qty'} and source.get('remaining') is not None:
            change.update(column_label='REMAINING QTY (historical target)', change_type='REQUESTED_TARGET')
        elif field in {'remaining', 'historical_remaining_qty'}:
            change['column_label'] = 'Remaining Automatically Recalculated' if source.get('delivered') is not None else 'Remaining (calculated)'
        effects.append(change)
    return effects


def _compare_read_only(source, proposed, line, snap, opening, errors):
    n = source['excel_row']
    expected = {
        'invoiced_qty': snap.invoiced_qty, 'booked': snap.booked_qty, 'on_hold': snap.on_hold_qty,
        'delivered': int(line.delivered or 0), 'remaining': snap.remaining_qty,
        'item_code': proposed.get('item_code'), 'product_description': proposed.get('product_description'),
        'item_type': proposed.get('item_type'), 'price_w_vat': proposed.get('price_w_vat'),
        'line_type': line.line_type or 'NORMAL', 'update_date': line_value(line, 'update_date'),
    }
    if 'stock_availability_qty' in source.get('provided_fields', []):
        expected['stock_availability_qty'] = line_value(line, 'stock_availability_qty', quantity_snapshot=snap)
    price = proposed.get('price_w_vat')
    old_price = line.price_w_vat
    quantities = {'total_price': proposed.get('quantity'), 'total_price_on_hold': snap.on_hold_qty,
                  'total_price_booked': snap.booked_qty, 'total_price_delivered': int(line.delivered or 0),
                  'total_price_remaining': _proposed_remaining(proposed, snap)}
    for field, qty in quantities.items():
        expected[field] = (price * qty).quantize(Decimal('0.001')) if price is not None and qty is not None else None
    if line.line_type == 'PENALTY':
        expected['total_price'] = proposed.get('adjustment_value')
    for field, wanted in expected.items():
        if field in {'remaining', 'invoiced_qty'} and source.get('patch_version', 1) >= 2:
            continue  # Corrections are validated against active commitments, not historical evidence.
        actual = source.get(field)
        if actual is None:
            continue
        acceptable = [wanted]
        # An exported derived value left unchanged is not an attempted edit.
        # A matching newly calculated value is also accepted as a check only.
        if field == 'price_w_vat':
            acceptable.append(old_price)
        elif field == 'total_price':
            acceptable.append(line.total_price)
        elif field in quantities and old_price is not None:
            old_qty = snap.remaining_qty if field == 'total_price_remaining' else quantities[field]
            acceptable.append((old_price * int(old_qty or 0)).quantize(Decimal('0.001')))
        elif field == 'remaining' and opening:
            acceptable.append(opening.opening.imported_remaining_qty)
        if field in {'item_type', 'stock_availability_qty'}:
            match = str(actual).strip().casefold() in [str(v).strip().casefold() for v in acceptable]
        else:
            match = actual in acceptable
        if not match:
            errors.append(_error(n, LABELS.get(field, field), actual,
                f'Read-only {LABELS.get(field, field)} does not match the canonical value. Clear this Excel cell; it cannot update the business record.'))


def evaluate_smart_chunk(rows_with_errors, batch, *, actor, expected=None, lock=False, locked_line_ids=None):
    """Resolve identities and commitments in batches; never one lookup per row."""
    rows = [dict(source) for source, _ in rows_with_errors]
    require_import_actor(actor)
    po_numbers = sorted({s['po_number'] for s in rows if s.get('po_number')})
    parents = dict(db.session.execute(select(OperationsOrder.external_po_number, OperationsOrder.id)
        .where(OperationsOrder.external_po_number.in_(po_numbers))).all()) if po_numbers else {}
    parent_statuses = dict(db.session.execute(select(OperationsOrder.external_po_number, OperationsOrder.po_status).where(OperationsOrder.id.in_(parents.values()))).all()) if parents else {}
    lines, snapshots, openings, _actual = _existing_context(rows, parent_ids=parents)
    from SIERRA_HEALTHCARE.app.modules.operations.quantity_corrections import correction_context, plan_correction
    correction_contexts=correction_context([line.id for line in lines.values()],lock=lock,snapshots=snapshots,states=openings,actual=_actual)
    doe_rows = [source for source in rows if DOE_FIELDS.intersection(source.get('provided_fields', []))]
    doe_line_ids = [lines[(s.get('po_number'), s.get('line_number'))].id for s in doe_rows
                    if (s.get('po_number'), s.get('line_number')) in lines]
    doe_entries = active_entries_by_line(doe_line_ids) if doe_rows else {}
    if doe_rows:
        from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_services import capabilities
        doe_permissions = capabilities(actor)
    else:
        doe_permissions = {}
    if lock and locked_line_ids is not None and any(int(line.id) not in locked_line_ids for line in lines.values()):
        raise StaleComparison('A PO line was created after the locking snapshot. Compare the workbook again.')
    type_ids = {line.po_type_id for line in lines.values() if line.po_type_id}
    types = {p.id: p for p in db.session.execute(select(POType).where(POType.id.in_(type_ids))).scalars()} if type_ids else {}
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    existing_item_ids = {line.item_id for line in lines.values() if line.item_id is not None}
    canonical_nupcos = dict(db.session.execute(select(Item.id, Item.nupco_code)
        .where(Item.id.in_(existing_item_ids))).all()) if existing_item_ids else {}
    old_users = {uid for line in lines.values() for uid in (line.supervisor_user_id, line.salesman_user_id) if uid}
    usernames = dict(db.session.execute(select(User.id, User.username).where(User.id.in_(old_users))).all()) if old_users else {}
    errors_by_row = {source['excel_row']: list(errors) for source, errors in rows_with_errors}
    resolver_errors = {source['excel_row']: [] for source in rows}
    item_rows, type_rows, sales_rows = [], [], []
    proposed = {}
    status_preflights = {}
    for source in rows:
        n = source['excel_row']
        line = lines.get((source.get('po_number'), source.get('line_number')))
        provided = set(source.get('provided_fields', []))
        if line:
            row = {**source, **{field: getattr(line, field) for field in LINE_FIELDS | CORRECTION_FIELDS}}
            row['invoiced_qty'] = source.get('invoiced_qty') if source.get('invoiced_qty') is not None else snapshots[int(line.id)].invoiced_qty
            if 'line_status' in provided:
                row['is_cancelled'] = source['line_status'] == 'Cancelled'
            row['po_status'] = source.get('po_status') if 'po_status' in provided else line.order.po_status
            for field in TEXT_FIELDS | {'delivery_mode', 'quantity', 'price_wo_vat', 'vat_rate', 'schedule_date', 'adjustment_description'}:
                if field in provided:
                    row[field] = source.get(field)
            if 'entry_value' in provided and line.line_type == 'PENALTY':
                row['adjustment_value'] = source.get('entry_value')
            row.update(imported_remaining_qty=None, historical_invoiced_qty=None,
                       po_type=types[line.po_type_id].name if line.po_type_id in types else None)
        else:
            row = dict(source)
            row['is_cancelled'] = source.get('line_status') == 'Cancelled'
            row['historical_remaining_adjustment'] = 0
            row['po_status'] = source.get('po_status') or parent_statuses.get(source.get('po_number'), 'Active')
            row.setdefault('line_type', 'NORMAL')
            row['line_type'] = row.get('line_type') or 'NORMAL'
            row.update({field: None for field in RELATION_FIELDS})
        # Item is always resolved by canonical NUPCO, not a free-text Item Code.
        if (not line and row.get('line_type') != 'PENALTY') or source.get('nupco_code'):
            row['nupco_code'] = source.get('nupco_code')
            row['item_code'] = source.get('item_code') or (row.get('item_code') if line else None)
            row['item_type'] = source.get('item_type')
            item_rows.append(row)
        elif not line:
            row.update(item_id=None, item_code=None, item_type=None, product_description=row.get('adjustment_description'))
        else:
            row['nupco_code'] = canonical_nupcos.get(line.item_id)
        type_changed = 'po_type' in provided and (source.get('po_type') or '').strip().casefold() != (row.get('po_type') or '').strip().casefold()
        if not line or type_changed:
            row['po_type'] = source.get('po_type')
            type_rows.append(row)
        if (line and type_changed and line.line_type == 'NORMAL'
                and line.item_id is not None and not row.get('po_type')):
            errors_by_row[n].append(_error(n, 'PO Type', source.get('po_type'),
                'An existing product line must retain a valid PO Type. Select an active Master type instead of clearing it.'))
        # Blank assignments retain canonical IDs. Supplied unchanged labels also
        # retain historical inactive assignments, matching manual Edit rules.
        sales_changed = not line or any(field in provided and source.get(field) != getattr(line, field)
                                       for field in ('supervisor', 'med_rep'))
        if sales_changed:
            inputs = {}
            for field, id_field in (('supervisor', 'supervisor_user_id'), ('med_rep', 'salesman_user_id')):
                inputs[field] = source.get(field) if field in provided or not line else usernames.get(getattr(line, id_field)) or getattr(line, field)
            if 'supervisor' in source.get('clear_fields', []) and inputs.get('med_rep'):
                errors_by_row[n].append(_error(n, 'Supervisor', CLEAR_MARKER, 'Clear Med Rep too before clearing its required Supervisor.'))
            row['_sales_inputs'] = inputs
            if line and source.get('patch_version', 1) >= 2:
                row['_sales_keep_ids'] = {field: getattr(line, id_field)
                    for field, id_field in (('supervisor', 'supervisor_user_id'), ('med_rep', 'salesman_user_id'))
                    if field not in provided}
            for field in ('supervisor_user_id', 'salesman_user_id'):
                row.pop(field, None)
            sales_rows.append(row)
        proposed[n] = row
    legacy._resolve_items(item_rows, resolver_errors)
    legacy._resolve_po_types(type_rows, resolver_errors)
    resolve_sales_rows(sales_rows, resolver_errors, legacy.ImportError, lock=lock)
    facility_names = resolve_upload_facility_types(list(proposed.values()), resolver_errors,
        legacy.ImportError, lock=lock)
    for source in rows:
        line = lines.get((source.get('po_number'), source.get('line_number')))
        if line and source.get('patch_version', 1) >= 2:
            row = proposed[source['excel_row']]
            # Names are historical display snapshots, not another implicit
            # patch. Retain them when their canonical assignment did not change.
            for field, id_field in (('supervisor', 'supervisor_user_id'), ('med_rep', 'salesman_user_id')):
                if row.get(id_field) == getattr(line, id_field):
                    row[field] = None if field in source.get('clear_fields', []) and getattr(line, id_field) is None else getattr(line, field)
    if lock:
        item_ids = sorted({r.get('item_id') for r in item_rows if r.get('item_id')} | existing_item_ids)
        if item_ids:
            db.session.execute(select(Item).where(Item.id.in_(item_ids)).order_by(Item.id)
                .with_for_update(read=True).execution_options(populate_existing=True)).scalars().all()
            legacy._resolve_items(item_rows, resolver_errors)
            canonical_nupcos = dict(db.session.execute(select(Item.id, Item.nupco_code)
                .where(Item.id.in_(existing_item_ids))).all()) if existing_item_ids else {}
        _, locked_type_errors = legacy.resolve_upload_types(type_rows, lock=True)
        for row in type_rows:
            if (row.get('po_type') or '').casefold() in locked_type_errors:
                errors_by_row[row['excel_row']].append(_error(row['excel_row'], 'PO Type', row.get('po_type'), 'PO Type changed or became inactive after comparison.'))
    stock_lines = [lines[(s.get('po_number'), s.get('line_number'))] for s in rows
                   if ('stock_availability_qty' in s.get('provided_fields', []) or
                       s.get('patch_version', 1) >= 2 and {'quantity', 'remaining', 'invoiced_qty'} & set(s.get('provided_fields', [])))
                   and (s.get('po_number'), s.get('line_number')) in lines]
    if stock_lines:
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
        attach_stock_availability(stock_lines)
    # Source identities from earlier committed imports fence renamed records.
    pairs = [(s.get('po_number'), s.get('line_number')) for s in rows if s.get('po_number') and s.get('line_number')]
    historical_ids = {}
    if pairs:
        for po, number, canonical_id in db.session.execute(select(Stage.po_number, Stage.line_number, Stage.operations_line_id).distinct()
            .join(Batch, Batch.id == Stage.batch_id).where(Batch.state == 'COMMITTED', Stage.operations_line_id.is_not(None),
                tuple_(Stage.po_number, Stage.line_number).in_(pairs))):
            historical_ids.setdefault((po, number), set()).add(int(canonical_id))
    evaluated = []
    for source in rows:
        n = source['excel_row']; row = proposed[n]
        provided = set(source.get('provided_fields', []))
        key = (source.get('po_number'), source.get('line_number'))
        line = lines.get(key); snap = snapshots.get(int(line.id)) if line else None
        opening = openings.get(int(line.id)) if line else None
        errors = errors_by_row[n] + [e.as_dict() for e in resolver_errors[n]]
        conflict = False
        changes = []
        physical_changes = []
        partial = source.get('patch_version', 1) >= 2
        if source.get('source_record_id') and (line is None or str(line.id) != source['source_record_id']):
            errors.append(_error(n, 'PO / Line identity', source['source_record_id'], 'The optional exported ID belongs to a different or renamed PO Line. Resolve the identity explicitly.'))
            conflict = True
        if key in historical_ids and (line is None or historical_ids[key] != {int(line.id)}):
            errors.append(_error(n, 'PO / Line identity', '', 'This source identity refers to a previously imported line that was renamed or reassigned. Resolve the identity explicitly.'))
            conflict = True
        if line and (not line.is_active or line.item_id != row.get('item_id') or (source.get('line_type') and source['line_type'] != line.line_type)):
            errors.append(_error(n, 'PO / Line identity', '', 'Existing PO Line is inactive or its Item / Line Type conflicts with this workbook. An ordinary Excel update cannot reassign its identity.'))
            conflict = True
        if line and 'po_status' in provided and row.get('po_status') == 'Inactive' and line.order.po_status != 'Inactive':
            if line.operations_order_id not in status_preflights:
                status_preflights[line.operations_order_id] = preview_transition(line.order, 'Inactive')
            blocked = status_preflights[line.operations_order_id]['blockers']
            if blocked:
                details = '; '.join(f"{b['kind']} {b['reference']} / Line {b['line']}: {b['quantity']}" for b in blocked[:10])
                errors.append(_error(n, 'PO Status', 'Inactive',
                    f'Cannot Inactivate PO {source.get("po_number")}. Active commitments exist: {details}. Cancel or release these records first.'))
        if partial and line and source.get('nupco_code') and line.item_id is not None and row.get('item_id') != line.item_id:
            errors.append(_error(n, 'NUPCO Code', source.get('nupco_code'),
                'NUPCO CODE MISMATCH — REVIEW REQUIRED. The supplied NUPCO does not match the Item linked to this canonical PO/Line. Item identity cannot be changed by this import.'))
            conflict = True
        try:
            doe_plan = plan_target(source, doe_entries.get(int(line.id), []) if line else [], permissions=doe_permissions)
            if doe_plan:
                row['_doe_plan'] = doe_plan
                row.update(doe_qty=doe_plan['quantity'], doe_unit_price_difference=doe_plan['unit_price_difference'], doe_value=doe_plan['value'])
            if not line:
                if partial:
                    missing = []
                    if source.get('quantity') is None:
                        missing.append('QUANTITY')
                    if row.get('line_type') != 'PENALTY' and source.get('vat_rate') is None:
                        missing.append('VAT %')
                    if missing:
                        raise OpeningValidationError('NEW LINE / NOT FOUND: this PO/Line does not exist. New-line creation requires ' + ', '.join(missing) + '; a partial update cannot guess these values.')
                amounts = _new_amounts(row)
                derived = {field: source.get(field) for field in legacy.DERIVED_INPUT_KEYS if field not in {'remaining', 'delivered', 'invoiced_qty', 'doe_qty'}}
                validation = []
                legacy._validate_derived_values(row, derived, n, validation)
                errors.extend(e.as_dict() for e in validation)
                row['product_description'] = amounts.adjustment_description if amounts.line_type == 'PENALTY' and not row.get('item_id') else row.get('product_description')
                for field in ('item_code', 'product_description'):
                    if source.get(field) is not None and source[field] != row.get(field):
                        errors.append(_error(n, LABELS[field], source[field], 'Value conflicts with the canonical Item Master. Leave it blank to derive it.'))
                if source.get('stock_availability_qty') is not None or source.get('update_date') is not None:
                    errors.append(_error(n, 'System fields', '', 'Stock Availability and Update Date cannot be supplied for a new PO line.'))
                validate_target(doe_plan, line=None, proposed=row, snapshot=None, context={})
            else:
                if line.line_type == 'NORMAL' and source.get('adjustment_description') not in (None, ''):
                    raise OpeningValidationError('Penalty Description for a normal Sales PO line must be recorded through Add Penalty. Excel cannot overwrite its audited penalty history.')
                if source.get('delivered') is not None and source['delivered']!=int(line.delivered or 0):
                    raise OpeningValidationError('Delivered is read-only history. Use INVOICED QTY in the current template for historical fulfilment corrections.')
                if {'quantity','invoiced_qty','remaining'} & provided:
                    plan=plan_correction(line,source,actor=actor,context=proposed_context(correction_contexts[int(line.id)],doe_plan),cancelled=row['is_cancelled'])
                    if doe_plan:
                        from dataclasses import replace
                        plan = replace(plan, old_remaining=snap.remaining_qty)
                    row.update(_quantity_correction=plan.as_dict(),invoiced_qty=plan.invoiced,
                        historical_remaining_adjustment=plan.adjustment,opening_invoiced_overlap_qty=plan.overlap)
                    row['_remaining_message']='Explicit Remaining override' if plan.explicit_remaining else 'Remaining Automatically Recalculated'
                if row['is_cancelled'] != line.is_cancelled:
                    from SIERRA_HEALTHCARE.app.modules.operations.line_cancellation import validate_line_cancellation
                    validate_line_cancellation(line, row['is_cancelled'], actor_id=actor.id, actor=actor, snapshot=snap)
                provided = set(source.get('provided_fields', []))
                pricing_changed = any(row.get(field) != getattr(line, field) for field in ('price_wo_vat', 'vat_rate'))
                if pricing_changed or (row.get('quantity') != line.quantity and row.get('vat_rate') is not None) or line.line_type == 'PENALTY' or 'entry_value' in provided or 'vat_amount' in provided:
                    amounts = validate_entry(kind=line.line_type, qty=row.get('quantity'), remaining=None,
                        unit_price=row.get('price_wo_vat'), vat_rate=row.get('vat_rate'),
                        value=row.get('adjustment_value') if line.line_type == 'PENALTY' else source.get('entry_value'),
                        vat_amount=source.get('vat_amount'), description=row.get('adjustment_description'))
                    if partial:
                        if pricing_changed:
                            row['price_w_vat'] = amounts.unit_price_with_vat
                    else:
                        row.update(price_wo_vat=amounts.unit_price, price_w_vat=amounts.unit_price_with_vat,
                            vat_rate=amounts.vat_rate, adjustment_value=amounts.adjustment_value,
                            adjustment_description=amounts.adjustment_description)
                validate_target(doe_plan, line=line, proposed=row, snapshot=snap, context=correction_contexts[int(line.id)])
                _compare_read_only(source, row, line, snap, opening, errors)
                allowed_fields = _patch_physical_fields(source, line) if partial else EDITABLE_FIELDS - {'supervisor', 'med_rep'}
                for field in sorted(allowed_fields):
                    old, new = (snap.invoiced_qty if field=='invoiced_qty' else getattr(line, field)), row.get(field)
                    if old == new:
                        continue
                    if field == 'po_type_id':
                        old_label = types[old].name if old in types else None
                        changes.append(_change(field, old, new, old_label=old_label, new_label=row.get('po_type')))
                    elif field == 'facility_type_id':
                        old_label = facility_names[old].name if old in facility_names else None
                        new_label = facility_names[new].name if new in facility_names else None
                        changes.append(_change(field, old, new, old_label=old_label, new_label=new_label))
                    elif field in {'supervisor_user_id', 'salesman_user_id'}:
                        display_field = 'supervisor' if field == 'supervisor_user_id' else 'med_rep'
                        old_label, new_label = getattr(line, display_field), row.get(display_field)
                        if partial and old != new and old_label is not None and old_label == new_label:
                            # Two real accounts can share a display name. The
                            # accepted unique username must not yield an opaque
                            # same-text before/after authorization decision.
                            old_label = f'{old_label} (User ID {old})'
                            new_label = f'{new_label} (User ID {new})'
                        changes.append(_change(field, old, new, old_label=old_label, new_label=new_label))
                    elif field == 'is_cancelled':
                        changes.append(_change(field, old, new, old_label='Cancelled' if old else 'Active', new_label='Cancelled' if new else 'Active'))
                    else:
                        changes.append(_change(field, old, new))
                if 'po_status' in provided and row['po_status'] != line.order.po_status:
                    # PO Status is a HEADER field. Audit its proposal on the
                    # selected upload row; the commit service updates only the
                    # parent, once, after rechecking *all* PO lines.
                    changes.append(_change('po_status', line.order.po_status, row['po_status']))
                if doe_plan and doe_plan['changed']:
                    for field, old_key, new_key in (
                        ('doe_qty', 'old_quantity', 'quantity'),
                        ('doe_unit_price_difference', 'old_unit_price_difference', 'unit_price_difference'),
                        ('doe_value', 'old_value', 'value')):
                        old, new = doe_plan[old_key], doe_plan[new_key]
                        if old != new:
                            change = _change(field, old, new)
                            change['change_type'] = 'DOE_CORRECTION' if doe_plan['requires_reason'] else 'DOE_RECORDED'
                            changes.append(change)
                physical_changes = list(changes)
                if partial and physical_changes:
                    from .smart_columns import official_labels
                    labels = official_labels()
                    field_inputs = {'facility_type_id': 'facility_type', 'po_type_id': 'po_type', 'supervisor_user_id': 'supervisor',
                                    'salesman_user_id': 'med_rep', 'adjustment_value': 'entry_value'}
                    for change in changes:
                        field = change['field_name']
                        change['column_label'] = labels.get(field_inputs.get(field, field), change['column_label'])
                        if field == 'quantity' and source.get('remaining') is not None and 'quantity' not in provided:
                            change.update(column_label='QUANTITY (derived adjustment)', change_type='DERIVED_ADJUSTMENT')
                    changes.extend(_patch_effects(source, row, line, snap))
        except (ValueError, TypeError, ArithmeticError) as exc:
            errors.append(_error(n, 'Business validation', '', str(exc)))
            if isinstance(exc, PatchConflict):
                conflict = True
        has_changes = bool(physical_changes if partial else changes)
        expected_hash = _record_hash(line, source.get('po_number'), snap, opening, parents.get(source.get('po_number')))
        if line:
            from SIERRA_HEALTHCARE.app.modules.operations.quantity_corrections import context_version
            expected_hash=digest([expected_hash,context_version(line,correction_contexts[int(line.id)])])
        row['line_status'] = 'Cancelled' if row.get('is_cancelled') else 'Active'
        proposal = {field: row.get(field) for field in LINE_FIELDS | CORRECTION_FIELDS}
        proposal['po_status'] = row.get('po_status')
        proposal['quantity_correction']=row.get('_quantity_correction')
        proposal['doe_plan']=row.get('_doe_plan')
        proposal.update(imported_remaining_qty=row.get('imported_remaining_qty'), historical_invoiced_qty=row.get('historical_invoiced_qty'), changes=changes)
        proposal_hash = digest(proposal)
        if expected is not None and lock:
            old = expected[n]
            if (old.expected_record_hash != expected_hash or old.proposal_hash != proposal_hash
                    or old.operations_line_id != (line.id if line else None)):
                raise StaleComparison(f'Excel row {n}: the PO line, commitments, or canonical master data changed after comparison. Compare again to review current old/new values.')
        row['_review'] = dict(old_invoiced=snap.invoiced_qty if snap else 0, new_invoiced=row.get('invoiced_qty',snap.invoiced_qty if snap else 0), doe_qty=snap.doe_qty if snap else 0, quantity_correction=row.get('_quantity_correction'), ordered_qty=line.quantity if line else row.get('quantity'),
            doe=public_plan(row.get('_doe_plan')),
            proposed_ordered_qty=row.get('quantity'), ordered_changed=line is None or line.quantity!=row.get('quantity'),
            old_delivered=int(line.delivered or 0) if line else 0, new_delivered=int(row.get('delivered') or 0),
            old_remaining=snap.historical_remaining_qty if snap else 0,
            new_remaining=_proposed_remaining(row, snap, historical=True) if snap else row.get('remaining'),
            operational_remaining=_proposed_remaining(row, snap) if snap else (0 if row.get('is_cancelled') else row.get('remaining')),
            active_booked=snap.booked_qty if snap else 0, active_held=snap.on_hold_qty if snap else 0,
            old_line_status=('Cancelled' if line.is_cancelled else 'Active') if line else None,
            new_line_status='Cancelled' if row.get('is_cancelled') else 'Active',
            current_po_status=line.order.po_status if line else parent_statuses.get(source.get('po_number')), proposed_po_status=row.get('po_status'),
            remaining_message=row.get('_remaining_message'))
        stage = dict(batch_id=batch.id, excel_row=n, po_number=source.get('po_number'), line_number=source.get('line_number'),
            nupco_code=row.get('nupco_code'), item_name=row.get('product_description'),
            operations_order_id=line.operations_order_id if line else parents.get(source.get('po_number')), operations_line_id=line.id if line else None,
            po_qty=row.get('quantity'), imported_remaining_qty=row.get('imported_remaining_qty'),
            historical_invoiced_qty=row.get('historical_invoiced_qty'), existing_effective_qty=snap.invoiced_qty if snap else 0,
            current_remaining_qty=snap.remaining_qty if snap else int(row.get('quantity') or 0) - int(row.get('opening_delivered_qty') or 0),
            projected_remaining_qty=_proposed_remaining(row, snap) if snap else row.get('remaining'),
            projected_effective_qty=row.get('invoiced_qty',snap.invoiced_qty) if snap else row.get('historical_invoiced_qty') or 0,
            booked_qty=snap.booked_qty if snap else 0, on_hold_qty=snap.on_hold_qty if snap else 0,
            status='CONFLICT' if conflict else 'INVALID' if errors else 'VALID' if not line or has_changes else 'UNCHANGED',
            action='NEW_LINE' if not line else 'UPDATE_LINE' if has_changes else 'UNCHANGED',
            fingerprint=source.get('_fingerprint') or _fingerprint(source), expected_record_hash=expected_hash, proposal_hash=proposal_hash,
            payload=_clean_json({**{k: v for k, v in row.items() if k not in RELATION_FIELDS}, '_parse_errors': source.get('_parse_errors', [])}),
            errors=errors, **{field: row.get(field) for field in RELATION_FIELDS})
        stage['_changes'] = changes
        evaluated.append(stage)
    return evaluated


def save_changes(records, stage_rows, *, batch):
    ids = [row.id for row in stage_rows]
    if ids:
        db.session.execute(delete(Change).where(Change.stage_row_id.in_(ids), Change.applied_at.is_(None)))
    changes = []
    for record, original in zip(records, stage_rows):
        for change in record.pop('_changes', []):
            changes.append(dict(**change, batch_id=batch.id, stage_row_id=original.id,
                operations_order_id=record['operations_order_id'], operations_line_id=record['operations_line_id']))
    for group in chunks_iter(changes):
        db.session.execute(insert(Change), group)


def mark_duplicates(batch_id):
    # Evaluate the batch's duplicate groups once before updating their rows.
    # Inlining this aggregate can repeat it for each row after a large upload.
    db.session.execute(text('''WITH duplicated AS MATERIALIZED (
      SELECT po_number,line_number,array_to_string((array_agg(excel_row ORDER BY excel_row))[1:20], ', ') rows
      FROM operations_opening_import_rows WHERE batch_id=:batch AND po_number IS NOT NULL AND line_number IS NOT NULL
      GROUP BY po_number,line_number HAVING count(*)>1)
      UPDATE operations_opening_import_rows s SET status='CONFLICT',
        errors=coalesce(s.errors,'[]'::jsonb) || jsonb_build_array(jsonb_build_object(
          'row',s.excel_row,'column','PO Number + PO Line','value',s.po_number || ' / ' || s.line_number,
          'reason','Duplicate uploaded PO/Line identity at Excel rows ' || d.rows || '. Every duplicate must be corrected before confirmation.'))
      FROM duplicated d WHERE s.batch_id=:batch AND s.po_number=d.po_number AND s.line_number=d.line_number'''), {'batch': batch_id})


def mark_po_status_conflicts(batch_id):
    """Detect contradictory PO-level statuses even across paginated XLSX chunks."""
    db.session.execute(text("""WITH conflicted AS (
      SELECT po_number, string_agg(DISTINCT lower(btrim(input_snapshot->>'po_status')), ', ') AS choices
      FROM operations_opening_import_rows
      WHERE batch_id=:batch AND input_snapshot->'provided_fields' ? 'po_status'
        AND input_snapshot->>'po_status' IS NOT NULL
      GROUP BY po_number
      HAVING count(DISTINCT lower(btrim(input_snapshot->>'po_status'))) > 1)
      UPDATE operations_opening_import_rows r SET status='CONFLICT',
        errors=coalesce(r.errors, '[]'::jsonb) || jsonb_build_array(jsonb_build_object(
          'row',r.excel_row,'column','PO Status','value',r.input_snapshot->>'po_status',
          'reason','PO-level conflict: different Active/Inactive values were supplied for '
                     || r.po_number || '. Resolve these rows before Apply.'))
      FROM conflicted c WHERE r.batch_id=:batch AND r.po_number=c.po_number
        AND r.input_snapshot->'provided_fields' ? 'po_status'"""), {'batch': batch_id})


def smart_summary(batch_id):
    s = Stage
    row = db.session.execute(select(func.count(s.id).label('total_rows'),
        func.count(s.id).filter(s.operations_line_id.is_not(None)).label('existing_lines'),
        func.count(s.id).filter(s.action == 'UPDATE_LINE').label('changed_lines'),
        func.count(s.id).filter(s.action == 'NEW_LINE').label('new_lines'),
        func.count(s.id).filter(s.status == 'UNCHANGED').label('unchanged_lines'),
        func.count(s.id).filter(s.status == 'INVALID').label('invalid_rows'),
        func.count(s.id).filter(s.status == 'CONFLICT').label('conflict_rows'),
        func.count(s.id).filter(s.status == 'VALID', s.payload['_doe_plan']['requires_reason'].as_boolean().is_(True)).label('doe_correction_requires_reason'),
        func.count(s.id).filter(s.status == 'VALID', s.payload['_doe_plan']['changed'].as_boolean().is_(True)).label('doe_changed_lines'),
        func.count(s.id).filter(s.status == 'VALID', s.item_id.is_not(None),
            s.payload['line_type'].as_string() == 'NORMAL', select(Change.id).where(
            Change.stage_row_id == s.id, Change.field_name == 'po_type_id').exists()).label('classification_changed_lines'),
        func.count(s.id).filter(s.status.in_(['VALID', 'UNCHANGED'])).label('valid_rows'))
        .where(s.batch_id == batch_id)).mappings().one()
    return {key: int(value or 0) for key, value in row.items()}


def public_status(row):
    return 'CHANGED' if row.status == 'VALID' and row.action == 'UPDATE_LINE' else 'NEW' if row.status == 'VALID' and row.action == 'NEW_LINE' else row.status


def public_changes(change_rows):
    return [dict(field=c.field_name, label=c.column_label, old_value=c.old_value,
                 new_value=c.new_value, value_type=c.value_type, change_type=c.change_type) for c in change_rows if c.field_name not in {'historical_remaining_adjustment','opening_invoiced_overlap_qty'}]


def new_line_values(row):
    payload = row.payload or {}
    fields = list(dict.fromkeys(['item_code', 'product_description', 'doe_qty', 'doe_unit_price_difference', 'doe_value'] +
                               [c.key for c in legacy.operations_template_columns()]))
    result = []
    for field in fields:
        value = row.po_qty if field == 'quantity' else row.imported_remaining_qty if field == 'remaining' else payload.get(field)
        if value is not None:
            result.append(dict(field=field, label=LABELS.get(field, field), old_value=None,
                new_value=display_value(value), value_type=_value_type(field), change_type='NEW_LINE'))
    return result
