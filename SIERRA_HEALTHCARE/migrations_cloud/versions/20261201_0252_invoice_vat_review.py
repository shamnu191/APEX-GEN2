"""Require evidence before treating a migrated invoice VAT candidate as established.

0249 retained issued invoice values and, where current PO pricing matched, stored
a possible VAT/net split. A present PO match cannot prove the rate used when an
older invoice was issued. This correction changes only the review flag.

An invoice created by the canonical invoice service has INVOICE_CREATED history
and an actual creation-time snapshot. An older line can instead have an explicit,
reasoned LEGACY_INFORMATION_REVIEWED history entry for that exact line, whose VAT
and net unit price still match the stored snapshot. Both forms of evidence are
excluded. A review of only the invoice date, currency or classification does not
establish any line's VAT. Existing review flags are never cleared here.
"""
import logging

from alembic import op
import sqlalchemy as sa

revision = '20261201_0252_invoice_vat_review'
down_revision = '20261201_0251_drq_legacy_cycles'
branch_labels = None
depends_on = None

_TARGET = """
    NOT EXISTS (
        SELECT 1 FROM public.invoice_history created
        WHERE created.invoice_id = line.invoice_id
          AND created.action = 'INVOICE_CREATED'
    )
    AND NOT EXISTS (
        SELECT 1
        FROM public.invoice_history reviewed
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE WHEN jsonb_typeof(reviewed.new_values -> 'line_reviews') = 'array'
                 THEN reviewed.new_values -> 'line_reviews' ELSE '[]'::jsonb END
        ) AS entries(entry)
        WHERE reviewed.invoice_id = line.invoice_id
          AND reviewed.action = 'LEGACY_INFORMATION_REVIEWED'
          AND length(btrim(coalesce(reviewed.reason, ''))) > 0
          AND length(btrim(coalesce(reviewed.actor_name, ''))) > 0
          AND entry ->> 'invoice_line_id' = line.id::text
          AND CASE
                WHEN entry -> 'new' ->> 'vat_rate' ~ '^[+-]?[0-9]{1,30}([.][0-9]{1,30})?([eE][+-]?[0-9]{1,3})?$'
                THEN (entry -> 'new' ->> 'vat_rate')::numeric
              END = line.vat_rate
          AND CASE
                WHEN entry -> 'new' ->> 'net_unit_price' ~ '^[+-]?[0-9]{1,30}([.][0-9]{1,30})?([eE][+-]?[0-9]{1,3})?$'
                THEN (entry -> 'new' ->> 'net_unit_price')::numeric
              END = line.net_unit_price
    )
"""


def candidate_counts(connection):
    """Read-only counts of the exact provenance predicate used by the update."""
    result = connection.execute(sa.text("""
        SELECT count(*) AS unproven_lines,
               count(DISTINCT line.invoice_id) AS unproven_invoices,
               count(*) FILTER (WHERE line.financial_review IS DISTINCT FROM true)
                   AS newly_flagged_lines
        FROM public.invoice_lines line WHERE """ + _TARGET)).mappings().one()
    return {key: int(value) for key, value in result.items()}


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Invoice VAT provenance review belongs only to the identified Healthcare database.']
    if not {'invoices', 'invoice_lines', 'invoice_history'} <= tables:
        return ['Canonical Healthcare invoices, invoice lines and invoice history are required.']
    required = {
        'invoice_lines': {'id', 'invoice_id', 'financial_review', 'vat_rate', 'net_unit_price'},
        'invoice_history': {'invoice_id', 'action', 'new_values', 'reason', 'actor_name'},
    }
    for table, expected in required.items():
        columns = {column['name'] for column in inspector.get_columns(table, schema='public')}
        if not expected <= columns:
            return ['The canonical invoice VAT snapshot and audit columns are incomplete.']
    if applied and candidate_counts(connection)['newly_flagged_lines']:
        return ['Some invoice lines without creation-time or exact-line reviewed VAT evidence are not flagged for review.']
    return []


def upgrade():
    connection = op.get_bind()
    op.execute("SET LOCAL lock_timeout='5s'")
    if errors := precheck(connection):
        raise RuntimeError('0252 invoice VAT provenance precheck: ' + ' '.join(errors))
    # Keep the evidence read and flag update atomic with an in-flight VAT review.
    # A busy system fails safely at the bounded lock timeout and can be retried.
    op.execute('LOCK TABLE public.invoice_lines, public.invoice_history IN SHARE ROW EXCLUSIVE MODE')
    scope = candidate_counts(connection)
    logging.getLogger('alembic.runtime.migration').info(
        'Invoice VAT provenance scope: %s unproven lines across %s invoices; %s new review flags.',
        scope['unproven_lines'], scope['unproven_invoices'], scope['newly_flagged_lines'])
    connection.execute(sa.text("""
        UPDATE public.invoice_lines AS line SET financial_review = true
        WHERE line.financial_review IS DISTINCT FROM true AND """ + _TARGET))
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0252 invoice VAT provenance verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only VAT provenance correction; an unverified historical rate cannot be declared established by downgrade.')
