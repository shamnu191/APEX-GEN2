"""Exact official header detection and immutable partial-upload intent."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.core.quantity_labels import quantity_header_key

from SIERRA_HEALTHCARE.app.modules.operations.columns import OPERATIONS_COLUMNS
from SIERRA_HEALTHCARE.app.modules.operations.importing import operations_template_columns
from SIERRA_HEALTHCARE.app.modules.operations.sales_po_template_contract import HEADER_FIELDS

PATCH_VERSION = 5
IDENTITY_FIELDS = ('po_number', 'line_number')
UPDATE_FIELDS = frozenset({
    'invoiced_qty', 'line_status', 'quantity', 'remaining', 'price_wo_vat', 'vat_rate', 'schedule_date', 'po_status',
    'area', 'hospital', 'delivery_location', 'facility_name', 'delivery_mode', 'facility_type', 'moh_code', 'hospital_code', 'hospital_internal_po',
    'tender', 'remarks', 'po_type', 'supervisor', 'med_rep',
    'entry_value', 'adjustment_description',
    'doe_qty', 'doe_unit_price_difference', 'doe_value',
})
METADATA_KEYS = ('patch_version', 'uploaded_fields', 'update_columns',
                 'reference_columns', 'header_errors')


def header_key(value):
    # Preserve the former official Qty headings as an exact compatibility alias.
    # Other spellings still require an exact current template heading.
    return quantity_header_key(value)


def official_labels():
    labels = {c.key: c.label for c in OPERATIONS_COLUMNS if c.key != 'type'}
    labels.update({c.key: c.label for c in operations_template_columns()})
    # Additional report-only fields have no editable SQL attributes.
    # Retain the old label for legacy PENALTY-line imports.
    for name, key in HEADER_FIELDS:
        labels.setdefault(key, name)
    labels['id'] = 'ID'
    return labels


def patch_header_mapping(ws):
    """Find the official header row, retaining every unknown/duplicate issue."""
    labels = official_labels()
    accepted = {header_key(label): key for key, label in labels.items()}
    # Explicit former official heading, not a guessed or fuzzy alias. Both
    # names resolve to one key, so supplying both is a duplicate-header error.
    accepted[header_key('Hospital')] = 'hospital'
    accepted[header_key('DOE Unit Price Deffernce')] = 'doe_unit_price_difference'
    # The documented compact update example uses the established PO-qualified
    # identity heading. It is the same canonical field, never a second identity.
    accepted[header_key('PO Line Number')] = 'line_number'
    accepted.update({header_key(label): key for label, key in HEADER_FIELDS
                     if key != 'penalty_report_description'})
    # Keep legacy single-column PENALTY DESCRIPTION imports backwards compatible.
    # The complete revised DOE-header signature below opts into the separate
    # reference-only report value instead of a financial adjustment.
    accepted[header_key('PENALTY DESCRIPTION')] = 'adjustment_description'
    best = (1, {}, [], [])
    score = (-1, -1)
    for number, cells in enumerate(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 12)), 1):
        mapping, issues, raw_headers = {}, [], []
        # The revised sheet contains all three DOE headings and the report
        # Penalty Description. Legacy imports contain a PENALTY DESCRIPTION
        # input instead. Never mistake the new report column for an editable
        # historical financial adjustment.
        names = {header_key(cell.value) for cell in cells if cell.value is not None}
        revised = {header_key('DOE Quantity'), header_key('DOE Value')}.issubset(names) and bool(
            {header_key('DOE Unit Price Difference'), header_key('DOE Unit Price Deffernce')} & names)
        for index, cell in enumerate(cells):
            raw = str(cell.value if cell.value is not None else '').strip()
            raw_headers.append(raw)
            if not raw:
                continue
            if header_key(raw) in {header_key(k) for k in ('ASN PO','Marketplace ASN PO','marketplace_asn_po','ASN_PO')}:
                continue
            key = ('penalty_report_description' if revised and header_key(raw) == header_key('Penalty Description')
                   else accepted.get(header_key(raw)))
            if key is None:
                issues.append(dict(row=number, column=raw, value=raw,
                    reason=f'Unknown heading "{raw}". Copy an exact current Sales Orders template heading.'))
            elif key in mapping:
                issues.append(dict(row=number, column=raw, value=raw,
                    reason=f'Duplicate heading for {labels[key]}. Include each field once.'))
            else:
                mapping[key] = index
        candidate = (sum(k in mapping for k in IDENTITY_FIELDS), len(mapping))
        if candidate > score:
            best, score = (number, mapping, issues, raw_headers), candidate
        if all(k in mapping for k in IDENTITY_FIELDS):
            break
    number, mapping, issues, raw_headers = best
    for key in IDENTITY_FIELDS:
        if key not in mapping:
            issues.append(dict(row=number, column=labels[key], value='',
                reason=f'Required identification header {labels[key]} is missing.'))
    ordered = [key for key, _ in sorted(mapping.items(), key=lambda item: item[1])]
    metadata = dict(patch_version=PATCH_VERSION, uploaded_fields=ordered,
        update_columns=[labels[k] for k in ordered if k in UPDATE_FIELDS],
        reference_columns=[labels[k] for k in ordered if k not in UPDATE_FIELDS],
        header_errors=issues)
    return number, mapping, metadata, raw_headers


def comparison_metadata(summary):
    return {key: summary[key] for key in METADATA_KEYS if key in (summary or {})}
