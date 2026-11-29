"""Warehouse-backed booking lifecycle, instantiated with one workspace only.

No engine, connection or cross-workspace write is created here. Callers retain
their existing transaction, authorization and physical Inventory services.
"""
from collections import defaultdict
from importlib import import_module

from sqlalchemy import select, or_, and_, func

RETURNED_MESSAGE = "This record has been returned and is available for reference only."


class StockBookingLifecycle:
    def __init__(self, namespace):
        if namespace not in ("SIERRA_HEALTHCARE.app", "SIERRA_LIFE.app"):
            raise ValueError("An explicit business workspace is required.")
        self.namespace = namespace

    def module(self, name):
        return import_module(self.namespace + "." + name)

    @property
    def db(self):
        return self.module("extensions").db

    @property
    def operations(self):
        return self.module("modules.operations.models")

    @property
    def movements(self):
        return self.module("modules.transfer_out.models")

    @property
    def asn_model(self):
        return self.module("modules.asn_booking.models").ASNBooking if self.namespace == "SIERRA_HEALTHCARE.app" else None

    def _owner(self, booking):
        return booking.fulfillment_owner_booking if booking.fulfillment_owner_booking_id else booking

    def transfer_bookings(self, transfer_id):
        """Use only FK ownership; generic references and batch text never match."""
        B = self.operations.OperationsBooking
        T = self.movements.TransferOutLine
        P = self.movements.TransferOutReplacementOriginalLine
        ids = set(self.db.session.scalars(select(B.id).where(B.transfer_out_id == transfer_id)))
        ids.update(self.db.session.scalars(select(T.operations_booking_id).where(T.transfer_out_id == transfer_id, T.operations_booking_id.is_not(None))))
        ids.update(self.db.session.scalars(select(P.operations_booking_id).where(P.transfer_out_id == transfer_id, P.operations_booking_id.is_not(None))))
        return list(self.db.session.scalars(select(B).where(or_(B.id.in_(ids), B.fulfillment_owner_booking_id.in_(ids))).order_by(B.id))) if ids else []

    def lock_transfer_context(self, transfer_id):
        """Match delivery's request/ASN -> header -> booking -> PO lock order.

        Acquire these before the Transfer Out and Inventory source locks so a
        return cannot deadlock an ASN update or an in-flight delivery retry.
        """
        session = self.db.session
        B, H = self.operations.OperationsBooking, self.operations.OperationsBookingHeader
        D = self.module("modules.delivery_requests.models").DeliveryRequest
        T = self.movements.TransferOut
        rows = self.transfer_bookings(transfer_id)
        headers = sorted({b.booking_header_id for b in rows if b.booking_header_id})
        request_ids = set(session.scalars(select(H.source_delivery_request_id).where(H.id.in_(headers), H.source_delivery_request_id.is_not(None))))
        transfer_identity = session.execute(select(T.delivery_request_id, T.source_type, T.source_record_id).where(T.id == transfer_id)).one_or_none()
        private_id = transfer_identity.delivery_request_id if transfer_identity else None
        if not private_id and transfer_identity and transfer_identity.source_type == "Other":
            # Lock a potential historical parent before the movement. Ownership
            # still requires the exact audit and source proof in repair below.
            private_id = transfer_identity.source_record_id
        if private_id:
            request_ids.add(private_id)
        list(session.scalars(select(D).where(D.id.in_(request_ids)).order_by(D.id).with_for_update().execution_options(populate_existing=True)))
        A = self.asn_model
        asn_ids = list(session.scalars(select(A.id).where(A.id.in_(headers)).order_by(A.id).with_for_update())) if A is not None else []
        list(session.scalars(select(H).where(H.id.in_(headers)).order_by(H.id).with_for_update().execution_options(populate_existing=True)))
        # ASN header mutations serialize all its children. Ordinary independent
        # bookings sharing a display reference keep their own state.
        ids = {b.id for b in rows}
        rows = list(session.scalars(select(B).where(or_(B.id.in_(ids), B.booking_header_id.in_(asn_ids))).order_by(B.id).with_for_update().execution_options(populate_existing=True)))
        L = self.operations.OperationsOrderLine
        list(session.scalars(select(L.id).where(L.id.in_({b.operations_entry_id for b in rows})).order_by(L.id).with_for_update()))
        return rows

    def booking_lines(self, bookings):
        owners = {self._owner(b).id: self._owner(b) for b in bookings}
        if not owners:
            return []
        T = self.movements.TransferOutLine
        P = self.movements.TransferOutReplacementOriginalLine
        transfer_ids = {b.transfer_out_id for b in owners.values() if b.transfer_out_id}
        candidates = list(self.db.session.scalars(select(T).where(or_(T.operations_booking_id.in_(owners), T.replacement_pair.has(P.operations_booking_id.in_(owners)), T.transfer_out_id.in_(transfer_ids))).order_by(T.id)))
        by_transfer = {b.transfer_out_id: b.id for b in owners.values() if b.transfer_out_id}
        result = []
        for line in candidates:
            explicit = line.operations_booking_id or (line.replacement_pair.operations_booking_id if line.replacement_pair else None)
            owner_id = explicit or by_transfer.get(line.transfer_out_id)
            if owner_id in owners and line.transfer_out.status == "Confirmed":
                result.append(line)
        return result

    def booking_line_predicate(self):
        B, L = self.operations.OperationsBooking, self.movements.TransferOutLine
        P = self.movements.TransferOutReplacementOriginalLine
        from sqlalchemy.orm import aliased
        owner = aliased(B, name="lifecycle_physical_owner")
        inherited = select(owner.transfer_out_id).where(owner.id == B.fulfillment_owner_booking_id).correlate(B).scalar_subquery()
        transfer_id = func.coalesce(B.transfer_out_id, inherited)
        owner_id = func.coalesce(B.fulfillment_owner_booking_id, B.id)
        pair_owner = select(P.operations_booking_id).where(P.id == L.replacement_pair_id).correlate(L).scalar_subquery()
        explicit_owner = func.coalesce(L.operations_booking_id, pair_owner)
        return or_(explicit_owner == owner_id, and_(explicit_owner.is_(None), L.transfer_out_id == transfer_id))

    def returned_quantity_expression(self):
        B = self.operations.OperationsBooking
        T, L, R, RL = self.movements.TransferOut, self.movements.TransferOutLine, self.movements.TransferOutReturn, self.movements.TransferOutReturnLine
        return (select(func.coalesce(func.sum(RL.return_qty), 0)).join(R, R.id == RL.return_id)
                .join(L, L.id == RL.transfer_out_line_id).join(T, T.id == L.transfer_out_id)
                .where(R.status == "Confirmed", T.status == "Confirmed", self.booking_line_predicate()).correlate(B).scalar_subquery())

    def delivered_quantity_expression(self):
        B, T, L = self.operations.OperationsBooking, self.movements.TransferOut, self.movements.TransferOutLine
        return (select(func.coalesce(func.sum(L.quantity), 0)).join(T, T.id == L.transfer_out_id)
                .where(T.status == "Confirmed", self.booking_line_predicate()).correlate(B).scalar_subquery())

    def return_rows(self, lines):
        R, L = self.movements.TransferOutReturn, self.movements.TransferOutReturnLine
        ids = [line.id for line in lines]
        return list(self.db.session.scalars(select(L).join(R, R.id == L.return_id).where(L.transfer_out_line_id.in_(ids), R.status == "Confirmed").order_by(R.confirmed_at, R.id, L.id))) if ids else []

    def booking_returned(self, booking):
        return booking.status == "RETURNED" or bool(self.return_rows(self.booking_lines([booking])))

    def guard_booking(self, booking):
        A = self.asn_model
        parent_status = self.db.session.scalar(select(A.status).where(A.id == booking.booking_header_id)) if A is not None else None
        if A is not None:
            model = self.module('modules.asn_booking.models')
            if parent_status in model.RELEASED_STATES:
                raise self.module('modules.operations.booking_services').BookingValidationError(model.CLOSED_MESSAGE)
        parent_returned = parent_status == 'Returned'
        if parent_returned or self.booking_returned(booking):
            raise self.module("modules.operations.booking_services").BookingValidationError(RETURNED_MESSAGE)

    def guard_asn(self, asn):
        if self.asn_model is not None:
            model = self.module('modules.asn_booking.models')
            if asn.status in model.RELEASED_STATES:raise ValueError(model.CLOSED_MESSAGE)
        B = self.operations.OperationsBooking
        rows = self.db.session.scalars(select(B).where(B.booking_header_id == asn.id))
        if asn.status == "Returned" or any(self.booking_returned(b) for b in rows):
            raise ValueError(RETURNED_MESSAGE)

    def request_returned(self, request):
        B, H = self.operations.OperationsBooking, self.operations.OperationsBookingHeader
        DL = self.module("modules.delivery_requests.models").DeliveryRequestLine
        rows = list(self.db.session.scalars(select(B).outerjoin(H, H.id == B.booking_header_id).outerjoin(DL, DL.id == B.source_delivery_request_line_id).where(or_(H.source_delivery_request_id == request.id, DL.delivery_request_id == request.id))))
        if any(self.booking_returned(b) for b in rows):
            return True
        T = self.movements.TransferOut
        transfers = list(self.db.session.scalars(select(T).where(T.delivery_request_id == request.id, T.status == "Confirmed")))
        return any(self.return_rows(t.lines) for t in transfers)

    def guard_request(self, request):
        if self.request_returned(request):
            raise ValueError(RETURNED_MESSAGE)

    def bind_delivery(self, booking, transfer):
        """Record exact physical owner while the canonical delivery is uncommitted."""
        owner = self._owner(booking)
        for line in transfer.lines:
            if line.operations_booking_id not in (None, owner.id):
                raise ValueError("Transfer Out line belongs to a different booking.")
            line.operations_booking_id = owner.id
        self.db.session.flush()

    def _verified_delivery(self, owner, lines):
        if not lines or sum(int(line.quantity) for line in lines) != int(owner.physical_delivery_qty):
            return False
        expected, actual = defaultdict(int), defaultdict(int)
        for group in owner.batch_allocations:
            if group.status in ("ACTIVE", "CONSUMED"):
                for row in group.lines:
                    expected[row.inventory_allocation_id] += int(row.allocated_qty)
        for row in lines:
            actual[row.inventory_receipt_location_id] += int(row.quantity)
        if expected:
            return expected == actual
        return all(line.item_id == owner.actual_delivery_item_id for line in lines)

    def _audit(self, *, kind, record, before, after, actor_id, transfer, return_txn=None, repair=False, quantity=0, source_lines=()):
        self.module("core.audit").add_audit_event(
            module="asn_booking" if kind == "asn_booking" else "operations" if kind == "operations_booking" else "delivery_requests",
            action="stock_movement_reconciled" if repair else "stock_return_synchronized" if return_txn else "stock_delivery_synchronized",
            summary=f"{getattr(record, 'asn_number', None) or getattr(record, 'booking_ref', None) or getattr(record, 'request_ref', '')}: {before} → {after}.",
            entity_type=kind, entity_id=record.id,
            reference=getattr(record, "asn_number", None) or getattr(record, "booking_ref", None) or getattr(record, "request_ref", None),
            actor_id=actor_id,
            metadata={"before": {"status": before}, "after": {"status": after},
                      "transfer_out_id": transfer.id, "transfer_ref": transfer.transfer_ref,
                      "transfer_return_id": return_txn.id if return_txn else None,
                      "return_ref": return_txn.return_ref if return_txn else None,
                      "return_remarks": return_txn.reason if return_txn else None,
                      "quantity": int(quantity),
                      "delivered_qty": sum(int(line.quantity) for line in source_lines),
                      "returned_qty": sum(int(line.return_qty) for line in self.return_rows(source_lines)),
                      "movement_date": str(return_txn.confirmed_at if return_txn else transfer.transfer_date),
                      "movement_actor_id": return_txn.confirmed_by if return_txn else transfer.confirmed_by,
                      "repair": repair})

    def _sync_asn(self, asn, *, actor_id, transfer, return_txn=None, repair=False):
        B = self.operations.OperationsBooking
        rows = list(self.db.session.scalars(select(B).where(B.booking_header_id == asn.id).order_by(B.id).with_for_update().execution_options(populate_existing=True)))
        previous = asn.status
        # Maintenance never reopens an unsuccessful historical ASN. An actual
        # authorized return can still synchronize Returned on a legacy partial
        # delivery; both states stay read-only and the closure audit is retained.
        if previous in self.module('modules.asn_booking.models').RELEASED_STATES and return_txn is None:return False
        if any(self.booking_returned(b) for b in rows):
            # A returned ASN is closed. Cancel only its own unissued commitments;
            # confirmed issues and independent booking/holding owners remain intact.
            canonical = self.module("modules.operations.booking_services")
            for b in rows:
                if b.status == "AWAITING_DELIVERY" and not b.transfer_out_id:
                    canonical._cancel_single_booking(booking_id=b.id, actor_id=actor_id,
                        reason="ASN closed by confirmed Transfer Return; remaining undelivered commitment released.")
            asn.status = "Returned"
        elif rows and all(b.status == "DELIVERED" and self._verified_delivery(self._owner(b), self.booking_lines([b])) for b in rows):
            asn.status = "Delivered"
        if asn.status != previous or (return_txn and asn.status == "Returned"):
            sources = self.booking_lines(rows)
            quantity = (sum(r.return_qty for r in self.return_rows(sources) if not return_txn or r.return_id == return_txn.id)
                        if asn.status == "Returned" else sum(line.quantity for line in sources))
            self._audit(kind="asn_booking", record=asn, before=previous, after=asn.status, actor_id=actor_id,
                        transfer=transfer, return_txn=return_txn, repair=repair, quantity=quantity, source_lines=sources)
            return True
        return False

    def synchronize(self, transfer, *, actor_id=None, return_txn=None, repair=False):
        """Synchronize within the caller's movement transaction; never commit here."""
        if transfer.status != "Confirmed":
            return False
        changed = self._repair_private_link(transfer)
        rows = self.transfer_bookings(transfer.id)
        owners = {self._owner(b).id: self._owner(b) for b in rows}
        asn_ids = set()
        for owner in owners.values():
            lines = [line for line in self.booking_lines([owner]) if line.transfer_out_id == transfer.id]
            returns = self.return_rows(lines)
            applicable = [r for r in returns if not return_txn or r.return_id == return_txn.id]
            if return_txn and not applicable:
                continue
            complete = self._verified_delivery(owner, lines)
            if not complete:
                raise ValueError("Booking delivery evidence is incomplete or contradictory; status reconciliation needs review.")
            state = "RETURNED" if returns else "DELIVERED"
            members = [b for b in rows if b.id == owner.id or b.fulfillment_owner_booking_id == owner.id]
            for b in members:
                before = b.status
                if before == "RETURNED" and state != "RETURNED":
                    raise ValueError("Returned booking is missing confirmed return evidence; no state was changed.")
                if before != state:
                    b.status = state
                    b.delivered_at = b.delivered_at or transfer.confirmed_at
                    b.delivered_by = b.delivered_by or transfer.confirmed_by
                    b.updated_at = self.module("core.timezone").utcnow()
                    changed = True
                # Each distinct committed return contributes its own audit event.
                if before != state or return_txn:
                    self._audit(kind="operations_booking", record=b, before=before, after=state,
                                actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair,
                                quantity=sum(r.return_qty for r in applicable) if returns else sum(l.quantity for l in lines), source_lines=lines)
                asn_ids.add(b.booking_header_id)
            for group in owner.batch_allocations:
                if group.status == "ACTIVE":
                    group.status = "CONSUMED"
                    group.consumed_transfer_out_id = transfer.id
                    changed = True
            for line in lines:
                if line.operations_booking_id is None:
                    line.operations_booking_id = owner.id
                    changed = True
        self.db.session.flush()
        A = self.asn_model
        if A is not None:
            for asn in self.db.session.scalars(select(A).where(A.id.in_(asn_ids)).order_by(A.id)):
                changed = self._sync_asn(asn, actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair) or changed
        if transfer.delivery_request_id and return_txn:
            D = self.module("modules.delivery_requests.models").DeliveryRequest
            parent = self.db.session.get(D, transfer.delivery_request_id)
            self._audit(kind="delivery_request", record=parent, before="RETURNED" if any(r.return_id != return_txn.id for r in self.return_rows(transfer.lines)) else "DELIVERED",
                        after="RETURNED", actor_id=actor_id, transfer=transfer, return_txn=return_txn, repair=repair, quantity=return_txn.total_quantity, source_lines=transfer.lines)
        self.db.session.flush()
        return changed

    def history(self, bookings=(), *, request_id=None, user=None):
        """Visible source lines only. Callers pass already-authorized bookings."""
        if user is not None:
            can_access = self.module("modules.operations.sales_scope").can_access_operations_line
            bookings = [b for b in bookings if can_access(user, b.operations_entry) and
                        all(can_access(user, member.operations_entry) for member in [self._owner(b), *self._owner(b).fulfillment_members])]
        lines = self.booking_lines(bookings)
        if request_id is not None:
            T, L = self.movements.TransferOut, self.movements.TransferOutLine
            lines += list(self.db.session.scalars(select(L).join(T, T.id == L.transfer_out_id).where(T.delivery_request_id == request_id, T.status == "Confirmed")))
        lines = list({line.id: line for line in lines}.values())
        returns = self.return_rows(lines)
        if not returns:
            return {"entries": [], "delivered_qty": 0, "returned_qty": 0, "remaining_delivered_qty": 0}
        by_transfer, by_return = defaultdict(list), defaultdict(list)
        for line in lines:
            by_transfer[line.transfer_out_id].append(line)
        for row in returns:
            by_return[row.return_id].append(row)
        date_format = self.module("core.timezone").format_business_datetime
        entries = []
        for group in by_return.values():
            txn = group[0].return_transaction
            transfer = txn.transfer_out
            delivered = sum(line.quantity for line in by_transfer[transfer.id])
            cumulative = sum(row.return_qty for row in returns if row.original_transfer_line.transfer_out_id == transfer.id)
            actor = txn.confirmer or txn.creator
            entries.append({"id": str(txn.id), "transfer_out_id": str(transfer.id), "transfer_ref": transfer.transfer_ref,
                            "return_ref": txn.return_ref, "delivery_date": transfer.transfer_date.isoformat(),
                            "return_date": date_format(txn.confirmed_at or txn.created_at),
                            "delivered_qty": int(delivered), "returned_qty": int(sum(row.return_qty for row in group)),
                            "cumulative_returned_qty": int(cumulative), "remaining_delivered_qty": max(0, int(delivered - cumulative)),
                            "returned_by": actor.username if actor else "System",
                            "remarks": txn.reason if (txn.reason or "").strip() else "No return remarks recorded."})
        delivered = sum(line.quantity for line in lines)
        returned = sum(row.return_qty for row in returns)
        return {"entries": entries, "delivered_qty": int(delivered), "returned_qty": int(returned),
                "remaining_delivered_qty": max(0, int(delivered - returned))}

    def request_history(self, request, user):
        request = getattr(request, "request", request)
        visible = self.module("modules.delivery_requests.access").visible_operations_request_lines(user, request)
        B = self.operations.OperationsBooking
        rows = list(self.db.session.scalars(select(B).where(B.source_delivery_request_line_id.in_([line.id for line in visible]))))
        private_id = request.id if request.is_private and len(visible) == len(request.lines) else None
        return self.history(rows, request_id=private_id, user=user)

    def _repair_private_link(self, transfer):
        if transfer.delivery_request_id or transfer.source_type != "Other" or not transfer.source_record_id:
            return False
        D = self.module("modules.delivery_requests.models").DeliveryRequest
        Audit = self.module("core.models").AuditEvent
        parent = self.db.session.get(D, transfer.source_record_id)
        if parent is None or not parent.is_private:
            return False
        proof = list(self.db.session.scalars(select(Audit).where(Audit.entity_type == "delivery_request", Audit.entity_id == parent.id,
                                                              Audit.action == "private_delivery_request_fulfilled")))
        if not any(str((event.event_metadata or {}).get("transfer_out_id")) == str(transfer.id) for event in proof):
            return False
        expected, actual = defaultdict(int), defaultdict(int)
        for offer_line in (parent.offer.lines if parent.offer else []):
            for line in offer_line.allocation_lines:
                expected[line.inventory_allocation_id] += int(line.allocated_qty)
        for line in transfer.lines:
            actual[line.inventory_receipt_location_id] += int(line.quantity)
        if not expected or expected != actual:
            raise ValueError("Historical Private delivery source proof needs review.")
        transfer.delivery_request_id = parent.id
        return True

    def reconcile_batch(self, *, limit=100, after_id=0):
        T = self.movements.TransferOut
        ids = list(self.db.session.scalars(select(T.id).where(T.id > after_id, T.status == "Confirmed").order_by(T.id).limit(limit)))
        result = {"checked": len(ids), "corrected": 0, "needs_review": [], "next_id": ids[-1] if ids else 0}
        for identity in ids:
            try:
                with self.db.session.begin_nested():
                    self.lock_transfer_context(identity)
                    transfer = self.db.session.scalar(select(T).where(T.id == identity).with_for_update().execution_options(populate_existing=True))
                    repaired = self._repair_private_link(transfer)
                    repaired = self.synchronize(transfer, repair=True) or repaired
                    if repaired:
                        result["corrected"] += 1
            except ValueError:
                result["needs_review"].append(str(identity))
        return result
