"""Healthcare stock dimensions are local to the physical receipt.

The signed Life handover keeps its existing product identity and quantities.
Changing a selected flavour invalidates the receiving digest and evidence.
"""
from ..items.flavours import choices_for, serial, stock_name, stock_code


def line_choices(item_ids):
    return {key: [serial(row) for row in rows if row.is_active]
            for key, rows in choices_for(item_ids, active_only=False).items()}


def locked_choices(item_ids):
    return choices_for(item_ids, active_only=False, lock=True)


def selected(row, good, error):
    # A damage/shortage-only receipt has no physical stock position.
    value = row.get("flavour_id")
    if not good or value is None or value == "":
        return {}
    if (type(value) not in (int, str) or not str(value).isascii()
            or not str(value).isdigit() or len(str(value)) > 19
            or not 0 < int(value) < 2**63):
        raise error("Select a valid item flavour for the received batch.")
    return {"flavour_id": int(value)}


def labels(item, inventory):
    if not item:
        return dict(item_name=None, item_code=None)
    child = inventory.flavour if inventory is not None else None
    return dict(item_name=stock_name(item, child), item_code=stock_code(item, child))

