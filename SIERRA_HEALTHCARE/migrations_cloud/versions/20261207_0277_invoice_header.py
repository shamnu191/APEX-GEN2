"""Restore one invoice-level tracking snapshot without deleting line evidence."""
from alembic import op
import sqlalchemy as sa

revision = '20261207_0277_invoice_header'
down_revision = '20261206_0276_line_provenance'
branch_labels = None
depends_on = None


def upgrade():
    # Concatenated references cannot safely be restricted to VARCHAR(160) or
    # indexed by a size-limited btree entry. No reference components are split.
    for index in ('rgr','nupco_invoice','proforma','nupco_gr'):
        op.drop_index('ix_invoice_workflow_'+index, table_name='invoice_workflows')
    for field in ('asn_number','gr_number','sus_number'):
        op.alter_column('invoices',field,type_=sa.Text())
    for field in ('proforma_number','rgr_number','nupco_gr_number','nupco_invoice_number',
                  'hospital_portal_reference','hospital_approval_reference','payment_reference'):
        op.alter_column('invoice_workflows',field,type_=sa.Text())
    op.add_column('invoice_workflows',sa.Column('marketplace_reference',sa.Text(),nullable=True))
    for index,field in (('rgr','rgr_number'),('nupco_invoice','nupco_invoice_number'),
                        ('proforma','proforma_number'),('nupco_gr','nupco_gr_number')):
        op.create_index('ix_invoice_workflow_'+index,'invoice_workflows',[field],postgresql_using='hash')
    # The archive is deliberately retained, including cancelled/retired lines,
    # old payments and canonical external submission IDs. Only current evidence
    # contributes to the restored header; original line rows remain untouched.
    op.execute(sa.text("""
      CREATE TEMP TABLE apex_0277_header_evidence ON COMMIT DROP AS
      WITH active_lines AS (
        SELECT l.invoice_id,l.id AS line_id,l.delivery_classification,w.*
        FROM invoice_lines l JOIN invoices i ON i.id=l.invoice_id
        LEFT JOIN invoice_line_workflows w ON w.invoice_line_id=l.id
        WHERE i.status='CANCELLED' OR greatest(0,l.invoice_qty+l.amendment_qty_delta-l.cancelled_qty)>0
      ), statuses AS (
        SELECT invoice_id,
          max(CASE gr_status WHEN 'GR' THEN 2 WHEN 'POD' THEN 1 ELSE 0 END) AS gr_rank,
          bool_and(coalesce(payment_status,'PENDING')='PAID') AS all_paid,
          bool_or(payment_status IN ('PAID','PARTIAL')) AS any_paid,
          max(payment_date) AS latest_payment_date, max(asn_delivery_date) AS latest_asn_date,
          max(gr_received_at) AS gr_at, max(asn_added_at) AS asn_at, max(gr_added_at) AS nupco_asn_gr_at,
          max(proforma_added_at) AS proforma_at, max(rgr_added_at) AS rgr_at,
          max(nupco_gr_added_at) AS nupco_gr_at, max(nupco_invoice_added_at) AS nupco_invoice_at,
          max(hospital_portal_added_at) AS hospital_at, max(hospital_approval_added_at) AS approval_at,
          max(payment_added_at) AS payment_at,
          bool_or(hospital_approval_status='APPROVED') AS approved,
          bool_or(hospital_approval_status='REJECTED') AS rejected,
          bool_and(delivery_classification='HISTORICAL') AS historical
        FROM active_lines GROUP BY invoice_id HAVING count(id)>0
      ), ref_rows AS (
        SELECT a.invoice_id,a.line_id,v.key,v.val
        FROM active_lines a CROSS JOIN LATERAL (VALUES
          ('asn_number',a.asn_number),('gr_number',a.gr_number),
          ('nupco_gr_number',a.gr_number),('nupco_gr_number',a.nupco_gr_number),
          ('proforma_number',a.proforma_number),('rgr_number',a.rgr_number),
          ('marketplace_reference',a.marketplace_reference),('nupco_invoice_number',a.nupco_invoice_number),
          ('hospital_portal_reference',a.hospital_portal_reference),
          ('hospital_approval_reference',a.hospital_approval_reference),('payment_reference',a.payment_reference)
        ) v(key,val) WHERE v.val IS NOT NULL AND btrim(v.val)<>''
      ), distinct_refs AS (
        SELECT invoice_id,key,val,min(line_id) AS first_line
        FROM ref_rows GROUP BY invoice_id,key,val
      ), ref_groups AS (
        SELECT invoice_id,key,string_agg(val,' - ' ORDER BY first_line,val) AS combined,
          jsonb_agg(val ORDER BY first_line,val) AS components
        FROM distinct_refs GROUP BY invoice_id,key
      ), refs AS (
        SELECT invoice_id,jsonb_object_agg(key,combined) AS vals,jsonb_object_agg(key,components) AS components
        FROM ref_groups GROUP BY invoice_id
      ), old_history AS (
        SELECT DISTINCT ON (invoice_id) invoice_id,new_values FROM invoice_history
        WHERE action='HISTORICAL_DOCUMENTS_IMPORTED' ORDER BY invoice_id,id DESC
      )
      SELECT s.*,coalesce(r.vals,'{}'::jsonb) AS refs,coalesce(r.components,'{}'::jsonb) AS components,
        coalesce(h.new_values,'{}'::jsonb) AS old_history,
        to_jsonb(i) AS original_invoice,to_jsonb(w) AS original_workflow,
        CASE WHEN s.gr_rank=2 OR i.gr_status='GR' THEN 'GR'
             WHEN s.gr_rank=1 OR i.gr_status='POD' THEN 'POD' ELSE 'NO' END AS new_gr,
        CASE WHEN i.paid OR w.payment_status='PAID' OR s.all_paid THEN 'PAID'
             WHEN w.payment_status='PARTIAL' OR s.any_paid THEN 'PARTIAL' ELSE 'PENDING' END AS new_payment,
        greatest(i.payment_date,s.latest_payment_date) AS new_payment_date
      FROM statuses s JOIN invoices i ON i.id=s.invoice_id
      LEFT JOIN invoice_workflows w ON w.invoice_id=s.invoice_id
      LEFT JOIN refs r ON r.invoice_id=s.invoice_id LEFT JOIN old_history h ON h.invoice_id=s.invoice_id
    """))
    op.execute(sa.text("""
      INSERT INTO invoice_workflows(workflow_ref,invoice_id,created_at,updated_at)
      SELECT 'IWF-0277-'||e.invoice_id,e.invoice_id,now(),now() FROM apex_0277_header_evidence e
      WHERE NOT EXISTS(SELECT 1 FROM invoice_workflows w WHERE w.invoice_id=e.invoice_id)
    """))
    op.execute(sa.text("""
      UPDATE invoices i SET gr_status=e.new_gr,receipt=e.new_gr IN ('POD','GR'),
        gr_received_at=coalesce(greatest(i.gr_received_at,e.gr_at),i.gr_received_at),
        paid=e.new_payment='PAID',payment_date=e.new_payment_date,
        asn_number=coalesce(e.refs->>'asn_number',i.asn_number),
        gr_number=coalesce(e.refs->>'nupco_gr_number',i.gr_number),
        sus_number=coalesce(e.refs->>'nupco_invoice_number',i.sus_number),
        workflow_version=i.workflow_version+1
      FROM apex_0277_header_evidence e WHERE i.id=e.invoice_id
    """))
    op.execute(sa.text("""
      UPDATE invoice_workflows w SET
        asn_delivery_date=coalesce(greatest(w.asn_delivery_date,e.latest_asn_date),
           CASE WHEN e.historical THEN i.invoice_date END),
        asn_added_at=coalesce(greatest(w.asn_added_at,e.asn_at),w.asn_added_at),
        gr_added_at=coalesce(greatest(w.gr_added_at,e.nupco_asn_gr_at),w.gr_added_at),
        proforma_number=coalesce(e.refs->>'proforma_number',w.proforma_number,
           CASE WHEN e.historical THEN coalesce(e.refs->>'rgr_number',w.rgr_number) END),
        proforma_added_at=greatest(w.proforma_added_at,e.proforma_at),
        rgr_number=coalesce(e.refs->>'rgr_number',w.rgr_number),rgr_added_at=greatest(w.rgr_added_at,e.rgr_at),
        nupco_gr_number=coalesce(e.refs->>'nupco_gr_number',w.nupco_gr_number,i.gr_number),
        nupco_gr_added_at=greatest(w.nupco_gr_added_at,e.nupco_gr_at,e.nupco_asn_gr_at),
        nupco_invoice_number=coalesce(e.refs->>'nupco_invoice_number',w.nupco_invoice_number,i.sus_number),
        nupco_invoice_added_at=greatest(w.nupco_invoice_added_at,e.nupco_invoice_at),
        marketplace_reference=coalesce(e.refs->>'marketplace_reference',e.old_history->'values'->>'marketplace_reference'),
        hospital_portal_reference=coalesce(e.refs->>'hospital_portal_reference',w.hospital_portal_reference),
        hospital_portal_status=CASE WHEN coalesce(e.refs->>'hospital_portal_reference',w.hospital_portal_reference) IS NOT NULL THEN 'UPLOADED' ELSE w.hospital_portal_status END,
        hospital_portal_added_at=greatest(w.hospital_portal_added_at,e.hospital_at),
        hospital_approval_status=CASE WHEN e.approved AND NOT e.rejected THEN 'APPROVED' WHEN e.rejected AND NOT e.approved THEN 'REJECTED' ELSE w.hospital_approval_status END,
        hospital_approval_reference=coalesce(e.refs->>'hospital_approval_reference',w.hospital_approval_reference),
        hospital_approval_added_at=greatest(w.hospital_approval_added_at,e.approval_at),
        payment_status=e.new_payment,payment_reference=coalesce(e.refs->>'payment_reference',w.payment_reference),
        payment_added_at=greatest(w.payment_added_at,e.payment_at),updated_at=now()
      FROM apex_0277_header_evidence e JOIN invoices i ON i.id=e.invoice_id WHERE w.invoice_id=e.invoice_id
    """))
    # The archived lines and the previous header remain exact original evidence.
    # Historical import reads this single consolidated snapshot. No receipt or
    # payment events are manufactured; no line identity or quantity changes.
    op.execute(sa.text("""
      INSERT INTO invoice_history(history_ref,invoice_id,action,previous_values,new_values,reason,actor_name,created_at)
      SELECT 'IHT-0277-'||e.invoice_id,e.invoice_id,
        CASE WHEN e.historical THEN 'HISTORICAL_DOCUMENTS_IMPORTED' ELSE 'INVOICE_TRACKING_CONSOLIDATED' END,
        jsonb_build_object('invoice',e.original_invoice,'workflow',e.original_workflow),
        e.old_history || jsonb_build_object('classification',CASE WHEN e.historical THEN 'HISTORICAL' ELSE 'NEW' END,
          'source','migration_0277_invoice_header','line_evidence_retained',true,
          'reference_components',coalesce(e.old_history->'reference_components','{}'::jsonb)||e.components,
          'legacy_status_values',coalesce(e.old_history->'legacy_status_values','{}'::jsonb),
          'values',coalesce(e.old_history->'values','{}'::jsonb)||jsonb_strip_nulls(jsonb_build_object(
            'gr_status',i.gr_status,'asn_number',i.asn_number,'gr_number',i.gr_number,'asn_delivery_date',w.asn_delivery_date,
            'proforma_number',w.proforma_number,'rgr_number',w.rgr_number,'marketplace_reference',w.marketplace_reference,
            'nupco_gr_number',w.nupco_gr_number,'nupco_invoice_number',w.nupco_invoice_number,
            'hospital_portal_reference',w.hospital_portal_reference,'hospital_approval_status',w.hospital_approval_status,
            'payment_status',w.payment_status,'payment_date',i.payment_date))),
        'Restore invoice-level tracking; original line-level document and payment evidence retained.',
        'System migration 0277',now()
      FROM apex_0277_header_evidence e JOIN invoices i ON i.id=e.invoice_id
      JOIN invoice_workflows w ON w.invoice_id=e.invoice_id
    """))


def downgrade():
    raise RuntimeError('Consolidated invoice history is permanent. Use a reviewed forward migration.')
