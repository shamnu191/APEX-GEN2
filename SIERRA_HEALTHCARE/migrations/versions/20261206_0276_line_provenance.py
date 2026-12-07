"""Restore inherited historical auto-field provenance from existing audit evidence."""
from alembic import op
import sqlalchemy as sa

revision = '20261206_0276_line_provenance'
down_revision = '20261206_0276_line_workflow'
branch_labels = None
depends_on = None


def upgrade():
    # Earlier historical import revisions used "automatically_populated". This
    # metadata-only repair reads their actual audit evidence; it never changes a
    # document field, financial quantity, payment event, identity or stock row.
    # A later explicit value is not relabelled as an automatically filled value.
    # Ambiguous header-to-line scope stays unallocated and available for review.
    op.execute(sa.text("""
      WITH legacy_lines AS (
        SELECT w.id,w.invoice_line_id,l.invoice_id,w.asn_delivery_date,w.proforma_number,
          coalesce(w.provenance->>'inherited_uniform_header','false')='true' AS coherent
        FROM invoice_line_workflows w JOIN invoice_lines l ON l.id=w.invoice_line_id
        WHERE w.provenance->>'source'='migration_0276_legacy_header'
      ), recorded AS (
        SELECT DISTINCT ON (w.id,e.key) w.id,h.id AS history_id,e.key,e.value,
          w.coherent AND (
            e.key='asn_delivery_date' AND e.value->>'value'=w.asn_delivery_date::text OR
            e.key='proforma_number' AND e.value->>'value'=w.proforma_number
          ) AS attributable
        FROM legacy_lines w JOIN invoice_history h ON h.invoice_id=w.invoice_id
        CROSS JOIN LATERAL jsonb_each(
          CASE WHEN jsonb_typeof(h.new_values->'auto_populated')='object'
            THEN h.new_values->'auto_populated' ELSE '{}'::jsonb END ||
          CASE WHEN jsonb_typeof(h.new_values->'automatically_populated')='object'
            THEN h.new_values->'automatically_populated' ELSE '{}'::jsonb END
        ) e
        WHERE h.action='HISTORICAL_DOCUMENTS_IMPORTED'
          AND e.key IN ('asn_delivery_date','proforma_number')
          AND jsonb_typeof(e.value)='object' AND e.value->>'value' IS NOT NULL
        ORDER BY w.id,e.key,h.id DESC
      ), evidence AS (
        SELECT id,
          coalesce(jsonb_object_agg(key,value) FILTER (WHERE attributable),'{}'::jsonb) AS assigned,
          coalesce(jsonb_object_agg(key,value) FILTER (WHERE NOT coalesce(attributable,false)),'{}'::jsonb) AS unallocated,
          jsonb_agg(jsonb_build_object('history_id',history_id::text,'field',key,'evidence',value) ORDER BY key) AS records
        FROM recorded GROUP BY id
      )
      UPDATE invoice_line_workflows w SET provenance=w.provenance || jsonb_build_object(
        'auto_populated',e.assigned || CASE WHEN jsonb_typeof(w.provenance->'auto_populated')='object'
          THEN w.provenance->'auto_populated' ELSE '{}'::jsonb END,
        'legacy_auto_population_evidence',jsonb_build_object(
          'source','existing_historical_import_audit','records',e.records,
          'unallocated_or_changed_fields',e.unallocated)
      ) FROM evidence e WHERE e.id=w.id
    """))


def downgrade():
    raise RuntimeError('Historical evidence provenance is permanent. Use a reviewed forward migration.')
