from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS,
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderLine,
)


@dataclass(frozen=True)
class PurchaseOrderLineQuantity:
    """Canonical internal quantity state for one immutable PO line.

    ``ordered_qty`` is the original persisted Purchase Order quantity.
    ``cancelled_qty`` includes only effective approved/direct cancellation
    actions. ``remaining_qty`` is therefore always Ordered - Cancelled and is
    independent of Supplier Review/Dispatch state.
    """

    purchase_order_line_id: int
    item_id: int
    item: Item | None
    ordered_qty: int
    cancelled_qty: int
    remaining_qty: int


@dataclass(frozen=True)
class SupplierOrderLine:
    """Current supplier-facing quantity for one immutable PO line."""

    purchase_order_line_id: int
    item_id: int
    item: Item
    ordered_qty: int
    cancelled_qty: int
    active_qty: int


@dataclass(frozen=True)
class SupplierOrderSnapshot:
    """Canonical current supplier-facing PO projection.

    Original PO quantities remain untouched in ``purchase_order_lines``.  This
    projection subtracts only effective approved/direct cancellation actions and
    therefore gives PDF, Email and Send the exact same active quantity basis.
    """

    purchase_order_id: int
    lines: tuple[SupplierOrderLine, ...]
    product_count: int
    original_qty: int
    cancelled_qty: int
    active_qty: int
    state_token: str

    @property
    def has_active_quantity(self) -> bool:
        return self.active_qty > 0 and self.product_count > 0



def current_po_line_quantities(
    purchase_order_id: int,
    *,
    purchase_order: PurchaseOrder | None = None,
    purchase_order_lines: list[PurchaseOrderLine] | tuple[PurchaseOrderLine, ...] | None = None,
    require_item: bool = False,
) -> tuple[PurchaseOrderLineQuantity, ...]:
    """Return canonical Ordered / effective Cancelled / Remaining per PO line.

    This is the shared quantity basis for internal Procurement display and the
    supplier-facing PDF/email projection.  Relationships remain keyed by the
    numeric ``purchase_order_line_id``. Pending/rejected cancellation requests
    are intentionally absent because only approved cancellation ACTION rows are
    aggregated.
    """
    po_id = int(purchase_order_id)
    if purchase_order is not None and int(getattr(purchase_order, "id", 0) or 0) != po_id:
        raise ValueError("Purchase Order identity is invalid.")

    if purchase_order_lines is not None:
        po_lines = list(purchase_order_lines)
    elif purchase_order is not None and getattr(purchase_order, "lines", None) is not None:
        po_lines = list(purchase_order.lines or [])
    else:
        po_lines = list(
            db.session.execute(
                select(PurchaseOrderLine)
                .where(PurchaseOrderLine.purchase_order_id == po_id)
                .options(joinedload(PurchaseOrderLine.item))
                .order_by(PurchaseOrderLine.id)
            ).scalars()
        )

    if not po_lines:
        return ()

    line_ids = [int(line.id) for line in po_lines]
    cancelled_map = {
        int(line_id): int(qty or 0)
        for line_id, qty in db.session.execute(
            select(
                PurchaseOrderCancellationAction.purchase_order_line_id,
                func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0),
            )
            .where(
                PurchaseOrderCancellationAction.purchase_order_line_id.in_(line_ids),
                PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
            )
            .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
        ).all()
    }

    item_map: dict[int, Item] = {}
    if require_item:
        item_ids = sorted({int(line.item_id) for line in po_lines})
        item_map = {
            int(item.id): item
            for item in db.session.execute(select(Item).where(Item.id.in_(item_ids))).scalars()
        }

    rows: list[PurchaseOrderLineQuantity] = []
    for line in po_lines:
        item = line.__dict__.get("item") or item_map.get(int(line.item_id))
        if require_item and item is None:
            raise ValueError("Purchase Order Product information is incomplete.")
        ordered = int(line.ordered_qty or 0)
        cancelled = max(0, int(cancelled_map.get(int(line.id), 0)))
        if cancelled > ordered:
            raise ValueError(
                f"Effective cancellation exceeds original ordered quantity for PO line {int(line.id)}."
            )
        rows.append(PurchaseOrderLineQuantity(
            purchase_order_line_id=int(line.id),
            item_id=int(line.item_id),
            item=item,
            ordered_qty=ordered,
            cancelled_qty=cancelled,
            remaining_qty=ordered - cancelled,
        ))
    return tuple(rows)

def current_supplier_order_snapshot(
    purchase_order_id: int,
    *,
    purchase_order: PurchaseOrder | None = None,
) -> SupplierOrderSnapshot:
    """Return active Supplier quantities from the centralized PostgreSQL data.

    Quantity formula per line:

        original ordered qty - total effective approved cancellation qty

    Rejected/Cannot-Cancel actions are excluded by ``APPROVED_CANCELLATION_ACTIONS``.
    Fully cancelled lines remain in relational history but are omitted from the
    supplier-facing ``lines`` tuple.
    """
    po_id = int(purchase_order_id)
    line_quantities = current_po_line_quantities(
        po_id, purchase_order=purchase_order, require_item=True
    )

    if not line_quantities:
        return SupplierOrderSnapshot(
            purchase_order_id=po_id,
            lines=(),
            product_count=0,
            original_qty=0,
            cancelled_qty=0,
            active_qty=0,
            state_token=sha256(f"{po_id}|empty".encode("utf-8")).hexdigest(),
        )

    active_lines: list[SupplierOrderLine] = []
    original_total = 0
    cancelled_total = 0
    active_total = 0
    token_parts = [str(po_id)]

    for line_qty in line_quantities:
        ordered = int(line_qty.ordered_qty)
        cancelled = int(line_qty.cancelled_qty)
        active = int(line_qty.remaining_qty)
        original_total += ordered
        cancelled_total += cancelled
        active_total += active
        token_parts.append(f"{line_qty.purchase_order_line_id}:{ordered}:{cancelled}:{active}")
        if active <= 0:
            continue
        active_lines.append(
            SupplierOrderLine(
                purchase_order_line_id=line_qty.purchase_order_line_id,
                item_id=line_qty.item_id,
                item=line_qty.item,
                ordered_qty=ordered,
                cancelled_qty=cancelled,
                active_qty=active,
            )
        )

    token = sha256("|".join(token_parts).encode("utf-8")).hexdigest()
    return SupplierOrderSnapshot(
        purchase_order_id=po_id,
        lines=tuple(active_lines),
        product_count=len(active_lines),
        original_qty=original_total,
        cancelled_qty=cancelled_total,
        active_qty=active_total,
        state_token=token,
    )
