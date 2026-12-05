"""Delivery Request capacity guard beside the unchanged Sales PO quantities.

An unbilled Delivery Note is a separate delivery obligation. It narrows new
request/response capacity but is never posted as an invoice, booking or PO
Remaining deduction. The central query removes exact booking overlap first.
"""
from dataclasses import dataclass
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids


@dataclass(frozen=True)
class DeliveryPreparationQuantity:
    canonical: object
    delivery_note_committed_qty: int

    @property
    def canonical_bookable_qty(self):
        return int(self.canonical.bookable_qty)

    @property
    def bookable_qty(self):
        return self.canonical_bookable_qty - int(self.delivery_note_committed_qty)

    def __getattr__(self,name):
        # remaining_qty, invoice, booking and active hold values are the exact
        # original canonical snapshot; only the preparation guard differs.
        return getattr(self.canonical,name)


def preparation_quantity_snapshots_by_line_ids(line_ids,**kwargs):
    identities=sorted({int(value) for value in line_ids})
    canonical=tracking_quantity_snapshots_by_line_ids(identities,**kwargs)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    committed=additional_note_delivery_commitments_by_line_ids(identities)
    return {identity:DeliveryPreparationQuantity(snapshot,max(0,int(committed.get(identity,0))))
            for identity,snapshot in canonical.items()}
