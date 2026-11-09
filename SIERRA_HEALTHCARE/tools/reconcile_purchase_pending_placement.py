"""Audit/repair historical PURCHASE inbound status against canonical placement lineage.

From project root (with local PostgreSQL development DATABASE_URL configured):

    python tools/reconcile_purchase_pending_placement.py         # DRY-RUN
    python tools/reconcile_purchase_pending_placement.py --apply # explicit write

No deletion; no additional movements, no notification/event creation, no
separate database, and no migrations. Unknown history stays untouched.
The default Pending page itself reads current eligible Unallocated Inventory and
will exclude completed rows independently of legacy status text.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

# Allow direct execution from the tools/ directory without installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app import create_app
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import (
    InboundReceipt, InboundReceiptBatch, InboundReceiptLine,
    INBOUND_SOURCE_PURCHASE, INBOUND_ALLOCATED, INBOUND_AWAITING_ALLOCATION,
    INBOUND_PARTIALLY_ALLOCATED,
)
from SIERRA_HEALTHCARE.app.modules.inventory.services import (
    unallocated_placement_state_for_batches, purchase_physical_placement_totals,
)
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


def evaluate(receipt, positions, placed_by_inventory):
    batches = [b for l in receipt.lines if int(l.good_qty or 0) > 0 for b in l.batches]
    good = sum(int(l.good_qty or 0) for l in receipt.lines)
    if not good:
        return 'ambiguous', 'No positive Good Qty', None
    if not batches or any(b.inventory_receipt_id is None for b in batches):
        return 'ambiguous', 'Incomplete BIGINT batch/Inventory lineage', None
    batch_total = sum(int(b.quantity or 0) for b in batches)
    if batch_total != good:
        return 'ambiguous', 'Receipt Good Qty does not match canonical batch total', None
    placed = sum(int(placed_by_inventory.get(int(b.inventory_receipt_id), 0)) for b in batches)
    source_on_hand = sum(int(positions.get(int(b.id), {}).get('on_hand_qty', 0)) for b in batches)
    if placed > good or placed < 0:
        return 'ambiguous', 'Canonical placement activity exceeds Good Qty', None
    if placed + source_on_hand > good:
        return 'ambiguous', 'Placement + remaining stock exceeds original Good Qty', None
    # Stock can leave Unallocated by transfer/delivery; never mark physically
    # complete solely because its source has become zero.
    if placed == 0 and source_on_hand < good:
        return 'ambiguous', 'Unallocated was consumed/moved without proven placement', None
    if placed == good:
        return 'completed', '', INBOUND_ALLOCATED
    if placed:
        return 'partial', '', INBOUND_PARTIALLY_ALLOCATED
    return 'pending', '', INBOUND_AWAITING_ALLOCATION


def run(batch_size, apply):
    summary = Counter(); ambiguous = []; last_id = 0
    while True:
        # Bounded keyset pagination, eager batch/line load, grouped queries.
        receipts = list(db.session.execute(
            select(InboundReceipt)
            .where(InboundReceipt.source_type == INBOUND_SOURCE_PURCHASE, InboundReceipt.id > last_id)
            .order_by(InboundReceipt.id).limit(batch_size)
            .options(selectinload(InboundReceipt.lines).selectinload(InboundReceiptLine.batches))
            .with_for_update(of=InboundReceipt) if apply else
            select(InboundReceipt)
            .where(InboundReceipt.source_type == INBOUND_SOURCE_PURCHASE, InboundReceipt.id > last_id)
            .order_by(InboundReceipt.id).limit(batch_size)
            .options(selectinload(InboundReceipt.lines).selectinload(InboundReceiptLine.batches))
        ).scalars())
        if not receipts:
            break
        last_id = int(receipts[-1].id)
        batches = [b for receipt in receipts for line in receipt.lines for b in line.batches]
        positions = unallocated_placement_state_for_batches([b.id for b in batches])
        movements = purchase_physical_placement_totals([b.inventory_receipt_id for b in batches if b.inventory_receipt_id is not None])
        for receipt in receipts:
            summary['inspected'] += 1
            state, reason, new_status = evaluate(receipt, positions, movements)
            if state == 'ambiguous':
                summary['ambiguous'] += 1
                ambiguous.append({'receipt_id': int(receipt.id), 'reason': reason})
            elif receipt.status == new_status:
                summary['already_correct'] += 1
            else:
                summary['would_change'] += 1
                summary['change_'+state] += 1
                if apply:
                    receipt.status = new_status
                    receipt.updated_at = utcnow()
                    summary['updated'] += 1
        if apply:
            db.session.commit()
        else:
            db.session.rollback()
    return {'mode': 'APPLY' if apply else 'DRY_RUN', **summary, 'ambiguous_records': ambiguous}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Explicitly update provable historical status only')
    parser.add_argument('--batch-size', type=int, default=100)
    parser.add_argument('--report', type=Path, help='Optional path for JSON report')
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 1000:
        parser.error('--batch-size must be 1–1000')
    app = create_app()
    with app.app_context():
        dialect = db.session.get_bind().dialect.name
        if dialect != 'postgresql':
            raise RuntimeError('Reconciliation requires the configured central PostgreSQL database')
        result = run(args.batch_size, args.apply)
        output = json.dumps(result, indent=2)
        print(output)
        if args.report:
            args.report.write_text(output + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
