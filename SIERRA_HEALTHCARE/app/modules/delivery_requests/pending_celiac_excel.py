"""Read the whole filtered queue in one PostgreSQL statement and one snapshot."""
from io import BytesIO
from itertools import chain
from math import ceil
import re

from flask import abort, jsonify, send_file
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from apex_runtime.overlap import stage
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.queue_sort import order_entity_queue
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import CANONICAL_UOM
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as PO, SalesArea
from .celiac import celiac_line_predicate
from .lifecycle import WAREHOUSE_PENDING
from .models import (DeliveryRequest as D, DeliveryRequestLine as Line, DeliveryRequestOffer as Offer,
                     DeliveryRequestOfferLine as Reply, DeliveryRequestOfferAllocationLine as Allocation,
                     CeliacResponsePreparation as Prep, CeliacResponseAllocation as Claim,
                     active_offer_header_predicate)
from .revision_models import DeliveryOfferRevision as Revision, DeliveryReplacementGroup as Group
from .suggestion_models import DeliveryOfferSuggestion as Suggestion

_HEADERS = ('Request Number', 'Area', 'Hospital', 'Requested Item', 'Requested Qty',
            'Replacement Status', 'Proposed Item', 'Proposed Qty')


def _po_membership(user):
    """Order membership is independent of stock and outstanding availability.

    Pre-0344 selections were order-wide within the area. New selections also
    require the exact recorded internal reference, PO line and item identity.
    """
    source = select(func.jsonb_agg(func.jsonb_build_array(PO.id, PO.item_id))).where(
        PO.operations_order_id == D.operations_order_id, PO.area_id == D.celiac_area_id,
        PO.line_type == 'NORMAL', PO.item_id.is_not(None), celiac_line_predicate(),
        operations_cost_visibility_predicate(user, PO))
    if stage() == 'release':
        from .celiac_selection import internal_ref
        from .models import CeliacRequestPOLine as Member
        recorded = select(Member.id).where(
            Member.delivery_request_id == D.id, Member.operations_entry_id == PO.id,
            Member.item_id == PO.item_id).correlate(PO, D).exists()
        source = source.where(or_(
            and_(D.celiac_hospital_id.is_(None), D.celiac_internal_po.is_(None),D.celiac_calculation_snapshot['source'].astext.is_distinct_from('NOTE')),
            and_(internal_ref() == D.celiac_internal_po, recorded)))
    return source.correlate(D).scalar_subquery()


def _report_query(stmt, user):
    # Aggregate each child relation separately. A split location can never
    # multiply the requested quantity or the proposed parent quantity.
    note_columns = ()
    if stage() == 'release':
        note_columns = (D.celiac_internal_po, D.celiac_calculation_snapshot['note_reference'].as_string().label('note_reference'))
    visible_item = item_cost_visibility_predicate(user)
    requested = (select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_array(
        Line.id, Line.operations_entry_id, Line.item_id, Item.item_name, Line.requested_qty,
        func.coalesce(func.nullif(Line.celiac_uom, ''), Item.stock_uom)), Line.id)))
        .select_from(Line).join(Item, Item.id == Line.item_id)
        .where(Line.delivery_request_id == D.id, visible_item).correlate(D).scalar_subquery())
    preparation = and_(Prep.delivery_request_id == D.id, Prep.workflow_cycle == D.workflow_cycle,
                       Prep.status == 'PREPARING')
    preparing = select(Prep.id).where(preparation).correlate(D).exists()
    claims = (select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_array(
        Line.id, Item.id, Item.item_name, Claim.quantity, Item.stock_uom), Claim.id)))
        .select_from(Prep).join(Claim, Claim.preparation_id == Prep.id)
        .join(Item, Item.id == Claim.item_id)
        .join(Line, Line.id == Claim.request_line_id)
        .where(preparation, Claim.released_at.is_(None), Line.delivery_request_id == D.id,
               visible_item).correlate(D).scalar_subquery())

    # Prefer the active preparation even if the last proposed item was just
    # removed. Never fall back to an earlier cycle or a withdrawn revision.
    live = and_(Offer.delivery_request_id == D.id, Offer.workflow_cycle == D.workflow_cycle,
                active_offer_header_predicate(), ~preparing)
    # A collective basket belongs to one original line. Other members carry
    # coverage only. Explicit mappings keep each line's own physical stock.
    owner = or_(Reply.replacement_group_id.is_(None), and_(Group.offer_id == Offer.id,
                or_(Group.mapping_mode == 'EXPLICIT', Group.allocation_owner_request_line_id == Line.id)))
    saved = (select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_array(
        Line.id, Item.id, Item.item_name,
        func.coalesce(Allocation.allocated_qty, Reply.actual_fulfillment_qty), Item.stock_uom),
        Reply.id, Allocation.id)))
        .select_from(Offer).join(Reply, Reply.offer_id == Offer.id)
        .join(Line, Line.id == Reply.delivery_request_line_id)
        .outerjoin(Group, Group.id == Reply.replacement_group_id)
        .outerjoin(Allocation, Allocation.offer_line_id == Reply.id)
        .outerjoin(InventoryReceipt, InventoryReceipt.id == Allocation.inventory_receipt_id)
        .join(Item, Item.id == func.coalesce(InventoryReceipt.item_id, Reply.actual_item_id))
        .where(live, Line.delivery_request_id == D.id, owner,
               Reply.disposition == 'STOCK_PROPOSED', Reply.fulfillment_owner_line_id.is_(None),
               Allocation.inventory_removal_run_id.is_(None), visible_item)
        .correlate(D).scalar_subquery())
    latest = (select(Revision.id).where(Revision.offer_id == Offer.id,
        Revision.event.in_(('WAREHOUSE_REPLIED', 'WAREHOUSE_REVISED')))
        .order_by(Revision.version.desc()).limit(1).correlate(Offer).scalar_subquery())
    suggested = (select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_array(
        Line.id, Item.id, Item.item_name, Suggestion.suggested_qty, Item.stock_uom), Suggestion.id)))
        .select_from(Offer).join(Suggestion, Suggestion.offer_id == Offer.id)
        .join(Line, Line.id == Suggestion.request_line_id)
        .join(Item, Item.id == Suggestion.replacement_item_id)
        .where(live, Line.delivery_request_id == D.id, Line.item_id == Suggestion.original_item_id,
               Offer.status == 'AWAITING_RESPONSE', Suggestion.revision_id == latest,
               Suggestion.status == 'PROPOSED', visible_item).correlate(D).scalar_subquery())
    return (order_entity_queue(stmt)
        .where(D.request_type == 'CELIAC', D.status.in_(WAREHOUSE_PENDING), D.operations_order_id.is_not(None))
        .join(SalesArea, SalesArea.id == D.celiac_area_id)
        .with_only_columns(D.id, D.request_ref, SalesArea.name.label('area'), D.hospital_name,
            D.number_of_breads, D.number_of_meals, *note_columns,
            _po_membership(user).label('po_members'),
            D.replacement_allowed, requested.label('requested'), claims.label('claims'),
            saved.label('saved'), suggested.label('suggested'), maintain_column_froms=True)
        .execution_options(yield_per=128))


def _request_note(row):
    if getattr(row, 'note_reference', None):
        return f'Delivery Note · {row.note_reference}\nInternal PO · {row.celiac_internal_po}'
    return '\n'.join(f'{label} · {value}' for label, value in (
        ('Breads', row.number_of_breads), ('Meals', row.number_of_meals)) if value is not None)


def _rows(row):
    """Group physical splits inside each original line, in first-seen order."""
    members = dict(row.po_members or ())
    allowed_items = set(members.values())
    by_line = {}
    for source in (row.claims, row.saved, row.suggested):
        for line_id, item_id, name, qty, unit in source or ():
            if qty > 0 and item_id in allowed_items:
                items = by_line.setdefault(line_id, {})
                previous = items.get(item_id)
                items[item_id] = (name, qty + (previous[1] if previous else 0), unit)

    status = 'Replacement Allowed' if row.replacement_allowed else 'Original Only'
    for line_id, entry_id, original_id, name, requested, unit in row.requested or ():
        if members.get(entry_id) != original_id:
            continue
        prefix = (row.request_ref, row.area, row.hospital_name, name)
        proposals = by_line.get(line_id)
        if not proposals:
            yield (*prefix, requested, status, None, None), unit, None
            continue
        for item_id, (proposed, quantity, stock_unit) in proposals.items():
            physical_unit = stock_unit or (unit if item_id == original_id else None)
            yield (*prefix, requested, status, proposed, quantity), unit, physical_unit
            requested = None  # More proposals still belong to the same original quantity.


def _quantity_format(unit):
    label = (unit or '').strip()
    if not label or label.upper() == 'H87':
        label = CANONICAL_UOM
    # Only literal unit labels may be included in an Excel format code.
    return f'#,##0" {label}"' if re.fullmatch(r'[\w ./%()-]{1,32}', label) else '#,##0'


def _report_rows(results):
    for row in results:
        note = _request_note(row)
        for values, requested_unit, proposed_unit in _rows(row):
            yield values, requested_unit, proposed_unit, note
            note = None


def workbook_response(stmt, user):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    output = BytesIO()
    widths = (24, 22, 34, 48, 22, 27, 48, 22)
    results = db.session.execute(_report_query(stmt, user))
    try:
        rows = _report_rows(results)
        first = next(rows, None)
        if first is None:
            message = ('No eligible items on a selected Sales PO for these pending Celiac requests. '
                       'Requests awaiting PO selection remain in the queue.')
            return jsonify(ok=False, message=message), 404, {'X-ERP-Download-Error': message}
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet('Pending Celiac')
        sheet.freeze_panes = 'A2'
        sheet.sheet_view.showGridLines = False
        sheet.print_title_rows = '1:1'
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        wrap = Alignment(vertical='top', wrap_text=True)
        numeric = Alignment(vertical='top', horizontal='right')
        title = Font(name='Calibri', size=11, color='FFFFFF', bold=True)
        fills = [PatternFill('solid', fgColor=hexcode) for hexcode in ('13596A', 'FFFFFF', 'EDF7F7')]

        def append(n, values, requested_unit=None, proposed_unit=None, note=None):
            if n > 1_048_576:
                abort(422, description='This report exceeds one Excel worksheet. Narrow the request filters.')
            cells, lines = [], 1
            for column, (value, width) in enumerate(zip(values, widths), 1):
                cell = WriteOnlyCell(sheet)
                cell.alignment = wrap
                if n > 1 and column in (5, 8) and value is not None:
                    # Excel preserves only 15 significant decimal digits.
                    if len(str(value).rstrip('0')) > 15 or int(float(value)) != value:
                        abort(422, description='A quantity exceeds Excel’s exact numeric precision.')
                    cell.value = value
                    cell.number_format = _quantity_format(requested_unit if column == 5 else proposed_unit)
                    cell.alignment = numeric
                elif value is not None:
                    text = ILLEGAL_CHARACTERS_RE.sub('', str(value))
                    if len(text) > 32767:
                        abort(422, description='A request exceeds Excel’s text limit for one cell.')
                    cell.value = text
                    cell.data_type = 's'  # Keep identifiers and user text literal, including leading "=".
                    lines = max(lines, sum(max(1, ceil(len(segment) / (width - 5))) for segment in text.splitlines()))
                if column == 1 and note:
                    cell.comment = Comment(ILLEGAL_CHARACTERS_RE.sub('', note), 'APEX GEN2')
                cell.fill = fills[0 if n == 1 else 1 + n % 2]
                if n == 1:
                    cell.font = title
                cells.append(cell)
            sheet.row_dimensions[n].height = min(409, max(26, 16 * lines + 7))
            sheet.append(cells)

        append(1, _HEADERS)
        for last, record in enumerate(chain((first,), rows), 2):
            append(last, *record)
    finally:
        results.close()
    sheet.auto_filter.ref = f'A1:H{last}'
    workbook.save(output)
    output.seek(0)
    return send_file(output, as_attachment=True, download_name='Pending_Celiac_Delivery_Requests.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', max_age=0)
