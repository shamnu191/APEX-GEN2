"""Display both established Factory and customer references without remapping IDs."""

from sqlalchemy import select


def factory_order_references(po):
    link = getattr(po, "life_customer_order", None)
    return {"life_order_id": str(po.id), "life_po_number": po.po_ref,
        "customer_po_reference": getattr(po, "customer_po_reference", None),
        "customer_name": getattr(po, "factory_customer_name", None),
        "source_workspace": getattr(po, "factory_source_workspace", None),
        "source_instance": link.source_instance if link is not None else None}


def customer_reference_expression(po_id):
    """An indexed local relationship for report projections, never a PO match key."""
    from SIERRA_LIFE.app.independent.models import LifeCustomerOrder
    return (select(LifeCustomerOrder.customer_order_reference)
        .where(LifeCustomerOrder.purchase_order_id == po_id)
        .correlate_except(LifeCustomerOrder).scalar_subquery())
