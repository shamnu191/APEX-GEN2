"""Consume exact accepted Private/Cash allocation portions in the caller's transaction."""
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import (
    remaining_allocation, offer_outstanding, offer_physical_outstanding)


def consume_private_delivery(row, groups, *, error_type=ValueError):
    owners = {line.id: line for line in row.offer.lines}
    for group in groups:
        owner = owners[group['offer_line_id']]
        for selected in group['physical']:
            quantity = int(selected['qty'])
            for child in owner.allocation_lines:
                if child.inventory_allocation_id != selected['allocation_id']:
                    continue
                amount = min(quantity, remaining_allocation(child))
                child.issued_qty = int(child.issued_qty or 0) + amount
                quantity -= amount
                if not quantity:
                    break
            if quantity:
                raise error_type('The selected Private stock exceeds its current accepted allocation.')
        quantity = sum(int(entry['qty']) for entry in group['coverage'])
        if quantity > offer_outstanding(owner):
            raise error_type('The accepted Private coverage changed. Review the remaining delivery.')
        owner.delivered_coverage_qty = int(owner.delivered_coverage_qty or 0) + quantity
    db.session.flush()
    row.offer.requires_delivery_confirmation = any(offer_outstanding(line) or offer_physical_outstanding(line)
        for line in row.offer.lines if line.disposition == 'STOCK_PROPOSED')
    row.offer.updated_at = utcnow()
    db.session.flush()
