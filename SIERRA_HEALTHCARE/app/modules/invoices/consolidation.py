"""Invoice-level consolidation of imported document evidence, independent of finance.

Reference components are opaque strings: never split on hyphens inside a reference.
The original rows and components are retained in invoice history by the importer.
"""
from collections import Counter, defaultdict
import json
from datetime import date, datetime

REFERENCE_KEYS = ('asn_number', 'gr_number', 'proforma_number', 'rgr_number',
    'marketplace_reference', 'nupco_gr_number', 'nupco_invoice_number',
    'hospital_portal_reference', 'hospital_approval_reference', 'payment_reference', 'unmapped_workflow_reference')
GR_RANK = {'NO': 0, 'POD': 1, 'GR': 2}
PAYMENT = {'YES': 'PAID', 'NO': 'PENDING', 'PAID': 'PAID', 'PENDING': 'PENDING', 'PARTIAL': 'PARTIAL'}


def unique(values):
    return list(dict.fromkeys(str(v).strip() for v in values if v is not None and str(v).strip()))


def latest_date(values):
    dates = []
    for value in values:
        if value in (None, ''):
            continue
        try:
            dates.append(value.date() if isinstance(value, datetime) else value if isinstance(value, date) else date.fromisoformat(str(value)))
        except (ValueError, TypeError):
            continue
    return max(dates).isoformat() if dates else None


def historical_values(rows, *, invoice_date=None, before=None, prior_components=None):
    """Reduce exact row evidence to one non-destructive header snapshot.

    An invoice is fully paid only when the source explicitly says all of its
    imported rows are paid (or it already has a recorded full payment). Mixed
    paid/unpaid/unspecified rows are not promoted to a full payment.
    """
    before, prior_components = before or {}, prior_components or {}
    refs, auto, unknown = {}, {}, defaultdict(list)
    for key in REFERENCE_KEYS:
        current = unique(row.get(key) for row in rows)
        old = before.get(key)
        # Prior component evidence is useful only if it matches the current
        # editable header. A later manual correction takes precedence.
        prior = unique(prior_components.get(key, ())) if old else []
        if old and prior and ' - '.join(prior) == old:
            # An exported merged cell can be uploaded again. Recognize the
            # exact saved display through its stored components, never by
            # splitting an original identifier on punctuation.
            current = unique(part for value in current
                for part in (prior if value == old else [value]))
        if old and ' - '.join(prior) != old:
            prior = [] if old == ' - '.join(current) else [old]
        refs[key] = unique([*prior, *current])
    if refs['rgr_number'] and not refs['proforma_number']:
        refs['proforma_number'] = list(refs['rgr_number'])
        auto['proforma_number'] = {'source': 'rgr_number', 'value': ' - '.join(refs['proforma_number'])}
    values = {key: ' - '.join(parts) for key, parts in refs.items() if parts}
    gr = []
    payment = []
    approvals = []
    for row in rows:
        for key in ('gr_status', 'payment_status', 'hospital_approval_status'):
            raw = row.get(key)
            norm = str(raw or '').strip().upper()
            if key == 'gr_status':norm = {'GR RECEIVED':'GR','POD RECEIVED':'POD','NO GR/POD':'NO'}.get(norm,norm)
            if key == 'gr_status':
                if norm in GR_RANK: gr.append(norm)
                elif norm: unknown[key].append(raw)
            elif key == 'payment_status':
                if row.get('_payment_applicable', True):
                    payment.append(PAYMENT.get(norm))
                if norm and norm not in PAYMENT: unknown[key].append(raw)
            elif norm in ('PENDING', 'SUBMITTED', 'APPROVED', 'REJECTED'):
                approvals.append('PENDING' if norm == 'SUBMITTED' else norm)
            elif norm:
                unknown[key].append(raw)
    if before.get('gr_status') in GR_RANK: gr.append(before['gr_status'])
    values['gr_status'] = max(gr, key=GR_RANK.get, default='NO')
    if before.get('payment_status') == 'PAID' or (payment and all(p == 'PAID' for p in payment)):
        values['payment_status'] = 'PAID'
    elif before.get('payment_status') == 'PARTIAL' or any(p in ('PARTIAL', 'PAID') for p in payment):
        values['payment_status'] = 'PARTIAL'
    elif any(p == 'PENDING' for p in payment):
        values['payment_status'] = 'PENDING'
    paid_date = latest_date([before.get('payment_date'), *(row.get('payment_date') for row in rows)])
    if paid_date: values['payment_date'] = paid_date
    # Explicit ASN delivery dates remain authoritative; use the invoice date
    # only when none exists. The raw differing dates remain in row evidence.
    asn_date = latest_date([before.get('asn_delivery_date'), *(row.get('asn_delivery_date') for row in rows)])
    if not asn_date and invoice_date:
        asn_date = latest_date([invoice_date])
        if asn_date: auto['asn_delivery_date'] = {'source': 'invoice_date', 'value': asn_date}
    if asn_date: values['asn_delivery_date'] = asn_date
    if approvals:
        # Retain contradictory outcomes in original evidence, rather than
        # declaring a successful approval from an ambiguous historical file.
        terminal = set(approvals) & {'APPROVED', 'REJECTED'}
        if len(terminal) == 1: values['hospital_approval_status'] = next(iter(terminal))
        elif len(terminal) > 1: unknown['hospital_approval_status'].extend(approvals)
        elif not before.get('hospital_approval_status') or before['hospital_approval_status'] == 'PENDING':
            values['hospital_approval_status'] = 'PENDING'
    return values, refs, auto, {key: unique(items) for key, items in unknown.items()}


def evidence_counts(rows, field=None, *, include_quantity=True):
    """Order-independent source evidence; Excel positions are not identities."""
    counts = Counter()
    for row in rows or ():
        values = row.get('values') or {}
        if field is not None:
            value = values.get(field)
            # The NUPCO GR alias represents the same invoice reference.
            if field in ('gr_number', 'nupco_gr_number'):
                value = values.get('nupco_gr_number') or values.get('gr_number')
            if value in (None, ''):
                continue
            values = value
        identity = [str(row.get('operations_line_id') or ''), row.get('operation_type')]
        if include_quantity:identity.append(row.get('quantity'))
        identity.append(values)
        counts[json.dumps(identity, sort_keys=True, separators=(',', ':'), default=str)] += 1
    return counts


def protect_manual_followup(rows, evidence, overrides):
    """Ignore previously superseded row evidence during a repeat import.

    A genuinely changed field can supply new evidence. Old reference components
    corrected by the user cannot be appended again alongside that new evidence.
    Payment/receipt comparisons retain occurrence counts, so a full changed
    workbook can establish completion without treating a subset as paid.
    """
    filtered = [dict(row) for row in rows]
    for field, override in (overrides or {}).items():
        previous = Counter(override.get('source_counts') or {})
        current = evidence_counts(evidence, field,
            include_quantity=bool(override.get('quantity_aware', False)))
        superseded = set(override.get('source_values') or ())
        supplied = [row.get(field) for row in rows if row.get(field) not in (None,'')]
        parent_replay=bool(override.get('parent_only') and supplied and all(value in superseded for value in supplied))
        if current and current <= previous or parent_replay:
            for row in filtered:
                row.pop(field, None)
                if field in ('gr_number', 'nupco_gr_number'):
                    row.pop('gr_number', None); row.pop('nupco_gr_number', None)
        elif field in REFERENCE_KEYS:
            for row in filtered:
                if row.get(field) in superseded:
                    row.pop(field, None)
    return filtered
