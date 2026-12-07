"""Independent invoice-line document evidence with provenance-preserving inheritance."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261206_0276_line_workflow'
down_revision = '20261206_0273_dn_po_corrections'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    text_fields=('asn_number','gr_number','proforma_number','rgr_number','marketplace_reference',
        'nupco_gr_number','nupco_invoice_number','hospital_portal_reference','hospital_approval_reference','payment_reference')
    stamps=('gr_received_at','asn_added_at','gr_added_at','proforma_added_at','rgr_added_at',
        'marketplace_added_at','marketplace_approved_at','nupco_gr_added_at','nupco_invoice_added_at',
        'hospital_portal_added_at','hospital_approval_added_at','payment_added_at')
    op.create_table('invoice_line_workflows',
        sa.Column('id',sa.BigInteger(),sa.Identity(),primary_key=True),
        sa.Column('line_workflow_ref',sa.String(40),nullable=False),
        sa.Column('invoice_line_id',sa.BigInteger(),sa.ForeignKey('invoice_lines.id',ondelete='RESTRICT'),nullable=False),
        *[sa.Column(key,sa.String(160)) for key in text_fields],
        *[sa.Column(key,sa.DateTime(timezone=True)) for key in stamps],
        sa.Column('gr_status',sa.String(12),nullable=False,server_default='NO'),
        sa.Column('hospital_portal_status',sa.String(16),nullable=False,server_default='PENDING'),
        sa.Column('hospital_approval_status',sa.String(16),nullable=False,server_default='PENDING'),
        sa.Column('payment_status',sa.String(16),nullable=False,server_default='PENDING'),
        sa.Column('payment_date',sa.Date()),sa.Column('asn_delivery_date',sa.Date()),
        sa.Column('asn_booking_id',sa.BigInteger(),sa.ForeignKey('asn_booking_headers.id',ondelete='RESTRICT')),
        sa.Column('marketplace_submission_id',sa.BigInteger(),sa.ForeignKey('invoice_marketplace_submissions.id',ondelete='RESTRICT')),
        sa.Column('final_submission_id',sa.BigInteger(),sa.ForeignKey('invoice_final_submissions.id',ondelete='RESTRICT')),
        sa.Column('provenance',postgresql.JSONB(),nullable=False,server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('updated_by_user_id',sa.BigInteger(),sa.ForeignKey('users.id',ondelete='SET NULL')),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.UniqueConstraint('line_workflow_ref',name='uq_invoice_line_workflows_line_workflow_ref'),
        sa.UniqueConstraint('invoice_line_id',name='uq_invoice_line_workflows_invoice_line_id'),
        sa.CheckConstraint("gr_status IN ('NO','POD','GR','REVIEW')",name='ck_invoice_line_workflow_gr'),
        sa.CheckConstraint("payment_status IN ('PENDING','PARTIAL','PAID')",name='ck_invoice_line_workflow_payment'),
        sa.CheckConstraint("hospital_portal_status IN ('PENDING','UPLOADED')",name='ck_invoice_line_workflow_portal'),
        sa.CheckConstraint("hospital_approval_status IN ('PENDING','APPROVED','REJECTED')",name='ck_invoice_line_workflow_approval'))
    for suffix,columns in (
        ('payment',['payment_status','invoice_line_id']),('gr',['gr_status','invoice_line_id']),
        ('payment_date',['payment_date','invoice_line_id']),('asn',['asn_number']),('proforma',['proforma_number']),
        ('rgr',['rgr_number']),('nupco_gr',['nupco_gr_number']),('nupco_invoice',['nupco_invoice_number']),
        ('marketplace',['marketplace_submission_id','invoice_line_id']),('final',['final_submission_id','invoice_line_id'])):
        op.create_index('ix_invoice_line_workflow_'+suffix,'invoice_line_workflows',columns)
    op.add_column('invoice_payments',sa.Column('invoice_line_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_invoice_payments_invoice_line_id_invoice_lines','invoice_payments','invoice_lines',['invoice_line_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_invoice_payments_invoice_line_id','invoice_payments',['invoice_line_id'])

    # Original header/workflow/audit rows remain intact. A uniform established
    # header applied to its existing lines; contradictory mixed legacy families
    # cannot be allocated by guessing. Partial payment is explicitly unallocated.
    op.execute(sa.text("""
      WITH typed AS (
        SELECT l.id,l.invoice_id,
          CASE WHEN l.operations_order_line_id IS NULL THEN 'direct_customers'
               WHEN p.workflow_key='CELIAC_TENDER' OR cp.workflow_key='CELIAC_TENDER' THEN 'celiac_tender'
               ELSE CASE btrim(regexp_replace(lower(coalesce(p.name,o.type,'')),'[^a-z0-9]+',' ','g'))
                 WHEN 'bags tender' THEN 'bags_tender' WHEN 'bags' THEN 'bags_tender' WHEN 'bag tender' THEN 'bags_tender'
                 WHEN 'direct purchase' THEN 'direct_purchase' WHEN 'formula tender' THEN 'formula_tender' WHEN 'formula' THEN 'formula_tender'
                 WHEN 'celiac tender' THEN 'celiac_tender' WHEN 'celiac' THEN 'celiac_tender'
                 WHEN 'low protein tender' THEN 'low_protein_tender' WHEN 'low protein' THEN 'low_protein_tender'
                 WHEN 'gluten free tender' THEN 'gluten_free_tender' WHEN 'gluten free' THEN 'gluten_free_tender'
                 WHEN 'marketplace' THEN 'marketplace' WHEN 'market place' THEN 'marketplace'
                 WHEN 'hospital po' THEN 'hospital_po' WHEN 'hospital' THEN 'hospital_po'
                 WHEN 'direct customers' THEN 'direct_customers' ELSE 'review' END END AS kind
        FROM invoice_lines l LEFT JOIN operations_order_lines o ON o.id=l.operations_order_line_id
        LEFT JOIN po_types p ON p.id=o.po_type_id LEFT JOIN po_types cp ON cp.id=p.canonical_type_id
      ), uniform_base AS (
        SELECT invoice_id,count(DISTINCT kind)=1 AND min(kind)<>'review' AS coherent,min(kind) AS kind
        FROM typed GROUP BY invoice_id
      ), uniform AS (
        SELECT u.invoice_id,u.kind,u.coherent AND (w.resolved_operation_type IS NULL OR w.resolved_operation_type=u.kind) AS coherent
        FROM uniform_base u LEFT JOIN invoice_workflows w ON w.invoice_id=u.invoice_id
      ), evidence AS (
        SELECT DISTINCT ON (invoice_id) invoice_id,new_values FROM invoice_history
        WHERE action='HISTORICAL_DOCUMENTS_IMPORTED' ORDER BY invoice_id,id DESC
      )
      INSERT INTO invoice_line_workflows (
        line_workflow_ref,invoice_line_id,gr_status,gr_received_at,asn_number,gr_number,
        asn_booking_id,asn_delivery_date,asn_added_at,gr_added_at,proforma_number,proforma_added_at,
        rgr_number,rgr_added_at,marketplace_reference,marketplace_submission_id,marketplace_added_at,marketplace_approved_at,
        nupco_gr_number,nupco_gr_added_at,nupco_invoice_number,nupco_invoice_added_at,final_submission_id,
        hospital_portal_status,hospital_portal_reference,hospital_portal_added_at,hospital_approval_status,
        hospital_approval_reference,hospital_approval_added_at,payment_status,payment_date,payment_reference,payment_added_at,
        provenance,created_by_user_id,updated_by_user_id)
      SELECT 'ILW-LEGACY-'||l.id,l.id,
        CASE WHEN u.coherent THEN i.gr_status ELSE 'REVIEW' END,
        CASE WHEN u.coherent THEN i.gr_received_at END,
        CASE WHEN u.coherent THEN i.asn_number END,CASE WHEN u.coherent THEN i.gr_number END,
        CASE WHEN u.coherent THEN w.asn_booking_id END,CASE WHEN u.coherent THEN w.asn_delivery_date END,
        CASE WHEN u.coherent THEN w.asn_added_at END,CASE WHEN u.coherent THEN w.gr_added_at END,
        CASE WHEN u.coherent THEN w.proforma_number END,CASE WHEN u.coherent THEN w.proforma_added_at END,
        CASE WHEN u.coherent THEN w.rgr_number END,CASE WHEN u.coherent THEN w.rgr_added_at END,
        CASE WHEN u.coherent THEN coalesce(m.external_reference,e.new_values->'values'->>'marketplace_reference') END,
        CASE WHEN u.coherent THEN ml.submission_id END,CASE WHEN u.coherent THEN m.submitted_at END,
        CASE WHEN u.coherent THEN m.approved_at END,
        CASE WHEN u.coherent THEN w.nupco_gr_number END,CASE WHEN u.coherent THEN w.nupco_gr_added_at END,
        CASE WHEN u.coherent THEN w.nupco_invoice_number END,CASE WHEN u.coherent THEN w.nupco_invoice_added_at END,
        CASE WHEN u.coherent THEN fl.final_submission_id END,
        CASE WHEN u.coherent THEN coalesce(w.hospital_portal_status,'PENDING') ELSE 'PENDING' END,
        CASE WHEN u.coherent THEN w.hospital_portal_reference END,CASE WHEN u.coherent THEN w.hospital_portal_added_at END,
        CASE WHEN u.coherent THEN coalesce(w.hospital_approval_status,'PENDING') ELSE 'PENDING' END,
        CASE WHEN u.coherent THEN w.hospital_approval_reference END,CASE WHEN u.coherent THEN w.hospital_approval_added_at END,
        CASE WHEN u.coherent AND (i.paid OR w.payment_status='PAID') THEN 'PAID' ELSE 'PENDING' END,
        CASE WHEN u.coherent AND (i.paid OR w.payment_status='PAID') THEN i.payment_date END,
        CASE WHEN u.coherent AND (i.paid OR w.payment_status='PAID') THEN w.payment_reference END,
        CASE WHEN u.coherent AND (i.paid OR w.payment_status='PAID') THEN w.payment_added_at END,
        jsonb_build_object('source','migration_0276_legacy_header','invoice_id',i.id::text,
          'invoice_workflow_id',w.id::text,'inherited_uniform_header',u.coherent,
          'classification',CASE WHEN l.delivery_classification='HISTORICAL' THEN 'HISTORICAL' ELSE 'NEW' END,
          'legacy_status_values',coalesce(e.new_values->'legacy_status_values','{}'::jsonb),
          'auto_populated',coalesce(e.new_values->'auto_populated','{}'::jsonb),
          'legacy_header_snapshot',jsonb_build_object('gr_status',i.gr_status,'asn_number',i.asn_number,'gr_number',i.gr_number,'paid',i.paid,'payment_date',i.payment_date,'workflow',to_jsonb(w)),
          'unallocated_legacy_workflow',CASE WHEN u.coherent THEN '{}'::jsonb ELSE jsonb_build_object('workflow',to_jsonb(w),'historical_evidence',e.new_values) END,
          'unallocated_payment',CASE WHEN w.payment_status='PARTIAL' OR (NOT u.coherent AND (i.paid OR w.payment_status='PAID'))
              THEN jsonb_build_object('payment_status',coalesce(w.payment_status,'PAID'),'allocation','not established') ELSE '{}'::jsonb END),
        i.created_by_user_id,i.updated_by_user_id
      FROM invoice_lines l JOIN invoices i ON i.id=l.invoice_id JOIN uniform u ON u.invoice_id=i.id
      LEFT JOIN invoice_workflows w ON w.invoice_id=i.id LEFT JOIN evidence e ON e.invoice_id=i.id
      LEFT JOIN invoice_marketplace_links ml ON ml.invoice_id=i.id LEFT JOIN invoice_marketplace_submissions m ON m.id=ml.submission_id
      LEFT JOIN invoice_final_submission_links fl ON fl.invoice_id=i.id
    """))


def downgrade():
    raise RuntimeError('Invoice-line workflow identities and historical evidence are permanent. Use a reviewed forward migration.')
