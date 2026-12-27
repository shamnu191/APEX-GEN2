from __future__ import annotations

from dataclasses import dataclass

from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import scope_allows_operations_line


def order_request_owner_ids(user) -> tuple[int, ...]:
    """Requester IDs visible in the existing Order Request/My Orders workspace.

    Normal Staff preserves the current own-requester behavior. Salesman sees self;
    Supervisor sees self plus current direct Salesmen. Admin list/direct access is
    handled separately by the Order Request query/access check and is unrestricted.
    """
    scope = scope_for_user(user)
    if not scope.restricted:
        return (int(user.id),)
    if scope.sales_role == "SALESMAN":
        return (int(scope.user_id),)
    return tuple(dict.fromkeys((int(scope.user_id), *(int(value) for value in scope.direct_report_ids))))


def can_access_order_request(user, purchase_order) -> bool:
    if getattr(user, "is_admin", False):
        return True
    return int(getattr(purchase_order, "requester_id", 0) or 0) in set(order_request_owner_ids(user))


def visible_operations_request_lines(user, delivery_request, *, scope=None) -> tuple:
    """Return only Operations-rooted DRQ lines visible to ``user``.

    Staff/Admin retain the normal Operations scope, which is unrestricted once the
    page permission is granted. Sales users are filtered through the existing
    centralized Operations Sales scope service. Legacy Procurement-rooted lines are
    intentionally excluded from the Operations requester/status workspace.
    """
    scope = scope or scope_for_user(user)
    if str(getattr(delivery_request, "request_type", "PO_DELIVERY")) == "PRIVATE":
        requester_id = int(getattr(delivery_request, "requested_by_user_id", 0) or 0)
        if not scope.restricted or bool(getattr(user, "is_admin", False)):
            return tuple(getattr(delivery_request, "lines", ()))
        if scope.sales_role == "SALESMAN" and requester_id == int(scope.user_id or 0):
            return tuple(getattr(delivery_request, "lines", ()))
        allowed = {int(scope.user_id or 0), *(int(value) for value in scope.direct_report_ids)}
        return tuple(getattr(delivery_request, "lines", ())) if requester_id in allowed else ()
    rows = []
    for request_line in getattr(delivery_request, "lines", ()):
        operations_line = getattr(request_line, "operations_entry", None)
        if operations_line is None:
            continue
        if not scope_allows_operations_line(scope, operations_line):
            continue
        rows.append(request_line)
    return tuple(rows)


@dataclass(frozen=True)
class OperationsDeliveryRequestView:
    request: object
    lines: tuple
    require_active_po: bool = False

    @property
    def id(self) -> int:
        return int(self.request.id)

    @property
    def request_ref(self) -> str:
        return str(self.request.request_ref)

    @property
    def status(self) -> str:
        return str(self.request.status)

    @property
    def status_label(self) -> str:
        return str(self.request.status_label)

    @property
    def requested_by(self):
        return self.request.requested_by

    @property
    def created_at(self):
        return self.request.created_at

    @property
    def remarks(self):
        return self.request.remarks

    @property
    def request_type(self) -> str:
        return str(getattr(self.request, "request_type", "PO_DELIVERY"))

    @property
    def request_type_label(self) -> str:
        return str(getattr(self.request, "request_type_label", "PO Delivery"))

    @property
    def is_private(self) -> bool:
        return self.request_type == "PRIVATE"

    @property
    def is_po_delivery(self) -> bool:
        return self.request_type == "PO_DELIVERY"

    @property
    def is_celiac(self) -> bool:
        return self.request_type == "CELIAC"

    @property
    def celiac_area_name(self):
        return self.request.celiac_area_name

    @property
    def hospital_name(self):
        return self.request.hospital_name

    @property
    def delivery_location(self):
        return self.request.delivery_location

    @property
    def number_of_meals(self):
        return self.request.number_of_meals

    @property
    def number_of_breads(self):
        return self.request.number_of_breads

    @property
    def box_size(self):
        return self.request.box_size

    @property
    def box_size_label(self):
        return self.request.box_size_label

    @property
    def request_mode(self) -> str:
        return str(self.request.request_mode or "")

    @property
    def replacement_allowed(self):
        return self.request.replacement_allowed

    @property
    def effective_replacement_allowed(self) -> bool:
        return self.request.effective_replacement_allowed

    @property
    def replacement_allowed_label(self) -> str:
        return self.request.replacement_allowed_label

    @property
    def request_mode_label(self) -> str:
        return str(self.request.request_mode_label)

    @property
    def offer(self):
        return self.request.offer

    @property
    def booking_header(self):
        return self.request.booking_header

    @property
    def cancellation_reason(self) -> str:
        return str(self.request.cancellation_reason or "")

    @property
    def warehouse_rejection_reason(self) -> str | None:
        return self.request.warehouse_rejection_reason

    @property
    def warehouse_rejected_at(self):
        return self.request.warehouse_rejected_at

    @property
    def warehouse_rejected_by(self):
        return self.request.warehouse_rejected_by

    @property
    def cancelled_at(self):
        return self.request.cancelled_at

    @property
    def cancelled_by(self):
        return self.request.cancelled_by

    @property
    def total_proposed_qty(self) -> int:
        offer = self.request.offer
        if offer is None:
            return 0
        visible_ids = {int(row.id) for row in self.lines}
        return sum(int(row.proposed_qty or 0) for row in offer.lines if int(row.delivery_request_line_id) in visible_ids)

    @property
    def po_references(self) -> list[str]:
        values: list[str] = []
        for row in self.lines:
            op = row.operations_entry
            value = str(op.order.external_po_number if op is not None and op.order is not None else "").strip()
            if value and value not in values:
                values.append(value)
        return values

    @property
    def po_count(self) -> int:
        return len(self.po_references)

    @property
    def order_reference(self) -> str:
        values = self.po_references
        if not values:
            return "—"
        if len(values) == 1:
            return values[0]
        return f"{len(values)} POs"

    @property
    def product_count(self) -> int:
        return len(self.lines)

    @property
    def total_requested_qty(self) -> int:
        return sum(max(0, int(row.requested_qty or 0)) for row in self.lines)

    @property
    def salesman_display(self) -> str:
        if self.request_type == "CELIAC" and not self.lines:
            return getattr(self.request.requested_by, "username", None) or "—"
        if self.is_private:
            return getattr(self.request.requested_by, "username", None) or "—"
        values: list[str] = []
        for row in self.lines:
            op = row.operations_entry
            value = str(op.med_rep if op is not None else "").strip()
            if value and value not in values:
                values.append(value)
        return ", ".join(values) if values else "—"

    @property
    def supervisor_display(self) -> str:
        if self.is_private:
            return "—"
        values: list[str] = []
        for row in self.lines:
            op = row.operations_entry
            value = str(op.supervisor if op is not None else "").strip()
            if value and value not in values:
                values.append(value)
        return ", ".join(values) if values else "—"


def operations_delivery_request_view(user, delivery_request, *, scope=None) -> OperationsDeliveryRequestView:
    scope = scope or scope_for_user(user)
    return OperationsDeliveryRequestView(
        request=delivery_request, require_active_po=scope.restricted,
        lines=visible_operations_request_lines(user, delivery_request, scope=scope),
    )
