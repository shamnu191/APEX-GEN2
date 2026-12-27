"""Local warehouse corrections. No stock writes, remote calls or cross-database keys."""
from hashlib import sha256
from hmac import compare_digest
import json
import re

from sqlalchemy import select

from .business_dates import batch_dates

MAX_QUANTITY = 9223372036854775807


class StaleBatch(ValueError):
    pass


def snapshot(batch):
    return dict(id=str(batch.id), batch_number=batch.batch_number, mfg_date=batch.mfg_date.isoformat(),
                exp_date=batch.exp_date.isoformat(), qty=int(batch.qty if hasattr(batch, 'qty') else batch.quantity))


def validate(rows, original, *, limit=100, preserve_dates=True):
    """Warehouse receipt/stock quantities are integer multiples of the recorded unit."""
    before = snapshot(original)
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError(f'Enter between 1 and {limit} batches for this correction.')
    results, seen = [], set()
    for index, raw in enumerate(rows, 1):
        if not isinstance(raw, dict) or set(raw) != {'batch_number', 'mfg_date', 'exp_date', 'qty'}:
            raise ValueError(f'Batch {index} needs a batch number, quantity, MFG and EXP only.')
        name = raw['batch_number']
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 128 or re.search(r'[\x00-\x1f\x7f]', name):
            raise ValueError(f'Batch {index} needs a single-line number of up to 128 characters.')
        quantity = str(raw['qty']).strip()
        if not re.fullmatch('[0-9]{1,19}', quantity) or not 0 < int(quantity) <= MAX_QUANTITY:
            raise ValueError(f'Batch {index} needs a positive whole quantity in the receipt unit.')
        previous = original if preserve_dates and index == 1 else None
        try:
            if not all(isinstance(raw[key], str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', raw[key])
                       for key in ('mfg_date', 'exp_date')):
                raise ValueError('Enter valid MFG and EXP dates.')
            mfg, exp = batch_dates(raw['mfg_date'], raw['exp_date'],
                                   old_mfg=getattr(previous, 'mfg_date', None),
                                   old_exp=getattr(previous, 'exp_date', None))
        except ValueError as exc:
            raise ValueError(f'Batch {index} — {exc}') from None
        key = (name.strip(), mfg, exp)
        if key in seen:
            raise ValueError(f'Batch {index} repeats a batch and dates. Combine the quantities.')
        seen.add(key)
        results.append(dict(batch_number=key[0], mfg_date=mfg, exp_date=exp, qty=int(quantity)))
    delta = sum(r['qty'] for r in results) - before['qty']
    if delta:
        problem = 'short by' if delta < 0 else 'over by'
        raise ValueError(f"Expected {before['qty']:,}. The split is {problem} {abs(delta):,}.")
    if len(results) == 1 and all(getattr(original, k) == results[0][k] for k in ('batch_number','mfg_date','exp_date')):
        raise ValueError('No batch details changed.')
    return results


def history(session, model, batches):
    """Latest immutable revision for each batch in a single indexed query."""
    ids = [b.id for b in batches]
    if not ids:
        return {}
    stmt = (select(model.batch_id, model.root_id, model.id).where(model.batch_id.in_(ids))
            .distinct(model.batch_id).order_by(model.batch_id, model.id.desc()))
    return {row.batch_id: row for row in session.execute(stmt)}


def version(shipment, lines, batches, revisions, *, incoming=False, receipts=()):
    if incoming:
        context = ['incoming', shipment.status, shipment.physical_status, shipment.route_version,
                   shipment.receiving_version, shipment.warehouse_id, shipment.source_route_id, shipment.manifest_sha256]
    else:
        context = ['life', shipment.status, shipment.is_active, shipment.arrival_route_version, shipment.arrival_workspace,
                   sorted((r.id, r.shipment_line_batch_id, r.received_qty) for r in receipts)]
    value = [shipment.id, context,
             sorted((line.id, line.quantity, line.source_line_id, line.destination_item_id, line.mapping_version)
                    if incoming else (line.id, line.shipped_qty, line.item_id, line.dispatch_line_id, line.purchase_order_line_id)
                    for line in lines),
             [[b.line_id if incoming else b.shipment_line_id, snapshot(b),
               b.source_batch_id if incoming else b.ready_dispatch_allocation_id,
               revisions[b.id].id if b.id in revisions else None] for b in sorted(batches, key=lambda row: row.id)]]
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def check(expected, actual):
    if not isinstance(expected, str) or not expected.isascii() or not compare_digest(expected, actual):
        raise StaleBatch('Batch details or receiving progress changed. Reopen this receipt and review the latest batches.')


def save_rows(session, revision, original, rows, revisions, *, actor_id, at, reason, incoming=False):
    """The first output retains its ID. Children link to the immediate parent and original root."""
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 1000 or '\x00' in reason:
        raise ValueError('Enter a correction reason of up to 1,000 characters.')
    before = snapshot(original)
    root_id = revisions[original.id].root_id if original.id in revisions else original.id
    outputs = [original]
    for i, values in enumerate(rows):
        if not i:
            batch = original
        elif incoming:
            # Keep the unique source ID and the signed snapshot solely on their original row.
            batch = type(original)(line_id=original.line_id, created_by=actor_id)
        else:
            batch = type(original)(shipment_line_id=original.shipment_line_id,
                                   ready_dispatch_allocation_id=original.ready_dispatch_allocation_id)
        for key in ('batch_number','mfg_date','exp_date'):
            setattr(batch, key, values[key])
        if incoming:
            batch.quantity = values['qty']
        else:
            batch.qty = values['qty']
            batch.updated_at = at
        if i:
            session.add(batch)
            outputs.append(batch)
    session.flush()
    links = [revision(parent_id=original.id, root_id=root_id, batch_id=b.id, actor_id=actor_id, corrected_at=at)
             for b in outputs]
    session.add_all(links)
    session.flush()
    return dict(before=before, after=[dict(snapshot(b), revision_id=str(link.id)) for b, link in zip(outputs, links)],
                root_batch_id=str(root_id), selected_batch_id=str(original.id), corrected_at=at.isoformat(),
                actor_id=str(actor_id), reason=reason.strip())

