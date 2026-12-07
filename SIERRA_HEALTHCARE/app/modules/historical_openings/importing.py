"""Bounded XLSX -> PostgreSQL staging -> paginated preview -> atomic apply.

Only staging is written by validation. Business records are written by one final
transaction, with locked current-state revalidation. No process-local cache,
SQLite, workbook formula, or client-supplied derived total is authoritative.
"""
from __future__ import annotations
import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import validate_entry, money, line_type, blank
from itertools import islice
from openpyxl import load_workbook
from sqlalchemy import select, func, insert, update, tuple_, text, values, column, cast
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference, reserve_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.upload_contracts import checked_xlsx, MAX_XLSX_COLUMNS
from SIERRA_HEALTHCARE.app.modules.operations import importing as legacy
from SIERRA_HEALTHCARE.app.modules.operations.columns import OPERATIONS_COLUMNS
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.upload_sales import resolve_sales_rows
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import actual_invoiced_qty_subquery
from .models import OpeningImportBatch as Batch, OpeningImportRow as Stage, HistoricalOpening, OpeningInvoiceMatch, OpeningImportInvoiceSelection as Selection
from .rules import (OpeningValidationError, historical_quantity, quantity, project_opening,
                    MAX_IMPORT_ROWS, MAX_IMPORT_BYTES, CHUNK_SIZE, EXISTING_MODES)
from .services import opening_states, require_admin, require_reason
from .observability import measured
from .import_classifications import normalize_excel_delivery_mode, resolve_upload_facility_types

# Canonical line fields; no historical quantity is copied into workflow counters.
LINE_FIELDS = frozenset({
    'line_number','item_id','item_code','product_description','item_type','area','type','po_type_id',
    'hospital','delivery_location','schedule_date','price_wo_vat','vat_rate','price_w_vat','quantity','moh_code',
    'hospital_code','hospital_internal_po','facility_name','facility_type_id','delivery_mode','tender','remarks','supervisor','med_rep',
    'supervisor_user_id','salesman_user_id','line_type','adjustment_value','adjustment_description',
})
RELATION_FIELDS = ('item_id','po_type_id','supervisor_user_id','salesman_user_id')


def chunks_iter(iterable, size=CHUNK_SIZE):
    iterator = iter(iterable)
    while chunk := list(islice(iterator, size)):
        yield chunk


def _json_value(value):
    if isinstance(value, (Decimal, date, datetime)):
        return str(value)
    raise TypeError(type(value).__name__)


def _clean_json(value):
    return json.loads(json.dumps(value, default=_json_value, sort_keys=True))


def _fingerprint(source):
    snapshot = {k: v for k, v in source.items() if k != 'excel_row' and not k.startswith('_')}
    return hashlib.sha256(json.dumps(snapshot, default=_json_value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _error(row, field, value, reason):
    return {'row': int(row), 'column': str(field), 'value': str(value if value is not None else '')[:240], 'reason': str(reason)}


def parse_cells(cells, mapping, excel_row):
    """Shared exact entry rules; no old new-line Remaining guard is invoked."""
    def cell_for(key):
        index = mapping.get(key)
        return cells[index] if index is not None and index < len(cells) else None
    parsed = {'excel_row': excel_row, '_input_fields': sorted(mapping)}
    errors = []
    kind_cell = cell_for('line_type')
    try:
        if kind_cell is not None and getattr(kind_cell, 'data_type', '') == 'f':
            raise OpeningValidationError('LINE TYPE must be a literal value.')
        parsed['line_type'] = line_type(kind_cell.value if kind_cell else None)
    except ValueError as exc:
        parsed['line_type'] = 'NORMAL'
        errors.append(_error(excel_row, 'LINE TYPE', '', str(exc)))
    for column in OPERATIONS_COLUMNS:
        key, label = column.key, column.label
        if key == 'line_type':
            continue
        cell = cell_for(key)
        if key == 'update_date' or cell is None:
            parsed[key] = None
            continue
        try:
            if getattr(cell, 'data_type', '') == 'f':
                raise OpeningValidationError(f'{label} must be a literal value, not an Excel formula.')
            if key == 'delivery_mode':
                value = normalize_excel_delivery_mode(cell.value)
            elif key == 'facility_type':
                value = (' '.join(str(cell.value).split()) or None) if cell.value is not None else None
                if value is not None and len(value) > 120:
                    raise OpeningValidationError('Facility Type must be 120 characters or fewer.')
            elif key == 'nupco_code':
                value = None if parsed['line_type'] == 'PENALTY' and blank(cell.value) else legacy.nupco_identifier(cell)
            elif key in legacy.CODE_KEYS:
                value = legacy._text_with_limit(cell, label, legacy.TEXT_LENGTHS.get(key), identifier=True)
            elif key in legacy.QUANTITY_KEYS or key == 'invoiced_qty':
                value = quantity(cell.value, 'Remaining Quantity' if key == 'remaining' else label,
                                 optional=True, signed=key == 'remaining')
            elif key in legacy.PRICE_KEYS or key in legacy.TOTAL_KEYS:
                value = money(cell.value, label, signed=True)
            elif key == 'vat_rate':
                value = legacy._vat_from_cell(cell)
            elif key in legacy.DATE_KEYS:
                value = legacy._date_from_cell(cell, label)
            else:
                value = legacy._text_with_limit(cell, label, legacy.TEXT_LENGTHS.get(key, 4000))
            parsed[key] = value
        except ValueError as exc:
            parsed[key] = None
            errors.append(_error(excel_row, label, cell.value, str(exc)))
    for key, label in (('entry_value','VALUE'),('vat_amount','VAT AMOUNT'),('adjustment_description','PENALTY DESCRIPTION')):
        cell = cell_for(key)
        try:
            if cell is not None and getattr(cell, 'data_type', '') == 'f':
                raise OpeningValidationError(f'{label} must be a literal value.')
            raw = cell.value if cell is not None else None
            parsed[key] = str(raw).strip() if key == 'adjustment_description' and raw is not None else money(raw, label, signed=True) if key != 'adjustment_description' else None
        except ValueError as exc:
            parsed[key] = None
            errors.append(_error(excel_row, label, '', str(exc)))
    for key, label in (('po_number','PO Number'),('line_number','PO Line Number')):
        if not parsed.get(key):
            errors.append(_error(excel_row, label, '', f'{label} is required.'))
    delivered_input = parsed.get('delivered')
    # Delivered is a new-line opening balance, NOT an invoice or physical stock movement.
    # If the uploaded workbook also supplies Remaining, it may only corroborate
    # Quantity - Delivered; otherwise two independent fulfilment sources conflict.
    if delivered_input is not None:
        qty = parsed.get('quantity')
        if qty is not None and delivered_input > qty:
            errors.append(_error(excel_row, 'Delivered', delivered_input, 'Delivered Quantity cannot exceed ordered QTY.'))
        if qty is not None and parsed.get('remaining') is not None and parsed['remaining'] != qty - delivered_input:
            errors.append(_error(excel_row, 'REMAINING QTY', parsed['remaining'],
                'REMAINING QTY is calculated as ordered QTY minus Delivered; leave it blank or enter that exact result.'))
    parsed['_delivered_provided'] = delivered_input is not None
    parsed['opening_delivered_qty'] = delivered_input or 0
    derived = {key: parsed.get(key) for key in legacy.DERIVED_INPUT_KEYS if key not in {'remaining', 'delivered'}}
    parsed['imported_remaining_qty'] = None if delivered_input is not None else parsed.get('remaining')
    parsed['historical_invoiced_qty'] = None
    try:
        values = validate_entry(kind=parsed['line_type'], qty=parsed.get('quantity'),
            remaining=parsed.get('imported_remaining_qty'), unit_price=parsed.get('price_wo_vat'),
            vat_rate=parsed.get('vat_rate'), value=parsed.get('entry_value'),
            vat_amount=parsed.get('vat_amount'), description=parsed.get('adjustment_description'))
        parsed.update(quantity=values.quantity, historical_invoiced_qty=values.historical_invoiced,
            vat_rate=values.vat_rate, price_wo_vat=values.unit_price, price_w_vat=values.unit_price_with_vat,
            adjustment_value=values.adjustment_value, adjustment_description=values.adjustment_description,
            entry_indicator=values.indicator, entry_value=values.value, vat_amount=values.vat_amount)
        old_errors = []
        legacy._validate_derived_values(parsed, derived, excel_row, old_errors)
        errors.extend(e.as_dict() for e in old_errors)
    except ValueError as exc:
        errors.append(_error(excel_row, 'Entry validation', '', str(exc)))
    for key in legacy.TOTAL_KEYS:
        parsed.pop(key, None)
    opening = int(parsed.get('opening_delivered_qty') or 0)
    parsed.update(on_hold=0, booked=0, delivered=opening,
                  remaining=(int(parsed['quantity']) - opening) if parsed.get('quantity') is not None else None)
    return parsed, errors


def iter_workbook(data, *, trace=None):
    from .xlsx_stream import checked_source
    source = checked_source(data)
    if trace:
        trace('FILE_CONTAINER_VALIDATED')
    wb = load_workbook(source, read_only=True, data_only=False, keep_links=False)
    try:
        ws = wb.active
        if (ws.max_column or 0) > MAX_XLSX_COLUMNS or (ws.max_row or 0) > MAX_IMPORT_ROWS + 12:
            raise OpeningValidationError('Sales Orders upload supports at most 100,000 rows and 64 columns.')
        header_row, mapping, errors = legacy._header_mapping(ws)
        if errors:
            raise OpeningValidationError('; '.join(e.reason for e in errors))
        if trace:
            trace('HEADERS_VALIDATED')
        count = 0
        for excel_row, cells in enumerate(ws.iter_rows(min_row=header_row+1, max_col=MAX_XLSX_COLUMNS), header_row+1):
            if all((cells[index].value if index < len(cells) else None) in (None, '') for index in mapping.values()):
                continue
            if header_row > 1 and str(cells[mapping['po_number']].value or '').strip().upper() == 'TOTAL' and cells[mapping['line_number']].value in (None,''):
                continue
            count += 1
            if count > MAX_IMPORT_ROWS:
                raise OpeningValidationError('Sales Orders upload supports at most 100,000 data rows.')
            yield parse_cells(cells, mapping, excel_row)
        if not count:
            raise OpeningValidationError('No Sales Orders data rows were found.')
        if trace:
            trace('FILE_PARSED', rows=count)
    finally:
        wb.close()


def _resolve(rows, *, lock=False):
    errors = {r['excel_row']: [] for r in rows}
    # Item and PO Type lookup helpers already batch values, never one query/row.
    item_rows = [r for r in rows if r.get('line_type') != 'PENALTY' or r.get('nupco_code')]
    with measured('NUPCO_RESOLVED', rows=len(rows)):
        legacy._resolve_items(item_rows, errors)
    for row in rows:
        if row.get('line_type') == 'PENALTY' and not row.get('nupco_code'):
            row.update(item_id=None, item_code=None, item_type=None, product_description=row.get('adjustment_description'))
    with measured('PO_TYPES_RESOLVED', rows=len(rows)):
        legacy._resolve_po_types(rows, errors)
    with measured('FACILITY_TYPES_RESOLVED', rows=len(rows)):
        resolve_upload_facility_types(rows, errors, legacy.ImportError, lock=lock)
    with measured('SALES_PROFILES_RESOLVED', rows=len(rows)):
        resolve_sales_rows(rows, errors, legacy.ImportError, lock=lock)
    if lock:
        # Protect item eligibility through the commit; all canonical PO lines
        # have already been locked, matching the Invoice write lock order.
        ids = sorted({r['item_id'] for r in rows if r.get('item_id')})
        if ids:
            list(db.session.execute(select(Item.id).where(Item.id.in_(ids)).order_by(Item.id)
                .with_for_update(read=True, of=Item)).scalars())
            # Re-resolve from fresh identity-map state after lock acquisition.
            db.session.execute(select(Item).where(Item.id.in_(ids)).execution_options(populate_existing=True)).scalars().all()
            legacy._resolve_items(item_rows, errors)
        _, type_errors = legacy.resolve_upload_types(rows, lock=True)
        for row in rows:
            key = str(row.get('po_type') or '').lower()
            if key in type_errors:
                errors[row['excel_row']].append(legacy.ImportError(row['excel_row'], 'PO Type', row.get('po_type') or '', type_errors[key]))
    return {n: [e.as_dict() for e in values] for n, values in errors.items()}


def _existing_context(rows, *, parent_ids=None):
    pairs = sorted({(r['po_number'], r['line_number']) for r in rows if r.get('po_number') and r.get('line_number')})
    lines = {}
    if pairs:
        # Resolve parents once, then probe the actual composite unique line
        # index. A tuple comparison spanning two joined tables can become an
        # OR/filter scan of 200k+ lines when a whole chunk contains new keys.
        if parent_ids is None:
            parent_ids = dict(db.session.execute(select(OperationsOrder.external_po_number, OperationsOrder.id)
                .where(OperationsOrder.external_po_number.in_(sorted({po for po, _ in pairs})))).all())
        canonical_pairs = [(parent_ids[po], number) for po, number in pairs if po in parent_ids]
        po_by_id = {int(value): key for key, value in parent_ids.items()}
        if canonical_pairs:
            result = db.session.execute(select(OperationsOrderLine)
                # The comparison hashes and validates each parent status.
                # Load that scalar relationship with the bounded line batch.
                .options(joinedload(OperationsOrderLine.order))
                .where(tuple_(OperationsOrderLine.operations_order_id, OperationsOrderLine.line_number).in_(canonical_pairs))
                .execution_options(populate_existing=True)).scalars()
            lines = {(str(po_by_id[int(line.operations_order_id)]), str(line.line_number)): line for line in result}
    ids = [line.id for line in lines.values()]
    snapshots = tracking_quantity_snapshots_by_line_ids(ids)
    openings = opening_states(ids)
    actual = {}
    if ids:
        sq = actual_invoiced_qty_subquery('opening_import_actual', line_ids=ids)
        actual = {int(i): int(q) for i, q in db.session.execute(select(sq.c.operations_order_line_id, sq.c.invoiced_qty))}
    return lines, snapshots, openings, actual


def _metadata_conflicts(row, line):
    # Existing orders are never overwritten by a reupload. Explicit supplied
    # business values must agree; blank optional fields are not an edit command.
    aliases = {'facility_type': 'facility_type_id', 'po_type': 'po_type_id', 'supervisor': 'supervisor_user_id', 'med_rep': 'salesman_user_id', 'entry_value':'adjustment_value'}
    ignored = {'po_number','line_number','nupco_code','item_code','product_description','item_type','remaining'} | set(legacy.DERIVED_INPUT_KEYS)
    conflicts = []
    for key in row.get('_input_fields', []):
        if key in ignored or key == 'quantity' or (key == 'entry_value' and row.get('line_type') != 'PENALTY'):
            continue
        field = aliases.get(key, key)
        if field not in LINE_FIELDS:
            continue
        value = row.get(field)
        old_value = (getattr(line, field) or 'NORMAL') if field == 'line_type' else getattr(line, field)
        if value is not None and value != old_value:
            conflicts.append(f'{key} differs from the existing Sales Orders line; import never overwrites existing business details.')
    return conflicts


def _evaluate_chunk(rows_with_errors, batch, *, lock=False, expected=None, locked_line_ids=None):
    rows = [r for r, errors in rows_with_errors]
    resolved_errors = _resolve(rows, lock=lock)
    with measured('PO_LINES_AND_EFFECTIVE_INVOICES_RESOLVED', rows=len(rows)):
        lines, snapshots, openings, actual = _existing_context(rows)
    if lock and locked_line_ids is not None and any(int(line.id) not in locked_line_ids for line in lines.values()):
        raise OpeningValidationError('A canonical PO Line was created after the locking snapshot. Revalidate and retry; nothing was imported.')
    selected = {}
    stage_ids = [v['id'] for v in (expected or {}).values() if v.get('id')]
    if stage_ids:
        selections = db.session.execute(select(Selection.stage_row_id, Selection.matched_qty,
            InvoiceLine.operations_order_line_id, InvoiceLine.effective_qty, Invoice.status)
            .join(InvoiceLine, InvoiceLine.id == Selection.invoice_line_id)
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(Selection.stage_row_id.in_(stage_ids)))
        for stage_id, matched, line_id, invoice_qty, status in selections:
            selected.setdefault(stage_id, []).append((matched, line_id, invoice_qty, status))
    # A renamed PO/Line must not make an old workbook create a duplicate opening.
    pairs = [(r.get('po_number'),r.get('line_number')) for r in rows if r.get('po_number') and r.get('line_number')]
    original_keys = {}
    if pairs:
        for po, number, line_id in db.session.execute(select(Stage.po_number, Stage.line_number, HistoricalOpening.operations_line_id)
            .join(HistoricalOpening, HistoricalOpening.import_row_id == Stage.id)
            .where(tuple_(Stage.po_number, Stage.line_number).in_(pairs))):
            original_keys[(po, number)] = int(line_id)
    evaluated = []
    for source, parse_errors in rows_with_errors:
        n = source['excel_row']
        errors = list(parse_errors) + resolved_errors.get(n, [])
        line = lines.get((source.get('po_number'), source.get('line_number')))
        state = openings.get(int(line.id)) if line else None
        snap = snapshots.get(int(line.id)) if line else None
        if expected is not None:
            old = expected[n]
            if old.get('check_identity', True) and old.get('operations_line_id') is not None and (line is None or int(line.id) != int(old['operations_line_id'])):
                errors.append(_error(n, 'PO / Line identity', '', 'The canonical PO Line identity changed since preview. Correct the source workbook; it cannot create a replacement line.'))
            for field in RELATION_FIELDS:
                if old.get('check_identity', True) and old.get(field) != source.get(field):
                    errors.append(_error(n, field, source.get(field), 'Canonical identity changed since preview. Validate again.'))
        original_id = original_keys.get((source.get('po_number'), source.get('line_number')))
        if original_id and (line is None or int(line.id) != original_id):
            errors.append(_error(n, 'PO / Line', '', 'This source identity already has an opening on a renamed/reassigned canonical line. Admin review is required; no duplicate line will be created.'))
        if line:
            if source.get('_delivered_provided') and int(source.get('opening_delivered_qty') or 0) != int(line.delivered or 0):
                errors.append(_error(n, 'Delivered', source.get('opening_delivered_qty'),
                    'Existing Delivered Quantity is read-only. Edit only new PO lines with opening delivery history; use established Warehouse delivery workflows for existing lines.'))
            if not line.is_active or line.item_id != source.get('item_id') or line.quantity != source.get('quantity') or (line.line_type or 'NORMAL') != source.get('line_type', 'NORMAL'):
                errors.append(_error(n, 'PO / Line', '', 'Existing PO Line is inactive or its Item / PO Quantity differs. Use the authorized edit/correction workflow.'))
            for message in _metadata_conflicts(source, line):
                errors.append(_error(n, 'Existing line', '', message))
        stage = dict(batch_id=batch.id, excel_row=n, po_number=source.get('po_number'), line_number=source.get('line_number'),
            nupco_code=source.get('nupco_code'), item_name=source.get('product_description'),
            operations_line_id=line.id if line else None, po_qty=source.get('quantity'),
            imported_remaining_qty=source.get('imported_remaining_qty'), historical_invoiced_qty=source.get('historical_invoiced_qty'),
            existing_effective_qty=snap.invoiced_qty if snap else 0,
            current_remaining_qty=snap.remaining_qty if snap else int(source.get('quantity') or 0) - int(source.get('opening_delivered_qty') or 0),
            booked_qty=snap.booked_qty if snap else 0, on_hold_qty=snap.on_hold_qty if snap else 0,
            projected_effective_qty=None, projected_remaining_qty=None,
            status='VALID', action='NEW_LINE' if not line else 'UNCHANGED',
            fingerprint=source.get('_fingerprint') or _fingerprint(source),
            **{field:source.get(field) for field in RELATION_FIELDS})
        old = expected.get(n, {}) if expected else {}
        mode = old.get('existing_invoice_mode') or batch.existing_invoice_mode
        ack = old.get('acknowledge_commitments')
        if ack is None:
            ack = batch.acknowledge_commitments
        selected_qty = 0
        for matched, selected_line, invoice_qty, invoice_status in selected.get(old.get('id'), []):
            if mode == 'SELECTED':
                if not line or int(selected_line) != int(line.id) or invoice_status != INVOICE_STATUS_ACTIVE or matched > invoice_qty:
                    errors.append(_error(n, 'Selected Invoice', '', 'An explicitly selected invoice is inactive, changed, or belongs to another PO Line.'))
                selected_qty += int(matched)
        if not errors:
            projection = project_opening(po_qty=source['quantity'], imported_remaining=source.get('imported_remaining_qty'),
                actual=actual.get(int(line.id), 0) if line else 0, effective=snap.invoiced_qty if snap else 0,
                booked=snap.booked_qty if snap else 0, held=snap.on_hold_qty if snap else 0,
                existing_opening=(state.opening.original_po_qty, state.opening.imported_remaining_qty) if state else None,
                existing_mode=mode, commitments_acknowledged=bool(ack), selected_match_qty=selected_qty)
            stage['projected_effective_qty'] = projection.effective
            stage['projected_remaining_qty'] = (projection.remaining - (snap.doe_qty if snap else 0)
                                               - (snap.opening_delivered_qty if snap else int(source.get('opening_delivered_qty') or 0)))
            if snap and snap.doe_qty and projection.remaining - snap.doe_qty < 0:
                stage['status'] = 'RECONCILIATION'
                errors.append(_error(n, 'DOE commitment', snap.doe_qty, 'This historical opening overlaps posted DOE. Reconcile the opening or reverse incorrect DOE before importing.'))
            if projection.issues:
                stage['status'] = 'RECONCILIATION'
                errors.extend(_error(n, 'Reconciliation', '', message) for message in projection.issues)
            if line and projection.action == 'ADD_OPENING':
                stage['action'] = 'ADD_OPENING'
            if projection.action == 'UNCHANGED' and not errors:
                stage['status'] = 'UNCHANGED'
            elif line and projection.action == 'NO_OPENING' and not errors:
                stage['status'] = 'UNCHANGED'
        elif errors:
            stage['status'] = 'INVALID'
        # Relations are normal FK columns in staging and authoritative tables.
        snapshot = {k:v for k,v in source.items() if k not in RELATION_FIELDS}
        snapshot['_parse_errors'] = parse_errors
        stage['payload'] = _clean_json(snapshot)
        stage['errors'] = errors
        evaluated.append(stage)
    return evaluated


def _duplicates(batch_id):
    # DB-side conflict detection across chunks, including identical duplicates.
    db.session.execute(text('''
      WITH d AS (
        SELECT po_number, line_number, min(excel_row) first_row, count(*) n,
               count(DISTINCT fingerprint) variants,
               array_to_string((array_agg(excel_row ORDER BY excel_row))[1:20], ', ') row_numbers
        FROM operations_opening_import_rows WHERE batch_id=:batch
          AND po_number IS NOT NULL AND line_number IS NOT NULL
        GROUP BY po_number,line_number HAVING count(*)>1
      )
      UPDATE operations_opening_import_rows r SET
        status=CASE WHEN d.variants>1 THEN 'INVALID' ELSE 'DUPLICATE' END,
        action=CASE WHEN d.variants>1 THEN r.action ELSE 'DUPLICATE' END,
        errors=CASE WHEN d.variants>1 THEN (SELECT coalesce(jsonb_agg(e), '[]'::jsonb) FROM jsonb_array_elements(r.errors) e WHERE e->>'column' <> 'PO Number + PO Line') || jsonb_build_array(jsonb_build_object(
          'row',r.excel_row,'column','PO Number + PO Line','value',r.po_number || ' / ' || r.line_number,
          'reason','Conflicting duplicate Excel rows: ' || d.row_numbers || CASE WHEN d.n>20 THEN ' (additional rows in error report)' ELSE '' END)) ELSE r.errors END
      FROM d WHERE r.batch_id=:batch AND r.po_number=d.po_number AND r.line_number=d.line_number
        AND (d.variants>1 OR (r.excel_row>d.first_row AND r.status IN ('VALID','UNCHANGED')))
    '''), {'batch': batch_id})



def bulk_stage_update(records):
    """One set-based UPDATE FROM VALUES per bounded field-group, not N row SQL."""
    if not records:
        return
    table = Stage.__table__
    groups = {}
    for row in records:
        keys = tuple(sorted(k for k in row if k in table.c and k != 'id'))
        groups.setdefault(keys, []).append(row)
    for keys, rows in groups.items():
        for chunk in chunks_iter(rows):
            cols = ('id',) + keys
            source = values(*(column(k, table.c[k].type) for k in cols), name='stage_values').data(
                [tuple(row.get(k) for k in cols) for row in chunk])
            stmt = update(table).where(table.c.id == source.c.id).values({k:cast(source.c[k], table.c[k].type) for k in keys})
            db.session.execute(stmt)


def validate_penalty_parents(batch_id, *, mark_errors):
    """A PO-only penalty must refer to an actual PO or a valid normal source line."""
    predicate = """
       r.batch_id=:batch AND r.payload->>'line_type'='PENALTY'
       AND r.status IN ('VALID','UNCHANGED')
       AND NOT EXISTS (SELECT 1 FROM operations_orders o WHERE o.external_po_number=r.po_number)
       AND NOT EXISTS (SELECT 1 FROM operations_opening_import_rows n
          WHERE n.batch_id=r.batch_id AND n.po_number=r.po_number
          AND coalesce(n.payload->>'line_type','NORMAL')='NORMAL'
          AND n.status IN ('VALID','UNCHANGED'))
    """
    if mark_errors:
        db.session.execute(text("""UPDATE operations_opening_import_rows r SET status='INVALID',
            errors=coalesce(r.errors,'[]'::jsonb) || jsonb_build_array(jsonb_build_object(
              'row',r.excel_row,'column','PO Number','value',r.po_number,
              'reason','A PO-level penalty must link to an existing Operations PO or a valid normal line in the same workbook.'))
            WHERE """ + predicate), {'batch':batch_id})
    elif db.session.execute(text('SELECT EXISTS (SELECT 1 FROM operations_opening_import_rows r WHERE '+predicate+')'), {'batch':batch_id}).scalar_one():
        raise OpeningValidationError('A penalty no longer has a valid PO parent. Revalidate the workbook.')

def summary_for(batch_id):
    s = Stage
    row = db.session.execute(select(
        func.count(s.id).label('total_rows'),
        func.count(s.id).filter(s.status.in_(['VALID','UNCHANGED','DUPLICATE'])).label('valid_rows'),
        func.count(s.id).filter(s.status == 'INVALID').label('invalid_rows'),
        func.count(s.id).filter(s.status == 'RECONCILIATION').label('reconciliation_rows'),
        func.count(s.id).filter(s.action == 'NEW_LINE', s.status == 'VALID').label('new_lines'),
        func.count(s.id).filter(s.status.in_(['UNCHANGED','DUPLICATE'])).label('unchanged_lines'),
        func.count(s.id).filter(s.action == 'ADD_OPENING', s.status == 'VALID').label('existing_lines_with_new_openings'),
        func.coalesce(func.sum(s.historical_invoiced_qty).filter(s.status.in_(['VALID','UNCHANGED'])), 0).label('total_historical_invoiced_qty'),
        func.coalesce(func.sum(s.historical_invoiced_qty).filter(s.status == 'VALID'), 0).label('new_historical_invoiced_qty'),
    ).where(s.batch_id == batch_id)).mappings().one()
    return {k: int(v or 0) for k, v in row.items()}


def _policy(*, actor, existing_mode='UNCLASSIFIED', acknowledge=False, reason=None):
    if existing_mode not in EXISTING_MODES:
        raise OpeningValidationError('Invalid existing-invoice reconciliation mode.')
    if existing_mode != 'UNCLASSIFIED' or acknowledge:
        require_admin(actor); reason = require_reason(reason)
    return reason


def stage_workbook(data, *, filename, actor, existing_mode='UNCLASSIFIED', acknowledge=False, reason=None):
    if existing_mode == 'SELECTED':
        raise OpeningValidationError('Use per-row invoice selections for mixed existing invoices.')
    reason = _policy(actor=actor, existing_mode=existing_mode, acknowledge=acknowledge, reason=reason)
    batch = Batch(reference=next_reference('OPI'), file_name=str(filename)[:240], file_sha256=hashlib.sha256(data).hexdigest(),
        state='DRAFT', existing_invoice_mode=existing_mode, acknowledge_commitments=bool(acknowledge),
        reconciliation_reason=reason, created_by=int(actor.id), summary={})
    db.session.add(batch); db.session.flush()
    for chunk in chunks_iter(iter_workbook(data)):
        # Fingerprint before master resolution so source duplicates remain stable.
        for row, _ in chunk:
            row['_fingerprint'] = _fingerprint(row)
        records = _evaluate_chunk(chunk, batch)
        db.session.execute(insert(Stage).execution_options(render_nulls=True), records)
    _duplicates(batch.id)
    validate_penalty_parents(batch.id, mark_errors=True)
    batch.summary = summary_for(batch.id)
    batch.state = 'VALID' if not (batch.summary['invalid_rows'] or batch.summary['reconciliation_rows']) else 'INVALID'
    add_audit_event(module='operations', action='order_opening_preview_created', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary='Sales Orders workbook staged for review; no business quantities imported.',
        metadata={'sha256':batch.file_sha256, **batch.summary})
    return batch


def _source(stage):
    result = dict(stage.payload)
    for field in RELATION_FIELDS:
        result[field] = getattr(stage, field)
    for field in ('price_wo_vat','price_w_vat','adjustment_value','entry_value','vat_amount'):
        if result.get(field) is not None:
            result[field] = Decimal(result[field])
    if result.get('schedule_date'):
        result['schedule_date'] = date.fromisoformat(result['schedule_date'])
    return result


def _staged_chunks(batch_id):
    after = 0
    while True:
        rows = list(db.session.execute(select(Stage).where(Stage.batch_id == batch_id, Stage.excel_row > after)
            .order_by(Stage.excel_row).limit(CHUNK_SIZE).execution_options(populate_existing=True)).scalars())
        if not rows:
            return
        after = rows[-1].excel_row
        yield rows
        # ORM weak identity map releases the previous chunk; no full-row cache.


def revalidate_batch(batch, *, actor):
    if batch.state == 'COMMITTED':
        raise OpeningValidationError('Committed batches are immutable. Create a new preview or use opening correction.')
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
            acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    for staged in _staged_chunks(batch.id):
        expected = {r.excel_row: {'id':r.id, 'operations_line_id':r.operations_line_id, **{field:getattr(r,field) for field in RELATION_FIELDS},
            'existing_invoice_mode':r.existing_invoice_mode, 'acknowledge_commitments':r.acknowledge_commitments} for r in staged}
        records = _evaluate_chunk([(_source(r), r.payload.get('_parse_errors', [])) for r in staged], batch, expected=expected)
        for record, original in zip(records, staged):
            record['id'] = original.id
        bulk_stage_update(records)
    _duplicates(batch.id)
    validate_penalty_parents(batch.id, mark_errors=True)
    batch.summary = summary_for(batch.id)
    batch.state = 'VALID' if not (batch.summary['invalid_rows'] or batch.summary['reconciliation_rows']) else 'INVALID'
    batch.version += 1
    return batch


def _lock_target_lines(batch_id, *, exclusive_parents=False):
    # This is the same canonical row lock used by NEW Invoice and Booking writes.
    targets = (select(OperationsOrderLine.id).join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .join(Stage, (Stage.po_number == OperationsOrder.external_po_number) & (Stage.line_number == OperationsOrderLine.line_number))
        .where(Stage.batch_id == batch_id))
    # Parent identities are protected before line locks, matching popup/DOE
    # editors. Shared locks allow independent intake while preventing a rename
    # or PO status change from racing with the reviewed workbook identity.
    parent_ids = (select(OperationsOrder.id).join(Stage,
        Stage.po_number == OperationsOrder.external_po_number).where(Stage.batch_id == batch_id))
    for _ in db.session.execute(select(OperationsOrder.id).where(OperationsOrder.id.in_(parent_ids))
        .order_by(OperationsOrder.id).with_for_update(read=not exclusive_parents,of=OperationsOrder)
        .execution_options(yield_per=CHUNK_SIZE)):
        pass
    locked_ids = set()
    for row in db.session.execute(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(targets))
        .order_by(OperationsOrderLine.id).with_for_update(of=OperationsOrderLine)
        .execution_options(yield_per=CHUNK_SIZE)):
        locked_ids.add(int(row[0]))
    return locked_ids


def _create_orders(records, *, actor_id):
    pos = sorted({r['po_number'] for r in records})
    existing = dict(db.session.execute(select(OperationsOrder.external_po_number, OperationsOrder.id)
        .where(OperationsOrder.external_po_number.in_(pos))).all())
    missing = [p for p in pos if p not in existing]
    if missing:
        references = reserve_references('OPS', len(missing))
        values = [dict(external_po_number=po, operations_ref=ref, created_by=actor_id, updated_by=actor_id)
                  for po, ref in zip(missing, references)]
        # Concurrent insertion of the same PO is safe; the canonical Line unique
        # constraint plus fresh line revalidation handles a conflicting child.
        created_order_ids = list(db.session.execute(pg_insert(OperationsOrder).values(values)
            .on_conflict_do_nothing(index_elements=['external_po_number'])
            .returning(OperationsOrder.id)).scalars())
        from SIERRA_HEALTHCARE.app.modules.notifications.new_pos import capture_bulk_created_po_ids
        capture_bulk_created_po_ids(db.session, created_order_ids)
        existing = dict(db.session.execute(select(OperationsOrder.external_po_number, OperationsOrder.id)
            .where(OperationsOrder.external_po_number.in_(pos))).all())
    return existing


def commit_batch(batch, *, actor, expected_version, progress=None):
    """Caller must lock Batch first, then commit once or rollback on ANY error."""
    if batch.state == 'COMMITTED':
        return dict(batch.summary, replayed=True, batch_id=batch.id, reference=batch.reference)
    if type(expected_version) is not int or expected_version != batch.version:
        raise OpeningValidationError('Preview changed. Reload and confirm the current version.')
    if batch.state != 'VALID':
        raise OpeningValidationError('Every blocking row must be reconciled before the all-or-nothing import.')
    _policy(actor=actor, existing_mode=batch.existing_invoice_mode,
            acknowledge=batch.acknowledge_commitments, reason=batch.reconciliation_reason)
    locked_line_ids = _lock_target_lines(batch.id)
    validate_penalty_parents(batch.id, mark_errors=False)
    processed = 0
    imported = new_openings = historical_total = unchanged = 0
    for staged in _staged_chunks(batch.id):
        active = [r for r in staged if r.status != 'DUPLICATE']
        unchanged += len(staged) - len(active)
        processed += len(staged)
        if not active:
            if progress:
                progress(processed)
            continue
        for row in active:
            if row.existing_invoice_mode or row.acknowledge_commitments:
                _policy(actor=actor, existing_mode=row.existing_invoice_mode or batch.existing_invoice_mode,
                    acknowledge=bool(row.acknowledge_commitments), reason=row.reconciliation_reason or batch.reconciliation_reason)
        expected = {r.excel_row: {'id':r.id, 'operations_line_id':r.operations_line_id, **{field:getattr(r,field) for field in RELATION_FIELDS},
            'existing_invoice_mode':r.existing_invoice_mode, 'acknowledge_commitments':r.acknowledge_commitments} for r in active}
        records = _evaluate_chunk([(_source(r), r.payload.get('_parse_errors', [])) for r in active], batch, lock=True, expected=expected, locked_line_ids=locked_line_ids)
        blocking = [r for r in records if r['status'] not in ('VALID','UNCHANGED')]
        if blocking:
            first = blocking[0]
            raise OpeningValidationError(f"Excel row {first['excel_row']} changed or is invalid: " + first['errors'][0]['reason'] + ' Nothing was imported; refresh the preview.')
        by_row = {r.excel_row:r for r in active}
        new_records = [r for r in records if r['action'] == 'NEW_LINE']
        if new_records:
            order_ids = _create_orders(new_records, actor_id=actor.id)
            values = []
            for record in new_records:
                source = _source(by_row[record['excel_row']])
                source.update(record['payload'])
                # Price/date strings are restored, and canonical master fields
                # come from the freshly revalidated row, never browser JSON.
                for key in ('price_wo_vat','price_w_vat','adjustment_value','entry_value','vat_amount'):
                    if source.get(key) is not None: source[key] = Decimal(source[key])
                if source.get('schedule_date'): source['schedule_date'] = date.fromisoformat(str(source['schedule_date']))
                source.update({field:record[field] for field in RELATION_FIELDS})
                opening = int(source.get('opening_delivered_qty') or 0)
                values.append(dict(operations_order_id=order_ids[record['po_number']],
                    **{k:source.get(k) for k in LINE_FIELDS}, on_hold=0, booked=0,
                    opening_delivered_qty=opening, delivered=opening,
                    remaining=int(record['po_qty']) - opening, is_active=True))
            created = db.session.execute(insert(OperationsOrderLine).returning(OperationsOrderLine.id,
                OperationsOrderLine.operations_order_id, OperationsOrderLine.line_number), values).all()
            created_ids = {(order_id,line_no):line_id for line_id,order_id,line_no in created}
            for record in new_records:
                record['operations_line_id'] = created_ids[(order_ids[record['po_number']],record['line_number'])]
            imported += len(new_records)
        opening_records = [r for r in records if r['status'] == 'VALID' and r['historical_invoiced_qty'] is not None]
        if opening_records:
            values = [dict(operations_line_id=r['operations_line_id'], original_po_qty=r['po_qty'],
                imported_remaining_qty=r['imported_remaining_qty'], historical_invoiced_qty=r['historical_invoiced_qty'],
                import_batch_id=batch.id, import_row_id=by_row[r['excel_row']].id, created_by=actor.id, version=1) for r in opening_records]
            created = db.session.execute(insert(HistoricalOpening).returning(HistoricalOpening.id, HistoricalOpening.operations_line_id), values).all()
            opening_ids = {line_id:opening_id for opening_id,line_id in created}
            included = {}
            for record in opening_records:
                original = by_row[record['excel_row']]
                mode = original.existing_invoice_mode or batch.existing_invoice_mode
                if mode == 'ALL_INCLUDED':
                    included[record['operations_line_id']] = original.reconciliation_reason or batch.reconciliation_reason
            if included:
                require_admin(actor)
                inv_rows = db.session.execute(select(InvoiceLine.id, InvoiceLine.operations_order_line_id, InvoiceLine.effective_qty)
                    .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                    .where(InvoiceLine.operations_order_line_id.in_(list(included)), Invoice.status == INVOICE_STATUS_ACTIVE, InvoiceLine.effective_qty > 0)
                    .order_by(InvoiceLine.id).execution_options(yield_per=CHUNK_SIZE))
                for inv_chunk in chunks_iter(inv_rows):
                    db.session.execute(insert(OpeningInvoiceMatch), [dict(opening_id=opening_ids[line_id], invoice_line_id=invoice_line_id,
                        matched_qty=qty, created_by=actor.id, reason=included[line_id], import_batch_id=batch.id)
                        for invoice_line_id,line_id,qty in inv_chunk])
            selected_stage_ids = {by_row[r['excel_row']].id:r['operations_line_id'] for r in opening_records
                if by_row[r['excel_row']].existing_invoice_mode == 'SELECTED'}
            if selected_stage_ids:
                require_admin(actor)
                choices = db.session.execute(select(Selection).where(Selection.stage_row_id.in_(list(selected_stage_ids))))
                for choice_chunk in chunks_iter(choices.scalars()):
                    db.session.execute(insert(OpeningInvoiceMatch), [dict(opening_id=opening_ids[selected_stage_ids[c.stage_row_id]],
                        invoice_line_id=c.invoice_line_id, matched_qty=c.matched_qty, created_by=actor.id,
                        reason=c.reason, import_batch_id=batch.id) for c in choice_chunk])
            new_openings += len(opening_records)
            historical_total += sum(r['historical_invoiced_qty'] for r in opening_records)
        unchanged += sum(r['status'] == 'UNCHANGED' for r in records)
        # Preserve exact committed canonical lineage in import history.
        updates = [dict(id=by_row[r['excel_row']].id, operations_line_id=r['operations_line_id'],
                        projected_effective_qty=r['projected_effective_qty'], projected_remaining_qty=r['projected_remaining_qty']) for r in records]
        bulk_stage_update(updates)
        if progress:
            progress(processed)
    batch.state = 'COMMITTED'; batch.committed_by = actor.id; batch.committed_at = utcnow()
    result = dict(batch.summary, imported_lines=imported, openings_created=new_openings,
                  historical_qty_added=historical_total, unchanged_lines=unchanged)
    batch.summary = result
    add_audit_event(module='operations', action='order_historical_opening_imported', entity_type='OpeningImportBatch',
        entity_id=batch.id, reference=batch.reference, actor_id=actor.id,
        summary=f'Imported {imported} Order lines and {new_openings} historical openings atomically.',
        metadata={**result,'sha256':batch.file_sha256,'existing_invoice_mode':batch.existing_invoice_mode,
                  'reason':batch.reconciliation_reason})
    return dict(result, replayed=False, batch_id=batch.id, reference=batch.reference)
