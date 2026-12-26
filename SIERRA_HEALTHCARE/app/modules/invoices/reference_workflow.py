"""Invoice-level reference rules shared by SQL projections and Python edits.

Stored reference statuses describe independent decisions. A following reference
is approval evidence, so removing it reverses only derived approval. No line,
booking, stock or financial identity is changed by these document rules.
"""
from sqlalchemy import Text, and_, case, cast, func, literal, not_, or_
from sqlalchemy.dialects.postgresql import ARRAY

FAMILY_TYPES = {
    'asn': ('formula_tender', 'bags_tender', 'direct_purchase', 'other_po'),
    'rgr': ('celiac_tender', 'low_protein_tender', 'gluten_free_tender'),
    'marketplace': ('marketplace',), 'hospital': ('hospital_po',),
    'direct': ('direct_customers',),
}
FAMILY_LABELS = {'asn': 'ASN', 'rgr': 'RGR', 'marketplace': 'Marketplace', 'hospital': 'Hospital', 'direct': 'Direct Customers'}
MANUAL_COLUMNS = ('asn_status', 'proforma_status', 'rgr_status', 'nupco_gr_status', 'nupco_invoice_status', 'marketplace_manual_status')
STATUS_CHOICES = ('SUBMITTED', 'APPROVED', 'REJECTED')


def initialize_reference_decisions(invoice, workflow, *, marketplace_reference=None):
    """Set independent decisions from already-loaded reference owners only.

    Effective approvals remain derived by ``effective_statuses``. This helper
    performs no SQL, never fabricates a date and preserves explicit decisions.
    """
    references = {
        'asn_status': invoice.asn_number,
        'proforma_status': workflow.proforma_number,
        'rgr_status': workflow.rgr_number,
        'nupco_gr_status': invoice.gr_number or workflow.nupco_gr_number,
        'nupco_invoice_status': workflow.nupco_invoice_number,
        'marketplace_manual_status': workflow.marketplace_reference or marketplace_reference,
    }
    for column, reference in references.items():
        present = bool(str(reference).strip()) if reference is not None else False
        current = getattr(workflow, column)
        if not present:
            setattr(workflow, column, None)
        elif current not in STATUS_CHOICES:
            setattr(workflow, column, 'SUBMITTED')
ACTION_LABELS = {
    'reference_missing': 'Waiting for ASN', 'missing_delivery_date': 'Missing Delivery Date',
    'gr_pending': 'Waiting for GR', 'nupco_gr_pending': 'Waiting for NUPCO GR',
    'ready_invoice_upload': 'Waiting for Invoice Upload', 'payment_pending': 'Waiting for Payment',
    'partially_paid': 'Partially Paid', 'paid': 'Paid', 'proforma_missing': 'Waiting for Proforma ASN',
    'ready_rgr': 'Waiting for RGR Upload', 'rgr_awaiting_approval': 'Waiting for RGR Approval',
    'ready_marketplace': 'Waiting for MP Submission', 'marketplace_submitted': 'Waiting for MP Approval',
    'awaiting_upload': 'Waiting for Upload', 'awaiting_hospital_approval': 'Waiting for Approval',
    'pod_pending': 'Waiting for POD', 'pod_received': 'POD Received',
    'asn_rejected': 'ASN Rejected', 'proforma_rejected': 'Proforma Rejected',
    'rgr_rejected': 'RGR Rejected', 'marketplace_rejected': 'MP Rejected',
    'nupco_gr_rejected': 'NUPCO GR Rejected', 'invoice_upload_rejected': 'Invoice Upload Rejected',
    'hospital_upload_rejected': 'Hospital Upload Rejected', 'review_required': 'Review Required',
    'cancelled': 'Cancelled', 'deleted': 'Deleted', 'submission_limit': 'Marketplace Submission Limit',
}


def families_for(values):
    explicit = values.get('workflow_families')
    if explicit is not None:
        return [family for family in FAMILY_TYPES if family in explicit]
    operation = values.get('operation_type')
    types = values.get('operation_types') or ()
    families = [family for family, candidates in FAMILY_TYPES.items()
                if operation in candidates or operation == 'mixed' and any(key in candidates for key in types)]
    # Issued line-family snapshots above remain authoritative. Before those are
    # available, a saved Marketplace ASN route still belongs to ASN processing.
    if 'marketplace' in families and values.get('marketplace_asn_po'):
        families = [family for family in families if family != 'marketplace']
        if 'asn' not in families:families.append('asn')
    return [family for family in FAMILY_TYPES if family in families]


def operators(values, sql=False):
    def value(key, default=None):
        raw = values[key] if sql and key in values else values.get(key)
        if raw is None: return literal(default) if sql else default
        return func.coalesce(raw, default) if sql and default is not None else raw
    def present(key):
        raw = value(key)
        return and_(raw.is_not(None), func.btrim(cast(raw, Text)) != '') if sql else bool(str(raw).strip()) if raw is not None else False
    choose = (lambda rules, default: case(*rules, else_=default)) if sql else (
        lambda rules, default: next((result for condition, result in rules if condition), default))
    return value, present, and_ if sql else lambda *a: all(a), or_ if sql else lambda *a: any(a), not_ if sql else lambda a: not a, choose


def family_conditions(values, sql=False):
    if sql and all('_ref_family_'+key in values for key in FAMILY_TYPES):
        return {key:values['_ref_family_'+key] for key in FAMILY_TYPES}
    v, has, both, either, negate, choose = operators(values, sql)
    result = {}
    for family, types in FAMILY_TYPES.items():
        if sql and 'workflow_families' in values:
            result[family] = func.coalesce(cast(v('workflow_families'), ARRAY(Text())).any(family), False)
        elif sql:
            included = cast(v('operation_types'), ARRAY(Text())).overlap(list(types))
            result[family] = either(v('operation_type').in_(types), both(v('operation_type') == 'mixed', func.coalesce(included, False)))
            if family in ('asn', 'marketplace'):
                marketplace = either(v('operation_type') == 'marketplace', both(v('operation_type') == 'mixed',
                    func.coalesce(cast(v('operation_types'), ARRAY(Text())).any('marketplace'), False)))
                routed_asn = both(marketplace, v('marketplace_asn_po', False))
                result[family] = either(result[family], routed_asn) if family == 'asn' else both(result[family], negate(routed_asn))
        else:
            result[family] = family in families_for(values)
    return result


def effective_statuses(values, sql=False):
    names=('asn','proforma','rgr','nupco_gr','nupco_invoice','marketplace','hospital')
    if sql and all('_ref_effective_'+key in values for key in names):
        return {key:values['_ref_effective_'+key] for key in names}
    v, has, both, either, negate, choose = operators(values, sql)
    f = family_conditions(values, sql)
    gr = either(has('gr_number'), has('nupco_gr_number'))
    paid = either(v('paid', False), v('payment_status', 'PENDING').in_(('PAID', 'PARTIAL')) if sql else v('payment_status', 'PENDING') in ('PAID', 'PARTIAL'))
    evidence = {'asn': gr, 'proforma': has('rgr_number'), 'rgr': gr,
                'nupco_gr': has('nupco_invoice_number'), 'nupco_invoice': paid,
                'marketplace': either(gr, v('marketplace_approval_evidence', False))}
    nupco = either(f['asn'], f['rgr'], f['marketplace'])
    refs = {'asn': both(f['asn'], has('asn_number')), 'proforma': both(f['rgr'], has('proforma_number')),
            'rgr': both(f['rgr'], has('rgr_number')), 'nupco_gr': both(nupco, gr),
            'nupco_invoice': both(nupco, has('nupco_invoice_number')),
            'marketplace': both(f['marketplace'], has('marketplace_reference'))}
    statuses = {}
    for key, present in refs.items():
        manual = v('marketplace_manual_status' if key == 'marketplace' else key + '_status', 'SUBMITTED')
        statuses[key] = choose([(negate(present), None), (manual == 'REJECTED', 'REJECTED'),
            (either(manual == 'APPROVED', evidence[key]), 'APPROVED')], 'SUBMITTED')
    statuses['hospital'] = choose([(negate(both(f['hospital'], has('hospital_portal_reference'))), None),
        (v('hospital_approval_status', 'PENDING') == 'APPROVED', 'APPROVED'),
        (v('hospital_approval_status', 'PENDING') == 'REJECTED', 'REJECTED')], 'SUBMITTED')
    return statuses


def conflict_rules(values, sql=False):
    v, has, both, either, negate, choose = operators(values, sql)
    f = family_conditions(values, sql); s = effective_statuses(values, sql)
    gr = either(has('gr_number'), has('nupco_gr_number'))
    non_direct = either(f['asn'], f['rgr'], f['marketplace'], f['hospital'])
    rules = [
        (v('asn_link_review',False), 'The saved ASN reference or delivery date conflicts with a verified booking.'),
        (both(f['asn'], gr, either(negate(has('asn_number')), negate(has('asn_delivery_date')), v('gr_status', 'NO') != 'GR')), 'NUPCO GR requires ASN Number, Delivery Date and the separately recorded GR receipt.'),
        (both(f['rgr'], has('rgr_number'), negate(has('proforma_number'))), 'RGR requires its Proforma ASN reference.'),
        (both(f['rgr'], gr, either(negate(has('proforma_number')), negate(has('rgr_number')))), 'NUPCO GR requires the Proforma ASN and RGR references.'),
        (both(f['marketplace'], gr, negate(has('marketplace_reference'))), 'NUPCO GR requires its canonical Marketplace submission.'),
        (both(either(f['rgr'], f['marketplace'], f['hospital']),
            either(both(negate(f['rgr']), has('proforma_number')), has('rgr_number'), has('marketplace_reference'), has('hospital_portal_reference'), gr, has('nupco_invoice_number')),
            v('gr_status', 'NO') != 'GR'), 'Document submissions require the separately recorded GR receipt.'),
        (both(either(f['asn'], f['rgr'], f['marketplace']), has('nupco_invoice_number'), negate(gr)), 'NUPCO Invoice requires its NUPCO GR reference.'),
        (both(f['marketplace'], has('nupco_invoice_number'), negate(v('final_submission_recorded', False))), 'NUPCO Invoice requires its canonical final-submission relationship.'),
        (both(f['hospital'], either(v('hospital_approval_status', 'PENDING') == 'APPROVED',v('hospital_approval_status', 'PENDING') == 'REJECTED'), negate(has('hospital_portal_reference'))), 'Hospital approval requires its Hospital Upload Reference.'),
        (both(f['direct'], negate(non_direct), v('gr_status', 'NO') == 'GR'), 'For Direct Customers, confirm the POD status using No or POD.'),
    ]
    received = either(v('paid', False), v('payment_status', 'PENDING') == 'PAID', v('payment_status', 'PENDING') == 'PARTIAL')
    rules.extend([
        (both(received, either(both(f['hospital'], either(negate(has('hospital_portal_reference')), s['hospital'] != 'APPROVED')),
            both(either(f['asn'], f['rgr'], f['marketplace']), negate(has('nupco_invoice_number'))))),
            'Recorded payment requires its approved Hospital Upload or final NUPCO Invoice submission.'),
        (both(either(v('paid', False), v('payment_status', 'PENDING') == 'PAID'), negate(has('payment_date'))),
            'The actual Payment Date is missing; a recording timestamp cannot replace it.'),
    ])
    downstream = {'asn': gr, 'proforma': either(has('rgr_number'), gr, has('nupco_invoice_number')),
        'rgr': either(gr, has('nupco_invoice_number')), 'marketplace': either(gr, has('nupco_invoice_number')),
        'nupco_gr': has('nupco_invoice_number')}
    historical = v('historical_document_import', False)
    result = [(both(negate(historical), condition), text) for condition, text in rules]
    # Historical gaps are allowed; a real rejected reference is still evidence
    # and cannot be silently approved by a later reference or received payment.
    applicable = {'asn': f['asn'], 'proforma': f['rgr'], 'rgr': f['rgr'],
                  'marketplace': f['marketplace'], 'nupco_gr': either(f['asn'], f['rgr'], f['marketplace'])}
    for key, present in downstream.items():
        result.append((both(applicable[key], s[key] == 'REJECTED', either(present, received)), 'A rejected reference has dependent downstream evidence. Correct its rejection or dependent references.'))
    result.append((both(received, either(s['nupco_invoice'] == 'REJECTED', s['hospital'] == 'REJECTED')), 'Recorded payment conflicts with an explicitly rejected final submission.'))
    # Nullable empty-stage statuses must not leak SQL UNKNOWN into the
    # materialized boolean review/conflict fields.
    return [(func.coalesce(condition, False) if sql else condition, message)
            for condition, message in result]


def projection(values, sql=False):
    v, has, both, either, negate, choose = operators(values, sql)
    f = family_conditions(values, sql); s = effective_statuses(values, sql)
    gr = either(has('gr_number'), has('nupco_gr_number'))
    paid = either(v('paid', False), v('payment_status', 'PENDING') == 'PAID')
    partial = v('payment_status', 'PENDING') == 'PARTIAL'
    historical = v('historical_document_import', False)
    conflict = values['_ref_conflict'] if sql and '_ref_conflict' in values else either(*[condition for condition, _ in conflict_rules(values, sql)])
    review = either(v('operation_type') == 'review', negate(either(*f.values())), v('gr_status', 'NO') == 'REVIEW',
        v('financial_review', False), v('external_reconciliation_required', False), v('historical_status_review', False),
        negate(has('invoice_date')), negate(has('currency')), conflict)
    non_direct = either(f['asn'], f['rgr'], f['marketplace'], f['hospital'])
    mp_ready = both(v('po_count', 0) == 1, has('marketplace_reference'), gr,
        s['marketplace'] != 'REJECTED', s['nupco_gr'] != 'REJECTED', v('gr_status', 'NO') == 'GR',
        negate(v('financial_review', False)), negate(v('external_reconciliation_required', False)))
    asn_ok = both(has('asn_number'), has('asn_delivery_date'), s['asn'] != 'REJECTED')
    rgr_ok = both(has('proforma_number'), has('rgr_number'), s['proforma'] != 'REJECTED', s['rgr'] != 'REJECTED')
    mp_ok = both(has('marketplace_reference'), s['marketplace'] != 'REJECTED')
    prior_ok = both(either(negate(f['asn']), asn_ok), either(negate(f['rgr']), rgr_ok), either(negate(f['marketplace']), mp_ok))
    nupco = either(f['asn'], f['rgr'], f['marketplace'])
    nupco_uploaded = both(has('nupco_invoice_number'), gr, prior_ok, s['nupco_gr'] != 'REJECTED',
        s['nupco_invoice'] != 'REJECTED', either(negate(f['marketplace']), v('final_submission_recorded', False)))
    hospital_uploaded = both(has('hospital_portal_reference'), s['hospital'] != 'REJECTED')
    uploaded = both(non_direct, v('gr_status', 'NO') == 'GR',
        either(negate(nupco), nupco_uploaded), either(negate(f['hospital']), hospital_uploaded))
    upload_recorded = both(non_direct, either(negate(nupco), has('nupco_invoice_number')),
        either(negate(f['hospital']), has('hospital_portal_reference')))
    uploaded = either(uploaded, both(historical, upload_recorded))
    # Ordered requirements are shared across SQL, upload preview and detail API.
    requirements = [
        (10, 'asn', both(f['asn'], negate(has('asn_number'))), 'reference_missing'),
        (11, 'asn', both(f['asn'], has('asn_number'), s['asn'] == 'REJECTED'), 'asn_rejected'),
        (12, 'asn', both(f['asn'], negate(has('asn_delivery_date'))), 'missing_delivery_date'),
        (20, '', both(non_direct, v('gr_status', 'NO') != 'GR'), 'gr_pending'),
        (25, 'rgr', both(f['rgr'], negate(has('proforma_number'))), 'proforma_missing'),
        (26, 'rgr', both(f['rgr'], s['proforma'] == 'REJECTED'), 'proforma_rejected'),
        (27, 'rgr', both(f['rgr'], negate(has('rgr_number'))), 'ready_rgr'),
        (28, 'rgr', both(f['rgr'], s['rgr'] == 'REJECTED'), 'rgr_rejected'),
        (29, 'rgr', both(f['rgr'], s['rgr'] != 'APPROVED'), 'rgr_awaiting_approval'),
        (25, 'marketplace', both(f['marketplace'], negate(has('marketplace_reference')), v('marketplace_used', 0) >= 4, v('marketplace_joinable', 0) == 0), 'submission_limit'),
        (26, 'marketplace', both(f['marketplace'], negate(has('marketplace_reference'))), 'ready_marketplace'),
        (27, 'marketplace', both(f['marketplace'], s['marketplace'] == 'REJECTED'), 'marketplace_rejected'),
        (28, 'marketplace', both(f['marketplace'], s['marketplace'] != 'APPROVED'), 'marketplace_submitted'),
        (25, 'hospital', both(f['hospital'], negate(has('hospital_portal_reference'))), 'awaiting_upload'),
        (26, 'hospital', both(f['hospital'], s['hospital'] == 'REJECTED'), 'hospital_upload_rejected'),
        (27, 'hospital', both(f['hospital'], s['hospital'] != 'APPROVED'), 'awaiting_hospital_approval'),
        (40, '', both(nupco, negate(gr)), 'nupco_gr_pending'),
        (41, '', both(nupco, s['nupco_gr'] == 'REJECTED'), 'nupco_gr_rejected'),
        (42, '', both(nupco, negate(has('nupco_invoice_number'))), 'ready_invoice_upload'),
        (43, '', both(nupco, s['nupco_invoice'] == 'REJECTED'), 'invoice_upload_rejected'),
        (44, 'marketplace', both(f['marketplace'], negate(mp_ready)), 'review_required'),
        (21, 'direct', both(f['direct'], negate(non_direct), v('gr_status', 'NO') != 'POD'), 'pod_pending'),
    ]
    requirements.sort(key=lambda row: row[0])
    terminal = choose([(both(f['direct'], negate(non_direct)), 'pod_received'), (paid, 'paid'),
                       (partial, 'partially_paid')], 'payment_pending')
    historical_complete = both(historical, non_direct,
        either(paid, partial, both(either(negate(nupco), has('nupco_invoice_number')),
            either(negate(f['hospital']), v('hospital_approval_status', 'PENDING') == 'APPROVED'))))
    historical_terminal = choose([(paid, 'paid'), (partial, 'partially_paid')], 'payment_pending')
    conditions = [(v('is_deleted', False), 'deleted'),
                  (either(v('total_qty', 1) <= 0, v('status', 'ACTIVE') == 'CANCELLED'), 'cancelled'),
                  (review, 'review_required'), (historical_complete, historical_terminal)]
    conditions.extend((condition, key) for _, _, condition, key in requirements)
    status = choose(conditions, terminal)
    multi_family_count = sum((case((flag, 1), else_=0) for flag in f.values()), literal(0)) if sql else sum(f.values())
    family_name = choose([(condition, family) for _, family, condition, _ in requirements], '')
    base_label = choose([(status == key, label) for key, label in ACTION_LABELS.items()], 'Review Required') if not sql else None
    prefix = choose([(family_name == key, label + ': ') for key, label in FAMILY_LABELS.items()], '') if not sql else None
    label = choose([(both(multi_family_count > 1, family_name != '', status not in ('review_required','cancelled','deleted','paid','partially_paid','payment_pending','pod_received')),
                     prefix + base_label)], base_label) if not sql else None
    red = tuple(k for k in ACTION_LABELS if k.endswith('_rejected')) + ('missing_delivery_date', 'review_required', 'submission_limit')
    tone = choose([(status in red, 'red'),
        (status in ('payment_pending', 'partially_paid'), 'blue'),
        (status in ('paid', 'pod_received'), 'green'),
        (status in ('cancelled','deleted'), 'muted')], 'amber') if not sql else None
    reference = choose([(review, 'review'), (either(*[value == 'REJECTED' for value in s.values()]), 'rejected'),
        (uploaded, 'approved'), (both(f['direct'], negate(non_direct), v('gr_status', 'NO') == 'POD'), 'pod_received'),
        (both(f['direct'], negate(non_direct)), 'pod_pending'),
        (either(both(f['asn'], has('asn_number')), both(f['rgr'], either(has('proforma_number'), has('rgr_number'))),
            both(f['marketplace'], has('marketplace_reference')), both(f['hospital'], has('hospital_portal_reference'))), 'submitted')], 'pending')
    display = {'next_action_family':family_name, 'next_action_multiple':multi_family_count > 1} if sql else {
        'next_action_key':status, 'next_action_label':label, 'next_action_tone':tone}
    return {'workflow_status': status, **display,
        'reference_status': reference, 'review_required': review, 'reference_conflict': conflict,
        'marketplace_final_ready': mp_ready, 'gr_complete': choose([(both(f['direct'], negate(non_direct)), v('gr_status', 'NO') == 'POD')], v('gr_status', 'NO') == 'GR'),
        'upload_recorded': upload_recorded, 'uploaded_complete': uploaded, 'paid_complete': paid,
        'hospital_effective_status': s['hospital'], 'marketplace_status': s['marketplace'],
        **{key + '_effective_status': value for key, value in s.items() if key not in ('hospital', 'marketplace')}}



def display_projection(values):
    """Name a materialized rule result without expanding its CASE repeatedly."""
    status=values['workflow_status']; family=values['next_action_family']
    label=case(*[(status==key,value) for key,value in ACTION_LABELS.items()],else_='Review Required')
    prefix=case(*[(family==key,value+': ') for key,value in FAMILY_LABELS.items()],else_='')
    red=tuple(k for k in ACTION_LABELS if k.endswith('_rejected'))+('missing_delivery_date','review_required','submission_limit')
    return {'next_action_key':status,
        'next_action_label':case((and_(values['next_action_multiple'],family!='',status.not_in(('review_required','cancelled','deleted','paid','partially_paid','payment_pending','pod_received'))),prefix+label),else_=label),
        'next_action_tone':case((status.in_(red),'red'),(status.in_(('payment_pending','partially_paid')),'blue'),
            (status.in_(('paid','pod_received')),'green'),(status.in_(('cancelled','deleted')),'muted'),else_='amber')}


FAMILY_ACTIONS = {
 'asn': ('reference_missing','missing_delivery_date','asn_rejected','gr_pending','nupco_gr_pending','nupco_gr_rejected','ready_invoice_upload','invoice_upload_rejected','payment_pending','partially_paid','paid','review_required'),
 'rgr': ('gr_pending','proforma_missing','proforma_rejected','ready_rgr','rgr_awaiting_approval','rgr_rejected','nupco_gr_pending','nupco_gr_rejected','ready_invoice_upload','invoice_upload_rejected','payment_pending','partially_paid','paid','review_required'),
 'marketplace': ('gr_pending','ready_marketplace','marketplace_submitted','marketplace_rejected','submission_limit','nupco_gr_pending','nupco_gr_rejected','ready_invoice_upload','invoice_upload_rejected','payment_pending','partially_paid','paid','review_required'),
 'hospital': ('gr_pending','awaiting_upload','awaiting_hospital_approval','hospital_upload_rejected','payment_pending','partially_paid','paid','review_required'),
 'direct': ('pod_pending','pod_received','review_required'),
}


def action_options(operation='all'):
    family=operation if operation in FAMILY_ACTIONS else next((f for f,types in FAMILY_TYPES.items() if operation in types),None)
    keys=FAMILY_ACTIONS[family] if family else ('cancelled','deleted') if operation=='cancelled' else tuple(ACTION_LABELS)
    # Every commercial PO family can include a NUPCO warehouse line.
    if family in ('marketplace','rgr','hospital'):
        keys = tuple(dict.fromkeys((*keys, *FAMILY_ACTIONS['asn'])))
    return [{'key':key,'label':ACTION_LABELS[key]} for key in keys]


# Public register filters group the canonical CURRENT pending stage. Detailed
# decisions, card labels, colors and Excel View projections stay independent.
MAIN_STAGE_FILTERS = (
    ('pending_asn', 'Pending ASN', ('reference_missing', 'missing_delivery_date', 'asn_rejected')),
    ('pending_gr', 'Pending GR', ('gr_pending',)),
    ('pending_proforma_asn', 'Pending Proforma ASN', ('proforma_missing', 'proforma_rejected')),
    ('pending_rgr', 'Pending RGR', ('ready_rgr', 'rgr_awaiting_approval', 'rgr_rejected')),
    ('pending_marketplace', 'Pending Marketplace', ('ready_marketplace', 'marketplace_submitted', 'marketplace_rejected', 'submission_limit')),
    ('pending_hospital_upload', 'Pending Hospital Upload', ('awaiting_upload', 'awaiting_hospital_approval', 'hospital_upload_rejected')),
    ('pending_nupco_gr', 'Pending NUPCO GR', ('nupco_gr_pending', 'nupco_gr_rejected')),
    ('pending_nupco_invoice', 'Pending NUPCO Invoice', ('ready_invoice_upload', 'invoice_upload_rejected')),
    ('pending_pod', 'Pending POD', ('pod_pending',)),
    ('pod_received', 'POD Received', ('pod_received',)),
    ('pending_payment', 'Pending Payment', ('payment_pending', 'partially_paid')),
    ('paid', 'Paid', ('paid',)),
    ('review_required', 'Review Required', ('review_required',)),
)
MAIN_STAGE_KEYS = {key: keys for key, _label, keys in MAIN_STAGE_FILTERS}
MAIN_STAGE_FOR_DETAIL = {detail: key for key, _label, keys in MAIN_STAGE_FILTERS for detail in keys}


def main_action_options(operation='all'):
    """Include each original PO family and its possible issued ASN routes."""
    if operation == 'cancelled':
        return []
    applicable = {entry['key'] for entry in action_options(operation)}
    return [{'key': key, 'label': label} for key, label, keys in MAIN_STAGE_FILTERS
            if applicable.intersection(keys)]


def main_action_keys(value):
    # Existing saved links can still address a detailed key, but the main
    # selector never reintroduces those choices as visible options.
    if value in MAIN_STAGE_KEYS:
        return MAIN_STAGE_KEYS[value]
    return (value,) if value in ACTION_LABELS else ()


def stage_definitions(values):
    families = families_for(values); multi = len(families) > 1
    nupco_key = 'gr_number' if families == ['asn'] else 'nupco_gr_number'
    nupco_families = [f for f in families if f in ('asn', 'rgr', 'marketplace')]
    payment = ['payment_status']
    definitions = []
    def add(key, reference, status, label, date, required=(), previous=(), dependent=(), auto=(), gr=False):
        definitions.append(dict(key=key, reference_key=reference, status_key=status, label=label, date_key=date,
            required_fields=list(required), previous_status_keys=list(previous), dependent_fields=list(dict.fromkeys([*dependent, *payment])),
            automatic_from=list(auto), requires_gr=gr))
    if 'asn' in families:
        add('asn', 'asn_number', 'asn_status', 'ASN', 'asn_added_at',
            dependent=(nupco_key, 'nupco_invoice_number'), auto=(nupco_key,))
    if 'rgr' in families:
        add('proforma', 'proforma_number', 'proforma_status', 'Proforma ASN Number', 'proforma_added_at',
            dependent=('rgr_number', nupco_key, 'nupco_invoice_number'), auto=('rgr_number',), gr=False)
        add('rgr', 'rgr_number', 'rgr_status', 'RGR Number', 'rgr_added_at', required=('proforma_number',), previous=('proforma_status',),
            dependent=(nupco_key, 'nupco_invoice_number'), auto=(nupco_key,), gr=True)
    if 'marketplace' in families:
        add('marketplace', 'marketplace_reference', 'marketplace_status', 'Marketplace Reference', 'marketplace_added_at',
            dependent=(nupco_key, 'nupco_invoice_number'), auto=(nupco_key,), gr=True)
    if nupco_families:
        required = []; previous = []
        for family in nupco_families:
            if family == 'asn': required += ['asn_number', 'asn_delivery_date']; previous += ['asn_status']
            elif family == 'rgr': required += ['proforma_number', 'rgr_number']; previous += ['proforma_status', 'rgr_status']
            else: required += ['marketplace_reference']; previous += ['marketplace_status']
        add('nupco_gr', nupco_key, 'nupco_gr_status', 'NUPCO GR Number', 'gr_added_at' if nupco_key == 'gr_number' else 'nupco_gr_added_at',
            required=required, previous=previous, dependent=('nupco_invoice_number',), auto=('nupco_invoice_number',), gr=True)
        add('nupco_invoice', 'nupco_invoice_number', 'nupco_invoice_status', 'NUPCO Invoice Number', 'nupco_invoice_added_at',
            required=(*required, nupco_key), previous=(*previous, 'nupco_gr_status'), auto=('payment_status',), gr=True)
    if 'hospital' in families:
        add('hospital', 'hospital_portal_reference', 'hospital_approval_status', 'Hospital Upload Reference', 'hospital_portal_added_at', gr=True)
    return definitions


def stage_prerequisite_reason(row, values, definition):
    """Current manual progression rules, independent of delivery provenance.

    Callers apply this to an action on this stage. Merely retaining a previously
    imported downstream reference does not re-validate its missing history.
    """
    if definition['requires_gr'] and row.get('gr_status') != 'GR':
        return 'GR must be received in the top invoice area first.'
    missing = [field.replace('_', ' ').title() for field in definition['required_fields'] if not values.get(field)]
    if missing:return 'Required first: ' + ', '.join(missing) + '.'
    if any(values.get(field) == 'REJECTED' for field in definition['previous_status_keys']):
        return 'Correct the rejected preceding reference first.'
    return ''


def asn_delivery_date_requires_number(values, changed_fields):
    """Validate ASN date dependencies only for an applicable current action.

    Unchanged imported dates are retained as evidence. Clearing an eligible
    downstream reference does not advance its ASN requirements.
    """
    if ('asn' not in families_for(values) or not values.get('asn_delivery_date')
            or values.get('asn_number')):
        return False
    changed = set(changed_fields)
    asn_action = bool({'asn_number', 'asn_delivery_date', 'asn_booking_id'}.intersection(changed))
    shared_progress = any(key in changed and values.get(key) for key in
        ('gr_number', 'nupco_gr_number', 'nupco_invoice_number', 'nupco_gr_status', 'nupco_invoice_status'))
    return asn_action or shared_progress


def payment_prerequisite_reason(values):
    """Prerequisites for a newly recorded payment, not existing payment data."""
    families = families_for(values)
    if any(family in families for family in ('asn', 'rgr', 'marketplace')):
        if not values.get('nupco_invoice_number') or values.get('nupco_invoice_status') == 'REJECTED':
            return 'Payment requires a valid final NUPCO Invoice submission.'
    if 'hospital' in families:
        if not values.get('hospital_portal_reference') or values.get('hospital_approval_status') != 'APPROVED':
            return 'Hospital approval is required before payment.'
    return ''


def stage_metadata(row, values, dates, *, editable=True, workflow_allowed=True):
    statuses = effective_statuses({**dict(row), **values}); result = []
    paid = bool(row.get('paid') or values.get('payment_status') in ('PARTIAL', 'PAID') or row.get('payment_evidence'))
    for definition in stage_definitions(row):
        entry = dict(definition); key = entry['key']; reference = entry['reference_key']
        manual = row.get('marketplace_manual_status', 'SUBMITTED') if key == 'marketplace' else row.get(entry['status_key'], 'SUBMITTED')
        if key == 'hospital': manual = {'PENDING': 'SUBMITTED', None: 'SUBMITTED'}.get(manual, manual)
        manual = (manual or 'SUBMITTED') if values.get(reference) else None
        prerequisite = stage_prerequisite_reason(row, values, entry)
        dependent = [field for field in entry['dependent_fields'] if (paid if field == 'payment_status' else bool(values.get(field)))]
        downstream = 'Recorded payment requires the authorized financial correction process.' if paid else ('Remove subsequent dependent references first.' if dependent else '')
        base = '' if editable and workflow_allowed else 'You do not have permission to edit this invoice workflow.'
        effective = statuses[key]
        source = None if not values.get(reference) else 'MANUAL' if manual == 'APPROVED' else 'DOWNSTREAM' if effective == 'APPROVED' else 'MANUAL' if manual == 'REJECTED' else 'RECORDED'
        status_reason = base or prerequisite or ('Enter the reference first.' if not values.get(reference) else '')
        # A derived status can be explicitly approved to retain independent
        # evidence; downgrades with dependents are rejected by the server.
        entry.update(status=effective, manual_status=manual, approval_source=source, added_at=dates.get(entry['date_key'], '') if values.get(reference) else '',
            editable=not bool(base or prerequisite or (downstream if values.get(reference) else '')), removable=bool(values.get(reference)) and not bool(base or downstream),
            status_editable=not bool(status_reason), blocked_reason=base or prerequisite or downstream,
            remove_reason=base or downstream, status_reason=status_reason, immutable_reason=base or ('Recorded payment requires the authorized financial correction process.' if paid and values.get(reference) else ''),
            status_downgrade_locked=bool(downstream), shared_approval=bool(key == 'marketplace' and row.get('marketplace_approval_evidence')))
        entry['clear_with']=['asn_delivery_date','asn_booking_id'] if key=='asn' else ['marketplace_submission_id'] if key=='marketplace' else ['final_submission_id'] if key=='nupco_invoice' else []
        entry['external_approval_evidence']=bool(key=='marketplace' and row.get('marketplace_external_approval_evidence'))
        entry['payment_protected']=paid
        if key in ('marketplace','nupco_invoice') and 'marketplace' in families_for(row):
            canonical=''
            if row.get('po_count')!=1:canonical='A single reviewed canonical Marketplace PO is required.'
            elif row.get('financial_review') or row.get('external_reconciliation_required'):canonical='Complete the existing financial reconciliation before Marketplace progression.'
            if canonical:
                entry.update(immutable_reason=canonical,blocked_reason=canonical,editable=False,status_editable=False,status_reason=canonical)
        result.append(entry)
    return result
