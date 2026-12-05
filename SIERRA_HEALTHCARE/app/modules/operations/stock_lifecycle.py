from apex_runtime.stock_booking_lifecycle import StockBookingLifecycle, RETURNED_MESSAGE
from collections import defaultdict
from sqlalchemy import select


class HealthcareStockBookingLifecycle(StockBookingLifecycle):
    def _verified_delivery(self, owner, lines):
        if not lines or sum(int(line.quantity) for line in lines) != int(owner.physical_delivery_qty):
            return False
        expected, actual = defaultdict(int), defaultdict(int)
        for group in owner.batch_allocations:
            for child in group.lines:
                # Releasing an allocation only releases its unissued balance.
                # Its already issued source remains permanent delivery proof.
                quantity = int(child.allocated_qty if group.status in ('ACTIVE', 'CONSUMED') else child.issued_qty or 0)
                if quantity:
                    expected[child.inventory_allocation_id] += quantity
        for line in lines:
            actual[line.inventory_receipt_location_id] += int(line.quantity)
        return expected == actual if expected else all(line.item_id == owner.actual_delivery_item_id for line in lines)

    def synchronize(self, transfer, *, actor_id=None, return_txn=None, repair=False):
        if transfer.status != 'Confirmed':
            return False
        rows = self.transfer_bookings(transfer.id)
        owners = {self._owner(row).id: self._owner(row) for row in rows}
        progress = any(int(child.issued_qty or 0) for owner in owners.values()
                       for group in owner.batch_allocations for child in group.lines)
        if not progress:
            return super().synchronize(transfer, actor_id=actor_id, return_txn=return_txn, repair=repair)
        from .delivery_progress import booking_outstanding, booking_physical_outstanding, cancel_outstanding_booking
        changed = False
        asn_ids = set()
        for owner in owners.values():
            lines = self.booking_lines([owner])
            actual, issued = defaultdict(int), defaultdict(int)
            for line in lines:
                actual[line.inventory_receipt_location_id] += int(line.quantity)
            for group in owner.batch_allocations:
                for child in group.lines:
                    if child.issued_qty:
                        issued[child.inventory_allocation_id] += int(child.issued_qty)
            if actual != issued:
                raise ValueError('Booking issued stock does not match its permanent physical delivery history.')
            returns = self.return_rows(lines)
            members = [row for row in rows if (row.fulfillment_owner_booking_id or row.id) == owner.id]
            if returns:
                state = 'RETURNED'
            elif booking_physical_outstanding(owner) == 0 and all(booking_outstanding(row) == 0 for row in members):
                state = 'DELIVERED'
            else:
                state = 'AWAITING_DELIVERY'
            for row in members:
                before = row.status
                if before == 'CANCELLED' and not returns:
                    continue
                if before == 'RETURNED' and state != 'RETURNED':
                    raise ValueError('A returned booking cannot be reopened through stock reconciliation.')
                if returns and before == 'AWAITING_DELIVERY':
                    actor = self.db.session.get(self.module('core.models').User, actor_id) if actor_id else None
                    cancel_outstanding_booking(actor, row,
                        'Confirmed Transfer Return closed the outstanding delivery commitment.',
                        action_kind='booking_return_remaining_released')
                if row.status != state:
                    row.status = state
                    row.updated_at = self.module('core.timezone').utcnow()
                    changed = True
                if state == 'DELIVERED':
                    row.delivered_at = row.delivered_at or transfer.confirmed_at
                    row.delivered_by = row.delivered_by or transfer.confirmed_by
                if before != state or return_txn:
                    self._audit(kind='operations_booking', record=row, before=before, after=state,
                        actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair,
                        quantity=sum(r.return_qty for r in returns if not return_txn or r.return_id == return_txn.id)
                            if returns else sum(line.quantity for line in transfer.lines), source_lines=lines)
                asn_ids.add(row.booking_header_id)
        self.db.session.flush()
        if self.asn_model is not None:
            for asn in self.db.session.scalars(select(self.asn_model).where(self.asn_model.id.in_(asn_ids)).order_by(self.asn_model.id)):
                changed = self._sync_asn(asn, actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair) or changed
        if transfer.delivery_request_id and return_txn:
            parent = self.db.session.get(self.module('modules.delivery_requests.models').DeliveryRequest, transfer.delivery_request_id)
            self._audit(kind='delivery_request', record=parent, before='DELIVERED', after='RETURNED',
                actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair,
                quantity=return_txn.total_quantity, source_lines=transfer.lines)
        self.db.session.flush()
        return changed


lifecycle = HealthcareStockBookingLifecycle("SIERRA_HEALTHCARE.app")
