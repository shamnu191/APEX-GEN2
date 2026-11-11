"""Stable numeric PO-line presentation without casting historical identifiers."""
from sqlalchemy import case, func

from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine


def po_line_ordering(*, descending=False):
    """Order digit-only labels by magnitude, then historical text, then blanks.

    Numeric labels may be zero-padded or longer than BIGINT. Comparing the
    significant digit count and then the digits gives exact numeric order with
    no cast, overflow, or change to the stored/displayed identifier. Original
    spelling and canonical row ID make equal numeric values deterministic.
    """
    label = func.btrim(func.coalesce(OperationsOrderLine.line_number, ""))
    numeric = label.op("~")("^[0-9]+$")
    digits = func.ltrim(label, "0")
    values = (
        case((numeric, 0), (label == "", 2), else_=1),
        case((numeric, func.length(digits)), else_=None),
        case((numeric, digits), else_=None).collate("C"),
        func.lower(label).collate("C"),
        label.collate("C"),
        OperationsOrderLine.id,
    )
    return tuple(value.desc() if descending else value.asc() for value in values)
