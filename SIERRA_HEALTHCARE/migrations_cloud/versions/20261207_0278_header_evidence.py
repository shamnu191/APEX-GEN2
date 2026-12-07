"""Retain saved historical header references during the simple-screen restoration.

0277 retained the pre-restoration header in its audit record but chose a child
reference over a different saved header reference. Recover that evidence without
rewriting an applied revision or changing a later authorized parent update.
"""
from collections import defaultdict
from datetime import date
import json

from alembic import op
import sqlalchemy as sa


revision = '20261207_0278_header_evidence'
down_revision = '20261207_0277_invoice_header'
branch_labels = None
depends_on = None


REFERENCE_FIELDS = (
    'asn_number', 'gr_number', 'proforma_number', 'rgr_number',
    'marketplace_reference', 'nupco_gr_number', 'nupco_invoice_number',
    'hospital_portal_reference', 'hospital_approval_reference', 'payment_reference',
)


def _distinct(values):
    """References are whole opaque identifiers, including any internal hyphens."""
    return list(dict.fromkeys(str(value).strip() for value in values
        if value is not None and str(value).strip()))


def _parts(value, recorded):
    if value is None or not str(value).strip():
        return []
    text = str(value).strip()
    recorded = recorded if isinstance(recorded, list) else []
    components = _distinct(recorded)
    # Only a recorded component array can establish the meaning of a joined
    # display value. Never split an original identifier on " - " or "-".
    if components and (text == ' - '.join(components)
            or text == ' - '.join(str(part) for part in recorded).strip()):
        return components
    return [text]


def _latest(values):
    parsed = []
    for value in values:
        if value is None or value == '':
            continue
        try:
            parsed.append(value if isinstance(value, date)
                else date.fromisoformat(str(value)))
        except (ValueError, TypeError):
            continue
    return max(parsed).isoformat() if parsed else None


def _snapshot(invoice, workflow):
    values = {key: workflow.get(key) for key in REFERENCE_FIELDS}
    values.update({key: invoice.get(key) for key in
        ('asn_number', 'gr_number', 'gr_status', 'payment_date')})
    values['payment_status'] = ('PAID' if invoice.get('paid')
        else workflow.get('payment_status') or 'PENDING')
    return values


def _restore(row, lines, payment_evidence):
    """Return an evidence repair, or None when the snapshot is already complete."""
    history = row['new_values'] or {}
    previous = row['previous_values'] or {}
    original_invoice = previous.get('invoice') or {}
    original_workflow = previous.get('workflow') or {}
    invoice, workflow = row['invoice_values'], row['workflow_values']
    prior = row['prior_history'] or {}
    prior_values = prior.get('values') or {}
    prior_components = prior.get('reference_components') or {}
    current_components = history.get('reference_components') or {}
    before = _snapshot(invoice, workflow)
    restored = dict(before)
    components = dict(current_components)

    for key in REFERENCE_FIELDS:
        old = (original_invoice.get(key) if key in ('asn_number', 'gr_number')
            else original_workflow.get(key))
        old_components = prior_components.get(key)
        saved_components = current_components.get(key)
        if key == 'gr_number':
            old_components = old_components or prior_components.get('nupco_gr_number')
            saved_components = saved_components or current_components.get('nupco_gr_number')
        parts = _parts(old, old_components)
        # The structured prior import is useful only where it represents the
        # same saved header value. An old superseded manual reference is not
        # reintroduced merely because it appears in older import history.
        if old is None and key == 'marketplace_reference':
            parts += _parts(prior_values.get(key), prior_components.get(key))
        parts += _parts(before.get(key), saved_components)
        parts += [line.get(key) for line in lines]
        components[key] = _distinct(parts)

    # The retained compatibility fields describe these same NUPCO references.
    # Preserve each saved parent's order before appending original line tokens.
    gr_parts = _distinct([
        *_parts(original_invoice.get('gr_number'), prior_components.get('gr_number')),
        *_parts(original_workflow.get('nupco_gr_number'), prior_components.get('nupco_gr_number')),
        *components['gr_number'], *components['nupco_gr_number'],
    ])
    components['gr_number'] = gr_parts
    components['nupco_gr_number'] = gr_parts
    components['nupco_invoice_number'] = _distinct([
        *_parts(original_workflow.get('nupco_invoice_number'), prior_components.get('nupco_invoice_number')),
        *_parts(original_invoice.get('sus_number'), prior_components.get('nupco_invoice_number')),
        *components['nupco_invoice_number'],
    ])
    for key in REFERENCE_FIELDS:
        restored[key] = ' - '.join(components[key]) or None
    # Do not manufacture empty component metadata for an untouched invoice.
    components = {key: value for key, value in components.items()
        if value or key in current_components}

    rank = {'NO': 0, 'POD': 1, 'GR': 2}
    gr_values = [before.get('gr_status'), original_invoice.get('gr_status')]
    gr_values += [line.get('gr_status') for line in lines]
    restored['gr_status'] = max((value for value in gr_values if value in rank),
        key=rank.get, default=before.get('gr_status') or 'NO')

    # A recorded date is evidence of a date, never evidence that the full
    # invoice was paid. Retain genuine partial evidence without cash postings.
    if before['payment_status'] != 'PAID':
        partial_evidence = (payment_evidence.get('partial')
            or original_workflow.get('payment_status') == 'PARTIAL'
            or any(line.get('payment_status') in ('PAID', 'PARTIAL')
                or ((line.get('provenance') or {}).get('unallocated_payment') or {})
                    .get('payment_status') == 'PARTIAL' for line in lines))
        if partial_evidence:
            restored['payment_status'] = 'PARTIAL'
    restored['payment_date'] = _latest([
        before.get('payment_date'), original_invoice.get('payment_date'),
        payment_evidence.get('latest_date'),
        *(line.get('payment_date') for line in lines),
    ])

    if restored == before and components == current_components:
        return None
    new_values = dict(history)
    new_values.update(source='migration_0278_header_evidence',
        repaired_from_history_id=str(row['history_id']), reference_components=components)
    new_values['values'] = dict(history.get('values') or {}, **restored)
    return before, restored, new_values


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='5s'"))
    # History, version and timestamp guards protect parent edits made after
    # 0277, including a later import, payment correction or financial amendment.
    candidates = connection.execute(sa.text("""
      SELECT h.id AS history_id,h.invoice_id,h.previous_values,h.new_values,
        to_jsonb(i) AS invoice_values,to_jsonb(w) AS workflow_values,
        prior.new_values AS prior_history
      FROM invoice_history h
      JOIN invoices i ON i.id=h.invoice_id
      JOIN invoice_workflows w ON w.invoice_id=i.id
      LEFT JOIN LATERAL (
        SELECT old.new_values FROM invoice_history old
        WHERE old.invoice_id=h.invoice_id AND old.id<h.id
          AND old.action='HISTORICAL_DOCUMENTS_IMPORTED'
        ORDER BY old.id DESC LIMIT 1
      ) prior ON true
      WHERE h.action='HISTORICAL_DOCUMENTS_IMPORTED'
        AND h.new_values->>'source'='migration_0277_invoice_header'
        AND h.new_values->>'classification'='HISTORICAL'
        AND i.workflow_version=(h.previous_values->'invoice'->>'workflow_version')::bigint+1
        AND i.updated_at<=h.created_at AND w.updated_at<=h.created_at
        AND NOT EXISTS(SELECT 1 FROM invoice_history later
          WHERE later.invoice_id=i.id AND later.id>h.id)
        AND NOT EXISTS(SELECT 1 FROM invoice_lines l
          JOIN invoice_line_workflows lw ON lw.invoice_line_id=l.id
          WHERE l.invoice_id=i.id AND lw.updated_at>h.created_at)
      ORDER BY h.invoice_id FOR UPDATE OF i,w
    """)).mappings()
    line_query = sa.text("""
      SELECT l.invoice_id,to_jsonb(w) AS evidence FROM invoice_lines l
      JOIN invoices i ON i.id=l.invoice_id
      JOIN invoice_line_workflows w ON w.invoice_line_id=l.id
      WHERE l.invoice_id IN :identities
        AND (i.status='CANCELLED'
          OR greatest(0,l.invoice_qty+l.amendment_qty_delta-l.cancelled_qty)>0)
      ORDER BY l.invoice_id,l.id
    """).bindparams(sa.bindparam('identities', expanding=True))
    payment_query = sa.text("""
      SELECT invoice_id,bool_or(status='PARTIAL') AS partial,
        max(payment_date) AS latest_date FROM invoice_payments
      WHERE invoice_id IN :identities AND status IN ('PARTIAL','PAID')
      GROUP BY invoice_id
    """).bindparams(sa.bindparam('identities', expanding=True))
    while True:
        batch = candidates.fetchmany(200)
        if not batch:
            break
        identities = [row['invoice_id'] for row in batch]
        lines = defaultdict(list)
        for item in connection.execute(line_query, {'identities': identities}).mappings():
            lines[item['invoice_id']].append(item['evidence'])
        payments = {row['invoice_id']: row for row in
            connection.execute(payment_query, {'identities': identities}).mappings()}
        changes = []
        for row in batch:
            repair = _restore(row, lines[row['invoice_id']], payments.get(row['invoice_id'], {}))
            if repair is None:
                continue
            before, values, new_values = repair
            changes.append(dict(values, invoice_id=row['invoice_id'],
                history_ref='IHT-0278-'+str(row['invoice_id']),
                receipt=values['gr_status'] in ('POD', 'GR'),
                paid=values['payment_status'] == 'PAID',
                previous_json=json.dumps({'values': before}, ensure_ascii=False),
                new_json=json.dumps(new_values, ensure_ascii=False)))
        if not changes:
            continue
        connection.execute(sa.text("""
          UPDATE invoices SET asn_number=:asn_number,gr_number=:gr_number,
            sus_number=:nupco_invoice_number,gr_status=:gr_status,
            receipt=:receipt,paid=:paid,
            payment_date=CAST(:payment_date AS date),
            workflow_version=workflow_version+1,updated_at=now()
          WHERE id=:invoice_id
        """), changes)
        connection.execute(sa.text("""
          UPDATE invoice_workflows SET proforma_number=:proforma_number,rgr_number=:rgr_number,
            marketplace_reference=:marketplace_reference,nupco_gr_number=:nupco_gr_number,
            nupco_invoice_number=:nupco_invoice_number,hospital_portal_reference=:hospital_portal_reference,
            hospital_approval_reference=:hospital_approval_reference,payment_reference=:payment_reference,
            payment_status=:payment_status,updated_at=now()
          WHERE invoice_id=:invoice_id
        """), changes)
        connection.execute(sa.text("""
          INSERT INTO invoice_history(history_ref,invoice_id,action,previous_values,new_values,
            reason,actor_name,created_at)
          VALUES(:history_ref,:invoice_id,'HISTORICAL_DOCUMENTS_IMPORTED',
            CAST(:previous_json AS jsonb),CAST(:new_json AS jsonb),
            'Retain saved whole historical references and partial-payment evidence after invoice-level restoration.',
            'System migration 0278',now())
        """), changes)


def downgrade():
    raise RuntimeError('Historical evidence is permanent. Use a reviewed forward migration.')
