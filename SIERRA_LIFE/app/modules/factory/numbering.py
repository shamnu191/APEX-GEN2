"""Life's existing independent PO counter and original customer identity.

This module allocates on the caller's Life PostgreSQL connection. It does not
connect to Healthcare, commit, renumber historical records or allocate for a
mapped retry. Integration owns the signed event and canonical mapping checks.
"""
from datetime import date

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.independent.database import target

PO_PREFIX = "PO"
PO_PAD = 6
PO_SCOPE_DATE = date(1970, 1, 1)
# The existing reference_counters.last_value is PostgreSQL INTEGER.
MAX_COUNTER = 2147483647


def _require_life():
    if target() != "life":
        raise ValueError("Factory PO numbering belongs to Sierra Life.")


def allocate_factory_po_reference(conn):
    """Reserve the next unoccupied PO-###### using the established counter.

    PostgreSQL's UPSERT locks the unique prefix/scope counter until the caller
    commits, serializing simultaneous new orders. The existing PO unique
    constraint remains the final authority. Occupied historical numbers are
    skipped without resetting or inferring a new sequence from visible POs.
    """
    _require_life()
    from SIERRA_LIFE.app.core.models import ReferenceCounter
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
    counter = ReferenceCounter.__table__
    while True:
        number = conn.execute(insert(counter).values(prefix=PO_PREFIX,
            business_date=PO_SCOPE_DATE, last_value=1)
            .on_conflict_do_update(constraint="uq_reference_counter_prefix_date",
                set_={"last_value": counter.c.last_value + 1, "updated_at": utcnow()},
                where=counter.c.last_value < MAX_COUNTER)
            .returning(counter.c.last_value)).scalar_one_or_none()
        if number is None:
            raise ValueError("The Factory PO number sequence is exhausted.")
        reference = f"{PO_PREFIX}-{int(number):0{PO_PAD}d}"
        if conn.scalar(select(PurchaseOrder.id).where(PurchaseOrder.po_ref == reference).limit(1)) is None:
            return reference


def ensure_customer_order_identity(session, po_id, source_instance, source_po_id, customer_ref):
    """Register one canonical source PO against one local parent; never rename.

    Replayed or updated signed events return the existing identity. The local
    parent is selected through IntercompanyMapping, not a display number.
    """
    _require_life()
    from SIERRA_LIFE.app.core.audit import add_audit_event
    from SIERRA_LIFE.app.independent.models import IntercompanyMapping, LifeCustomer, LifeCustomerOrder
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
    conn = session.connection()
    mapped = conn.scalar(select(IntercompanyMapping.local_id).where(
        IntercompanyMapping.origin_instance == str(source_instance),
        IntercompanyMapping.table_name == "purchase_orders",
        IntercompanyMapping.external_id == int(source_po_id)))
    if mapped is None or int(mapped) != int(po_id):
        raise ValueError("The customer PO does not match the canonical Sierra Life order mapping.")
    if not isinstance(customer_ref, str) or not customer_ref.strip() or len(customer_ref) > 120:
        raise ValueError("The original Customer PO Reference is missing or invalid.")
    existing = session.scalar(select(LifeCustomerOrder).where(LifeCustomerOrder.purchase_order_id == int(po_id)))
    if existing is not None:
        if existing.source_instance != str(source_instance) or existing.customer_order_reference != customer_ref:
            raise ValueError("The incoming PO identity differs from the saved Customer PO Reference; existing references were preserved.")
        return existing
    customer_table = LifeCustomer.__table__
    conn.execute(insert(customer_table).values(customer_code="SIERRA-HEALTHCARE",
        name="Sierra Healthcare", intercompany=True, active=True, created_at=utcnow())
        .on_conflict_do_nothing(index_elements=[customer_table.c.customer_code]))
    customer_id = conn.scalar(select(customer_table.c.id).where(customer_table.c.customer_code == "SIERRA-HEALTHCARE"))
    result = LifeCustomerOrder(customer_id=customer_id, purchase_order_id=int(po_id),
        customer_order_reference=customer_ref, source_instance=str(source_instance))
    session.add(result)
    session.flush()
    internal = conn.scalar(select(PurchaseOrder.po_ref).where(PurchaseOrder.id == int(po_id)))
    add_audit_event(module="factory", action="factory_order_references_registered",
        summary=f"{internal}: Customer PO Reference {customer_ref} registered.",
        entity_type="purchase_order", entity_id=int(po_id), reference=internal,
        metadata={"life_order_id": str(po_id), "life_po_number": internal,
            "customer_po_reference": customer_ref, "source_workspace": "healthcare",
            "source_instance": str(source_instance), "source_purchase_order_id": str(source_po_id)})
    return result
