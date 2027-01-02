"""Read-only request workbooks and response evidence. The supplied workbook stays immutable."""
from collections import Counter, defaultdict
from copy import copy
from functools import lru_cache
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from ..items.models import Item
from ..item_types.models import ItemType
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile

from itsdangerous import BadSignature, URLSafeSerializer
from openpyxl.utils.datetime import to_excel
from sqlalchemy import and_, or_, select

from ...core.references import next_serial_reference
from ...extensions import db
from ...independent.tokens import business_signing_key
from . import coordinator_booking as work
from ...core.timezone import utcnow
from ..operations.models import (OperationsBatchAllocation as A, OperationsBatchAllocationLine as S,
    OperationsBooking as Booking, OperationsOrder as PO, OperationsOrderLine as Entry)
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position
from ..locations.models import Location
from .models import DeliveryRequestLine as L
from .coordinator_models import AsnDraftLetter as Letter, AsnResult as Result, AsnResponseEvidence as Evidence

MASTER = Path(__file__).with_name('assets') / 'ASN_Template(1).xlsx'
MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _evidence(row, plan, sources):
    entry = plan.line.operations_entry
    line = RequestLine(plan.line.id, entry.id, entry.item_id, entry.order.external_po_number,
                       entry.line_number, plan.line.requested_qty)
    for aid, part in plan.entries.items():
        s = sources[aid]
        line.lots.append(Lot(aid, part['inventory_id'], part['location_id'], part['quantity'],
                             s['batch'], s['mfg_date'], s['exp_date']))
    return _selection(row.asn_task, line)


def _signer():
    return URLSafeSerializer(business_signing_key(), salt='healthcare-coordinator-letter-v1')


def issue(row, plan, sources, actor):
    """Called with the pending request locked. Commit only after PDF creation."""
    key, evidence = _evidence(row, plan, sources)
    record = db.session.scalar(select(Letter).where(
        Letter.task_id == row.asn_task.id, Letter.line_id == plan.line.id,
        Letter.selection_key == key))
    if record is None:
        record = Letter(task_id=row.asn_task.id, line_id=plan.line.id,
            entry_id=plan.line.operations_entry_id, actor_id=actor.id,
            selection_key=key, evidence=evidence, reference=next_serial_reference('GL', pad=6))
        db.session.add(record)
        db.session.flush()
    return record, _signer().dumps([actor.id, record.id, key])


@dataclass(frozen=True)
class Lot:
    position: int
    receipt: int
    location: int
    quantity: int
    batch: str | None
    mfg: date | None
    exp: date | None
    source: int | None = None


@dataclass
class RequestLine:
    identity: int
    entry: int
    item: int
    po: str
    number: str
    requested: int
    lots: list[Lot] = field(default_factory=list)
    letter: str | None = None
    letter_id: int | None = None
    pallets: int | None = None


def pallet_count(requested, capacity, unit, raw=False, request_unit=None):
    """Use the line total once, before any receipt grouping or partial booking."""
    if not unit or capacity is None or requested is None:
        return None
    if request_unit and request_unit != unit:
        from apex_runtime.stock_units import resolve
        try:
            if resolve(request_unit) != unit:
                return None
        except ValueError:
            return None
    try:
        if isinstance(requested, int) and isinstance(capacity, Decimal) and capacity.is_finite():
            if (0 < requested <= 2**63-1 and 0 < capacity < 10**15 and capacity == capacity.to_integral_value()):
                size = int(capacity)
                total = (requested + size - 1) // size
                return total if total < 10**15 else None
        qty, size = Decimal(str(requested)), Decimal(str(capacity))
        if not (qty.is_finite() and size.is_finite() and 0 < qty <= 2**63-1 and 0 < size < 10**15):
            return None
        if (size != size.quantize(Decimal('0.000000001')) or
                ((not raw or unit == 'H87') and size != size.to_integral_value())):
            return None
        # No floating point conversion or context-dependent division at an exact boundary.
        qn, qd = qty.as_integer_ratio()
        sn, sd = size.as_integer_ratio()
        total = -(-(qn * sd) // (qd * sn))
        return total if total < 10**15 else None  # Excel's exact numeric limit
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _request_lines(row, *, exporting=False):
    # The request relationship is ordered by permanent line ID, independently
    # of the grouping, pagination and editable lines in the browser.
    records = {}
    for line in row.lines:
        entry = line.operations_entry
        if entry is None or entry.item_id != line.item_id or line.delivery_request_id != row.id:
            raise work.BookingError('This request line has inconsistent PO references.', line.id, 409)
        records[line.id] = RequestLine(line.id, entry.id, line.item_id,
            entry.order.external_po_number, entry.line_number, line.requested_qty)
        if exporting and line.item is not None:
            item = line.item
            records[line.id].pallets = pallet_count(line.requested_qty, item.pallet_capacity,
                item.stock_uom, bool(item.item_type_master and item.item_type_master.raw_material),
                line.celiac_uom)
    return records


def _selection(task, line):
    """Exactly the same evidence as the provisional PDF, including location splits."""
    payload = ['healthcare', task.request_id, task.cycle, task.id, line.identity, line.entry,
               line.item, 'NEW', sum(x.quantity for x in line.lots), line.po, line.number,
               [[x.position, x.receipt, x.location, x.quantity, x.batch, str(x.mfg), str(x.exp)]
                for x in sorted(line.lots, key=lambda lot: lot.position)]]
    value = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return sha256(value.encode()).hexdigest(), value


def _letters(task, lines, actor, tokens, *, legacy=False):
    # A 0396 response did not retain browser tokens. It must have the exact
    # permanent letter, responder, cycle, original split and pre-answer date.
    wanted = {}
    if not legacy and not tokens:
        return
    if not work._allowed(work.gl_access.require, actor, 'print'):
        return
    signer = _signer()
    for key, line in lines.items():
        if not line.lots:
            continue
        if legacy:
            wanted[key] = (None, *_selection(task, line))
            continue
        token = tokens.get(key)
        if not isinstance(token, str) or not token or len(token) > 512:
            continue
        try:
            user, pk, digest = signer.loads(token)
        except (BadSignature, TypeError, ValueError):
            continue
        if user == actor.id:
            selection, evidence = _selection(task, line)
            if digest == selection:
                wanted[key] = (pk, digest, evidence)
    if not wanted:
        return
    stmt = select(Letter).where(Letter.task_id == task.id, Letter.line_id.in_(wanted))
    if legacy:
        stmt = stmt.where(Letter.actor_id == task.responder_id,
                          Letter.created_at <= task.answered_at,
                          Letter.selection_key.in_([v[1] for v in wanted.values()]))
    else:
        stmt = stmt.where(Letter.id.in_([v[0] for v in wanted.values()]))
    for letter in db.session.scalars(stmt):
        pk, digest, evidence = wanted[letter.line_id]
        line = lines[letter.line_id]
        if (letter.entry_id == line.entry and (legacy or pk == letter.id)
                and digest == letter.selection_key and evidence == letter.evidence):
            line.letter = letter.reference
            line.letter_id = letter.id


def _booking_signer():
    return URLSafeSerializer(business_signing_key(), salt='healthcare-asn-export-existing-0397')


def booking_proof(actor, row, line, booking):
    """Optional read proof from the authorized lookup. It cannot submit an ASN."""
    return _booking_signer().dumps([actor.id, row.id, row.workflow_cycle, row.asn_task.id,
        line.id, line.operations_entry_id, booking.id, booking.booking_header_id, utcnow().isoformat()])


def _existing_choice(raw, row, actor, line):
    token = raw.get('booking_proof')
    if not token:
        return None
    try:
        if not isinstance(token, str) or len(token) > 1024:
            raise ValueError
        *scope, bid, header, at = _booking_signer().loads(token)
        if (scope != [actor.id, row.id, row.workflow_cycle, row.asn_task.id, line.identity, line.entry]
                or str(header) != str(raw.get('id'))):
            raise ValueError
        return bid, header, datetime.fromisoformat(at)
    except (BadSignature, ValueError, TypeError) as exc:
        raise ValueError('The reviewed ASN does not belong to this request line.') from exc


def _saved_choices(row, actor, records, choices):
    if not isinstance(choices, list) or len(choices) > len(records):
        raise ValueError('Use saved selections only from this request.')
    seen, splits, tokens, existing = set(), {}, {}, {}
    for raw in choices:
        if not isinstance(raw, dict):
            raise ValueError('Check the saved response lines.')
        key = work.whole(raw.get('line_id'), 'Request line')
        with work._on_line(key):
            if key in seen or key not in records:
                raise ValueError('Choose each line once on this request.')
            seen.add(key)
            line = records[key]
            action = raw.get('action')
            if action == 'EXISTING':
                proof = _existing_choice(raw, row, actor, line)
                if proof:
                    existing[key] = proof
            elif action not in ('NEW','DIRECT','REJECT'):
                raise ValueError('Unknown response action.')
            if not raw.get('allocations'):
                continue
            if action != 'NEW':
                raise ValueError('This response type cannot include manual splits.')
            # Parse identities and quantities only. A planning workbook has no
            # booking date, creation right, available balance or FEFO prerequisite.
            quantity = work.whole(raw.get('quantity'), 'Allocated quantity')
            if quantity > line.requested:
                raise ValueError('The saved batch total exceeds the original request.')
            values = raw['allocations']
            if not isinstance(values, list) or len(values) > 500 or any(
                    not isinstance(v, dict) or set(v) != {'allocation_id','inventory_id','location_id','quantity'}
                    for v in values):
                raise ValueError('Check the saved positions for this line.')
            _, parts = work.normalize_draft([dict(item_id=line.item, required_qty=quantity)],
                [dict(v, item_id=line.item) for v in values])
            if sum(v['quantity'] for v in parts.values()) != quantity:
                raise ValueError('Saved split quantities do not match this line.')
            splits[key] = parts
            if raw.get('gl_token'):
                tokens[key] = raw['gl_token']
    if splits:
        _draft_lots(records, splits, actor)
        _letters(row.asn_task, records, actor, tokens)
    if existing and work.shared_asn.can_share(actor):
        allowed = set(db.session.scalars(work.asn.visible_header_statement(actor)
            .where(work.ASNBooking.id.in_({v[1] for v in existing.values()}))
            .with_only_columns(work.ASNBooking.id)))
        _booking_lots(records, {k:v for k,v in existing.items() if v[1] in allowed}, actor)


def _draft_lots(records, splits, actor):
    keys = sorted({aid for parts in splits.values() for aid in parts})
    if len(keys) > 10000:
        raise ValueError('Review the number of saved positions.')
    stmt = (select(Position.id, Position.receipt_id, Position.location_id, Receipt.item_id,
                   Receipt.batch, Receipt.mfg_date, Receipt.exp_date)
            .select_from(Position).join(Receipt, Receipt.id == Position.receipt_id)
            .join(work.Item, work.Item.id == Receipt.item_id)
            .join(Location, Location.id == Position.location_id)
            .where(Position.id.in_(keys), work.item_cost_visibility_predicate(actor)))
    warehouses = getattr(actor, 'warehouse_ids', None)
    if warehouses is not None:
        stmt = stmt.where(Location.warehouse_id.in_(warehouses))
    from ..items.stock_match import receipt_compatible, resolve
    members = resolve(records[k].item for k in splits)
    sources = {s.id:s for s in db.session.execute(stmt.where(receipt_compatible(Receipt, work.Item)))}
    for key, parts in splits.items():
        line = records[key]
        for aid, part in parts.items():
            s = sources.get(aid)
            if (not s or s.receipt_id != part['inventory_id'] or s.location_id != part['location_id']
                    or s.item_id not in members[line.item]):
                raise work.BookingError('Check the saved receipt and location for this request line.', key, 409)
            line.lots.append(Lot(aid, s.receipt_id, s.location_id, part['quantity'],
                                 s.batch, s.mfg_date, s.exp_date))


def _booking_lots(records, bindings, actor=None):
    """Read original quantities of the exact bookings at the cutoff, including
    later releases and issues. Never traverse a replacement or a neighbouring PO.
    The posting path captures all proven sources before applying reader scope.
    """
    if not bindings:
        return
    ids = {v[0] for v in bindings.values()}
    cutoff = max(v[2] for v in bindings.values())
    stmt = (select(Booking.id.label('booking'), Booking.booking_header_id,
                   A.id.label('allocation'), A.item_id, A.operations_entry_id, A.created_at,
                   A.released_at, A.status, A.allocated_qty.label('total'),
                   S.id, S.inventory_allocation_id, S.inventory_receipt_id, S.location_id,
                   S.allocated_qty, Receipt.batch, Receipt.mfg_date, Receipt.exp_date, Location.warehouse_id)
        .select_from(Booking)
        .join(A, and_(A.operations_booking_id == Booking.id, A.operations_entry_id == Booking.operations_entry_id,
                      A.item_id == Booking.item_id))
        .join(S, S.allocation_id == A.id)
        .join(Receipt, Receipt.id == S.inventory_receipt_id)
        .join(Position, and_(Position.id == S.inventory_allocation_id, Position.receipt_id == Receipt.id))
        .join(Location, Location.id == S.location_id)
        .where(Booking.id.in_(ids), A.created_at <= cutoff, S.created_at <= cutoff,
               or_(A.released_at.is_(None), A.released_at > min(v[2] for v in bindings.values())))
        .order_by(A.id, S.id))
    grouped = defaultdict(list)
    for source in db.session.execute(stmt):
        grouped[source.booking].append(source)
    warehouses = getattr(actor, 'warehouse_ids', None)
    for key, (booking, header, at) in bindings.items():
        line = records[key]
        parts = [s for s in grouped[booking] if s.booking_header_id == header
                 and s.operations_entry_id == line.entry and s.item_id == line.item
                 and s.created_at <= at and (s.released_at is None or s.released_at > at)
                 and not (s.status == 'RELEASED' and s.released_at is None)]
        if not parts or (warehouses is not None and any(s.warehouse_id not in warehouses for s in parts)):
            continue
        # The Operations service keeps one live allocation per booking.
        # Ambiguous historical evidence must not inflate a line.
        if len({s.allocation for s in parts}) != 1 or sum(s.allocated_qty for s in parts) != parts[0].total:
            continue
        line.lots = [Lot(s.inventory_allocation_id, s.inventory_receipt_id, s.location_id,
                         s.allocated_qty, s.batch, s.mfg_date, s.exp_date, s.id) for s in parts]


def _output(records):
    """Each line contributes either one planning row or its distinct receipts."""
    rows = []
    for line in records.values():
        base = dict(B=line.po, C=line.number, G=line.pallets, F='0.41666666666666669')
        if not line.lots:
            rows.append(dict(base, I=line.requested))
            continue
        quantities, lots = Counter(), {}
        for lot in line.lots:
            lots[lot.receipt] = lot
            quantities[lot.receipt] += lot.quantity
        for lot in sorted(lots.values(), key=lambda x: (x.exp or date.max, x.receipt)):
            rows.append(dict(base, H=lot.batch or None, I=quantities[lot.receipt],
                             J=int(to_excel(lot.mfg)) if lot.mfg else None,
                             K=int(to_excel(lot.exp)) if lot.exp else None, L=line.letter))
    return rows


def export_rows(row, actor, choices):
    records = _request_lines(row, exporting=True)
    _saved_choices(row, actor, records, choices)
    return _output(records)


def capture_response(row, task, results, tokens, actor):
    """Called only by Submit Response, after native reservations, before commit."""
    lines = _request_lines(row)
    by_line = {r.line_id:r for r in results}
    _booking_lots(lines, {r.line_id:(r.booking_id, r.asn_id, task.answered_at)
                          for r in results if r.booking_id and r.action in ('NEW','EXISTING')})
    _letters(task, lines, actor, tokens)
    rows = []
    for key, line in lines.items():
        outcome = by_line.get(key)
        for lot in line.lots or (None,):
            rows.append(dict(task_id=task.id, line_id=key, result_id=outcome.id if outcome else None,
                entry_id=line.entry, item_id=line.item, po_number=line.po, po_line=line.number,
                requested_qty=line.requested, letter_id=line.letter_id,
                source_line_id=lot.source if lot else None, receipt_id=lot.receipt if lot else None,
                position_id=lot.position if lot else None, location_id=lot.location if lot else None,
                allocated_qty=lot.quantity if lot else None, batch=lot.batch if lot else None,
                mfg_date=lot.mfg if lot else None, exp_date=lot.exp if lot else None))
    if rows:
        db.session.execute(Evidence.__table__.insert(), rows)


def historical_rows(task, actor):
    # A snapshot never follows the current booking, quantities or warehouse balance.
    stmt = (select(Evidence, Letter.reference, Location.warehouse_id,
                   Item.pallet_capacity, Item.stock_uom, ItemType.raw_material, L.celiac_uom)
        .select_from(Evidence)
        .join(L, and_(L.id == Evidence.line_id, L.delivery_request_id == task.request_id))
        .outerjoin(Item, Item.id == Evidence.item_id)
        .outerjoin(ItemType, ItemType.id == Item.item_type_id)
        .outerjoin(Location, Location.id == Evidence.location_id)
        .outerjoin(Letter, and_(Letter.id == Evidence.letter_id, Letter.task_id == Evidence.task_id,
                      Letter.line_id == Evidence.line_id, Letter.entry_id == Evidence.entry_id))
        .where(Evidence.task_id == task.id).order_by(Evidence.line_id, Evidence.id))
    records, restricted = {}, set()
    warehouses = getattr(actor, 'warehouse_ids', None)
    can_print = None
    for f, ref, warehouse, capacity, unit, raw, requested_unit in db.session.execute(stmt):
        if f.line_id not in records:
            records[f.line_id] = RequestLine(f.line_id, f.entry_id, f.item_id, f.po_number,
                                             f.po_line, f.requested_qty,
                                             pallets=pallet_count(f.requested_qty, capacity, unit, raw, requested_unit))
        line = records[f.line_id]
        if f.source_line_id is not None:
            if warehouses is not None and warehouse not in warehouses:
                restricted.add(f.line_id)
                continue
            line.lots.append(Lot(f.position_id, f.receipt_id, f.location_id, f.allocated_qty,
                                 f.batch, f.mfg_date, f.exp_date, f.source_line_id))
            if ref and can_print is None:
                can_print = work._allowed(work.gl_access.require, actor, 'print')
            if ref and can_print:
                line.letter = ref
    for key in restricted:
        records[key].lots.clear()
        records[key].letter = None
    if records:
        return _output(records)
    # Older releases have no snapshot table entries. Results, never the new
    # cycle's request collection, identify the historical set of lines.
    stmt = (select(Result, L.operations_entry_id, L.item_id, PO.external_po_number, Entry.line_number,
                   Item.pallet_capacity, Item.stock_uom, ItemType.raw_material, L.celiac_uom)
        .select_from(Result).join(L, L.id == Result.line_id)
        .join(Entry, Entry.id == L.operations_entry_id).join(PO, PO.id == Entry.operations_order_id)
        .outerjoin(Item, Item.id == L.item_id)
        .outerjoin(ItemType, ItemType.id == Item.item_type_id)
        .where(Result.task_id == task.id, L.delivery_request_id == task.request_id)
        .order_by(L.id))
    bindings, new = {}, {}
    for result, entry, item, po, number, capacity, unit, raw, requested_unit in db.session.execute(stmt):
        key = result.line_id
        records[key] = RequestLine(key, entry, item, po, number, result.requested_qty,
            pallets=pallet_count(result.requested_qty, capacity, unit, raw, requested_unit))
        if result.booking_id and result.asn_id and result.action in ('NEW','EXISTING'):
            bindings[key] = (result.booking_id, result.asn_id, task.answered_at)
            if result.action == 'NEW':
                new[key] = records[key]
    _booking_lots(records, bindings, actor)
    if any(line.lots for line in new.values()):
        _letters(task, new, actor, {}, legacy=True)
    return _output(records)



# Preserve the original workbook XML, styles and ranges.
_ROW = re.compile(r'<row r="(\d+)"[^>]*>.*?</row>', re.S)
_CELL = re.compile(r'<c r="([A-M])\d+" s="(\d+)"/>')


@lru_cache(maxsize=1)
def _blank_assets(path, revision):
    # Cache only the shipped, empty form. ZipInfo is copied for each output,
    # since writestr changes offsets and sizes. User rows are never retained.
    with ZipFile(path) as source:
        parts = tuple((member, source.read(member)) for member in source.infolist())
    sheet = next(data for member, data in parts if member.filename == 'xl/worksheets/sheet1.xml').decode('utf-8')
    templates = {int(m[1]):m.group() for m in _ROW.finditer(sheet) if int(m[1]) >= 9}
    return parts, sheet, templates


def _write_data(sheet, templates, rows):
    last = 8 + len(rows)
    if not rows or last > 1048576:
        raise ValueError('Check the number of saved batches.')

    def render(number, values):
        def cell(m):
            col = m[1]
            tag = f'<c r="{col}{number}" s="{m[2]}"'
            v = values.get(col)
            if v is None:
                return tag + '/>'
            if col in 'BCHL':
                text = escape(str(v))
                return tag + ' t="inlineStr"><is><t xml:space="preserve">' + text + '</t></is></c>'
            return tag + f'><v>{v}</v></c>'
        base = templates[number if number <= 208 else 207 + (number % 2 == 0)]
        return _CELL.sub(cell, re.sub(r'^<row r="\d+"', f'<row r="{number}"', base))

    data = ''.join(render(n, values) for n, values in enumerate(rows, 9))
    end = sheet.index(templates[last + 1]) if last < 208 else sheet.index('</sheetData>')
    sheet = sheet[:sheet.index(templates[9])] + data + sheet[end:]
    if last > 208:
        for col in ('G','I'):
            sheet = sheet.replace(f'{col}9:{col}208"', f'{col}9:{col}{last}"')
        sheet = sheet.replace('A2:M208"', f'A2:M{last}"')
    return sheet.replace('B8:M33"', f'B8:M{max(33,last)}"')


def workbook(rows):
    stream = BytesIO()
    parts, blank, templates = _blank_assets(MASTER, MASTER.stat().st_mtime_ns)
    with ZipFile(stream, 'w') as target:
        for member, data in parts:
            if member.filename == 'xl/worksheets/sheet1.xml':
                data = _write_data(blank, templates, rows).encode('utf-8')
            elif member.filename == 'xl/workbook.xml' and len(rows) > 25:
                data = data.replace(b'$B$8:$M$33', f'$B$8:$M${8+len(rows)}'.encode())
            target.writestr(copy(member), data)
    stream.seek(0)
    return stream
