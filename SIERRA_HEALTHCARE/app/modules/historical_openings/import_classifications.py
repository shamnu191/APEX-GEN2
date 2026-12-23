"""Canonical, batched classification lookup for Sales PO Excel uploads.

This is called during preview and again inside the final import transaction.
No master records are created by an import. Existing inactive assignments can
be retained but cannot be newly assigned. The same item/PO line remains the
owner of both classification fields.
"""
from __future__ import annotations

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.facility_types.models import FacilityType


ALLOWED_DELIVERY_MODES = frozenset({'NUPCO WH', 'HOSPITAL WH'})


def normalized_name(value):
    return ' '.join(str(value or '').split())


def normalize_excel_delivery_mode(value):
    """Accept case/whitespace variations, never unsupported business modes."""
    if value is None or not str(value).strip():
        return None
    actual = normalized_name(value).upper()
    from ..invoices.destination import destination
    place = destination(actual, None)
    if place=='nupco':return 'NUPCO WH'
    if place=='hospital':return 'HOSPITAL WH'
    if actual not in ALLOWED_DELIVERY_MODES:
        raise ValueError(
            f"Invalid Delivery Mode '{str(value).strip()[:120]}'. "
            'Allowed values: NUPCO WH or HOSPITAL WH.'
        )
    return actual


def resolve_upload_facility_types(rows, row_errors, error_type, *, lock=False):
    """Resolve the current canonical master IDs, with one query per chunk.

    rows can be smart partial-update proposals (with ``provided_fields``) or
    legacy opening rows. A blank is No Change; an explicit allowed [CLEAR]
    only changes the smart proposal. The final locked pass checks that a
    Facility Type has not become inactive or changed since preview.
    """
    involved = [row for row in rows if row.get('facility_type') is not None or
                'facility_type' in row.get('clear_fields', ())]
    if not involved:
        return {}

    statement = select(FacilityType).order_by(FacilityType.id)
    if lock:
        statement = statement.with_for_update(read=True).execution_options(populate_existing=True)
    master = list(db.session.scalars(statement))
    by_name, by_id = {}, {}
    for item in master:
        key = normalized_name(item.name).casefold()
        # A preexisting ambiguous historical master should never resolve
        # a workbook value to an arbitrary Item Type ID.
        by_name.setdefault(key, []).append(item)
        by_id[int(item.id)] = item

    for row in involved:
        n = row['excel_row']
        supplied = row.get('facility_type')
        if supplied is None and 'facility_type' in row.get('clear_fields', ()):
            row['facility_type_id'] = None
            continue
        key = normalized_name(supplied).casefold()
        matches = by_name.get(key, [])
        if not matches:
            row_errors.setdefault(n, []).append(error_type(n, 'Facility Type', supplied,
                f"Facility Type '{str(supplied).strip()[:120]}' was not found in Master Data → Facility Types. "
                'Configure it before uploading.'))
            continue
        if len(matches) != 1:
            row_errors.setdefault(n, []).append(error_type(n, 'Facility Type', supplied,
                'More than one Master Data Facility Type matches this value after normalization. '
                'Resolve the duplicate names before uploading.'))
            continue
        item = matches[0]
        previous_id = row.get('facility_type_id')
        if not item.is_active and (previous_id is None or int(previous_id) != int(item.id)):
            row_errors.setdefault(n, []).append(error_type(n, 'Facility Type', supplied,
                f"Facility Type '{item.name}' is inactive in Master Data → Facility Types. "
                'Activate it before assigning it to another PO line.'))
            continue
        row['facility_type_id'] = int(item.id)
        row['facility_type'] = item.name  # Canonical label in preview and export.
    return by_id
