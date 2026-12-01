"""Add persistent Operations invoicing workflow without replacing issued records."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '20261201_0249_invoicing'
down_revision = '20261129_0240_asn_review'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare' or 'alembic_version_life' in tables:
        return ['Operations invoicing belongs only to the identified Healthcare database.']
    if not {'invoices','invoice_lines','operations_order_lines','reference_counters'} <= tables:
        return ['Canonical Healthcare invoice/operations/reference tables are missing.']
    if applied and 'invoice_cancellations' not in tables:
        return ['Invoice workflow schema is incomplete.']
    return []


def _reserve(connection, prefix, count):
    if not count:
        return 0
    final = connection.scalar(sa.text("""
        INSERT INTO reference_counters(prefix,business_date,last_value,updated_at)
        VALUES(:prefix,DATE '1970-01-01',:count,now())
        ON CONFLICT ON CONSTRAINT uq_reference_counter_prefix_date
        DO UPDATE SET last_value=reference_counters.last_value+EXCLUDED.last_value,updated_at=now()
        RETURNING last_value
    """), {'prefix':prefix,'count':count})
    return int(final)-count


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection):
        raise RuntimeError('0249 invoicing precheck: '+' '.join(errors))
    op.add_column('invoices', sa.Column('invoice_date',sa.Date()))
    op.add_column('invoices', sa.Column('currency',sa.String(3)))
    op.add_column('invoices', sa.Column('gr_status',sa.String(12),nullable=False,server_default='NO'))
    op.add_column('invoices', sa.Column('gr_received_at',sa.DateTime(timezone=True)))
    op.add_column('invoices', sa.Column('workflow_version',sa.BigInteger(),nullable=False,server_default='1'))
    op.add_column('invoices', sa.Column('external_reconciliation_required',sa.Boolean(),nullable=False,server_default=sa.false()))
    op.create_check_constraint('ck_invoices_gr_status','invoices',"gr_status IN ('NO','POD','GR','REVIEW')")
    op.create_check_constraint('ck_invoices_workflow_version','invoices','workflow_version > 0')
    op.create_index('ix_invoices_invoice_date','invoices',['invoice_date','id'])
    op.create_index('ix_invoices_gr_status','invoices',['gr_status','id'])
    op.add_column('invoice_lines',sa.Column('line_ref',sa.String(40)))
    op.add_column('invoice_lines',sa.Column('cancelled_qty',sa.BigInteger(),nullable=False,server_default='0'))
    op.add_column('invoice_lines',sa.Column('net_unit_price',sa.Numeric(24,9)))
    op.add_column('invoice_lines',sa.Column('vat_rate',sa.Numeric(6,3)))
    op.add_column('invoice_lines',sa.Column('financial_review',sa.Boolean(),nullable=False,server_default=sa.false()))
    op.create_check_constraint('ck_invoice_lines_cancelled_qty','invoice_lines','cancelled_qty >= 0 AND cancelled_qty <= invoice_qty')
    op.create_check_constraint('ck_invoice_lines_vat_snapshot','invoice_lines','vat_rate IS NULL OR vat_rate BETWEEN 0 AND 100')
    count = connection.scalar(sa.text('SELECT count(*) FROM invoice_lines'))
    offset = _reserve(connection,'INL',count)
    connection.execute(sa.text("""WITH numbered AS (SELECT id,row_number() OVER(ORDER BY id)+:offset AS seq FROM invoice_lines)
        UPDATE invoice_lines l SET line_ref='INL-'||lpad(n.seq::text,6,'0') FROM numbered n WHERE n.id=l.id"""),{'offset':offset})
    op.alter_column('invoice_lines','line_ref',nullable=False)
    op.create_unique_constraint('uq_invoice_lines_ref','invoice_lines',['line_ref'])
    # A Boolean Receipt never distinguished POD from GR. Retain it and request review.
    connection.execute(sa.text("UPDATE invoices SET gr_status='REVIEW' WHERE receipt=true"))
    # Only matching canonical issued inclusive pricing establishes a usable VAT snapshot.
    # Derive net from the immutable issued inclusive amount, preserving historical money.
    connection.execute(sa.text("""UPDATE invoice_lines i SET vat_rate=o.vat_rate,
        net_unit_price=round(i.unit_price/(1+o.vat_rate::numeric/100),9)
        FROM operations_order_lines o WHERE o.id=i.operations_order_line_id
        AND o.vat_rate IS NOT NULL AND o.price_w_vat=i.unit_price
        AND round(i.invoice_qty*i.unit_price,3)=i.line_value"""))
    connection.execute(sa.text("UPDATE invoice_lines SET financial_review=true WHERE vat_rate IS NULL OR net_unit_price IS NULL"))
    connection.execute(sa.text("UPDATE invoice_lines l SET cancelled_qty=l.invoice_qty FROM invoices i WHERE i.id=l.invoice_id AND i.status='CANCELLED'"))
    op.create_table('invoice_workflows',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('workflow_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('resolved_operation_type', sa.String(32)),
        sa.Column('classification_reason', sa.Text),
        sa.Column('classified_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('classified_at', sa.DateTime(timezone=True)),
        sa.Column('asn_booking_id', sa.BigInteger, sa.ForeignKey('asn_booking_headers.id', ondelete='RESTRICT')),
        sa.Column('asn_delivery_date', sa.Date),
        sa.Column('asn_added_at', sa.DateTime(timezone=True)),
        sa.Column('gr_added_at', sa.DateTime(timezone=True)),
        sa.Column('proforma_number', sa.String(160)),
        sa.Column('proforma_added_at', sa.DateTime(timezone=True)),
        sa.Column('rgr_number', sa.String(160)),
        sa.Column('rgr_added_at', sa.DateTime(timezone=True)),
        sa.Column('nupco_gr_number', sa.String(160)),
        sa.Column('nupco_gr_added_at', sa.DateTime(timezone=True)),
        sa.Column('nupco_invoice_number', sa.String(160)),
        sa.Column('nupco_invoice_added_at', sa.DateTime(timezone=True)),
        sa.Column('hospital_portal_status', sa.String(16), nullable=False, server_default='PENDING'),
        sa.Column('hospital_portal_reference', sa.String(160)),
        sa.Column('hospital_portal_added_at', sa.DateTime(timezone=True)),
        sa.Column('hospital_approval_status', sa.String(16), nullable=False, server_default='PENDING'),
        sa.Column('hospital_approval_reference', sa.String(160)),
        sa.Column('hospital_approval_added_at', sa.DateTime(timezone=True)),
        sa.Column('payment_status', sa.String(16), nullable=False, server_default='PENDING'),
        sa.Column('payment_reference', sa.String(160)),
        sa.Column('payment_added_at', sa.DateTime(timezone=True)),
        sa.Column('pending_since', sa.DateTime(timezone=True)),
        sa.Column('last_status', sa.String(64)),
        sa.Column('created_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('updated_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("hospital_portal_status IN ('PENDING','UPLOADED')", name='ck_invoice_workflow_portal'),
        sa.CheckConstraint("hospital_approval_status IN ('PENDING','APPROVED','REJECTED')", name='ck_invoice_workflow_approval'),
        sa.CheckConstraint("payment_status IN ('PENDING','PARTIAL','PAID')", name='ck_invoice_workflow_payment'),
    )
    op.create_table('invoice_history',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('history_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('action', sa.String(64), nullable=False),
        sa.Column('previous_values', postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('new_values', postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('reason', sa.Text),
        sa.Column('actor_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('actor_name', sa.String(200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table('invoice_remarks',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('remark_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('text', sa.Text, nullable=False),
        sa.Column('actor_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('actor_name', sa.String(200)),
        sa.Column('legacy', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.CheckConstraint('length(btrim(text)) > 0', name='ck_invoice_remark_text'),
    )
    op.create_table('invoice_payments',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('payment_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('external_reference', sa.String(160)),
        sa.Column('amount', sa.Numeric(22, 3)),
        sa.Column('payment_date', sa.Date),
        sa.Column('previous_status', sa.String(16)),
        sa.Column('reason', sa.Text),
        sa.Column('actor_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('actor_name', sa.String(200)),
        sa.Column('legacy', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
    )
    op.create_table('invoice_cancellations',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('cancellation_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('mode', sa.String(8), nullable=False),
        sa.Column('reason', sa.Text, nullable=False),
        sa.Column('idempotency_key', sa.String(100), nullable=False),
        sa.Column('amount', sa.Numeric(22, 3), nullable=False),
        sa.Column('remaining_value', sa.Numeric(22, 3), nullable=False),
        sa.Column('external_reconciliation_required', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('reconciliation_reason', sa.Text),
        sa.Column('actor_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('actor_name', sa.String(200)),
        sa.Column('legacy', sa.Boolean, nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.UniqueConstraint('invoice_id', 'idempotency_key', name='uq_invoice_cancellation_idempotency'),
        sa.CheckConstraint("mode IN ('FULL','PARTIAL')", name='ck_invoice_cancellation_mode'),
        sa.CheckConstraint('length(btrim(reason)) > 0', name='ck_invoice_cancellation_reason'),
    )
    op.create_table('invoice_cancellation_lines',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('cancellation_line_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('cancellation_id', sa.BigInteger, sa.ForeignKey('invoice_cancellations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('invoice_line_id', sa.BigInteger, sa.ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('cancelled_qty', sa.BigInteger, nullable=False),
        sa.Column('remaining_qty', sa.BigInteger, nullable=False),
        sa.Column('amount', sa.Numeric(22, 3), nullable=False),
        sa.Column('original_unit_price', sa.Numeric(18, 3), nullable=False),
        sa.Column('original_net_unit_price', sa.Numeric(24, 9)),
        sa.Column('vat_rate', sa.Numeric(6, 3)),
        sa.UniqueConstraint('cancellation_id', 'invoice_line_id', name='uq_invoice_cancel_line'),
        sa.CheckConstraint('cancelled_qty > 0 AND remaining_qty >= 0', name='ck_invoice_cancel_line_qty'),
    )
    op.create_table('invoice_marketplace_submissions',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('submission_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('operations_order_id', sa.BigInteger, sa.ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('slot', sa.BigInteger, nullable=False),
        sa.Column('external_reference', sa.String(160), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='SUBMITTED'),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('approved_at', sa.DateTime(timezone=True)),
        sa.Column('created_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('updated_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('operations_order_id', 'slot', name='uq_invoice_marketplace_po_slot'),
        sa.CheckConstraint('slot BETWEEN 1 AND 4', name='ck_invoice_marketplace_slot'),
        sa.CheckConstraint("status IN ('SUBMITTED','APPROVED')", name='ck_invoice_marketplace_status'),
    )
    op.create_table('invoice_marketplace_links',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('link_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('submission_id', sa.BigInteger, sa.ForeignKey('invoice_marketplace_submissions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('created_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table('invoice_marketplace_lines',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('link_line_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('link_id', sa.BigInteger, sa.ForeignKey('invoice_marketplace_links.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('invoice_line_id', sa.BigInteger, sa.ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('submitted_qty', sa.BigInteger, nullable=False),
    )
    op.create_table('invoice_final_submissions',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('submission_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('operations_order_id', sa.BigInteger, sa.ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('external_reference', sa.String(160), nullable=False),
        sa.Column('external_reference_norm', sa.String(160), nullable=False, unique=True),
        sa.Column('created_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table('invoice_final_submission_links',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('link_ref', sa.String(40), nullable=False, unique=True),
        sa.Column('final_submission_id', sa.BigInteger, sa.ForeignKey('invoice_final_submissions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('invoice_id', sa.BigInteger, sa.ForeignKey('invoices.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('created_by_user_id', sa.BigInteger, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_invoice_workflow_rgr','invoice_workflows',['rgr_number'])
    op.create_index('ix_invoice_workflow_nupco_invoice','invoice_workflows',['nupco_invoice_number'])
    op.create_index('ix_invoice_workflow_proforma','invoice_workflows',['proforma_number'])
    op.create_index('ix_invoice_workflow_nupco_gr','invoice_workflows',['nupco_gr_number'])
    op.create_index('ix_invoice_workflow_pending','invoice_workflows',['pending_since', 'invoice_id'])
    op.create_index('ix_invoice_history_invoice_date','invoice_history',['invoice_id', 'created_at', 'id'])
    op.create_index('ix_invoice_remark_invoice_date','invoice_remarks',['invoice_id', 'created_at', 'id'])
    op.create_index('ix_invoice_payment_invoice_date','invoice_payments',['invoice_id', 'created_at', 'id'])
    op.create_index('ix_invoice_cancellation_invoice_date','invoice_cancellations',['invoice_id', 'created_at', 'id'])
    op.create_index('ix_invoice_cancel_line_invoice_line','invoice_cancellation_lines',['invoice_line_id', 'id'])
    op.create_index('ix_invoice_marketplace_reference','invoice_marketplace_submissions',['external_reference'])
    op.create_index('ix_invoice_marketplace_links_submission_id','invoice_marketplace_links',['submission_id'])
    op.create_index('ix_invoice_marketplace_lines_link_id','invoice_marketplace_lines',['link_id'])
    op.create_index('ix_invoice_final_submissions_operations_order_id','invoice_final_submissions',['operations_order_id'])
    op.create_index('ix_invoice_final_submission_links_final_submission_id','invoice_final_submission_links',['final_submission_id'])
    total = connection.scalar(sa.text('SELECT count(*) FROM invoices'))
    offset = _reserve(connection,'IWF',total)
    connection.execute(sa.text("""INSERT INTO invoice_workflows(workflow_ref,invoice_id,payment_status,created_by_user_id,updated_by_user_id,created_at,updated_at)
        SELECT 'IWF-'||lpad((row_number() OVER(ORDER BY id)+:offset)::text,6,'0'),id,
        CASE WHEN paid THEN 'PAID' ELSE 'PENDING' END,created_by_user_id,updated_by_user_id,created_at,updated_at FROM invoices"""),{'offset':offset})
    count = connection.scalar(sa.text("SELECT count(*) FROM invoices WHERE nullif(btrim(remarks),'') IS NOT NULL"))
    offset = _reserve(connection,'IRM',count)
    connection.execute(sa.text("""INSERT INTO invoice_remarks(remark_ref,invoice_id,text,actor_user_id,actor_name,legacy,created_at)
        SELECT 'IRM-'||lpad((row_number() OVER(ORDER BY i.id)+:offset)::text,6,'0'),i.id,i.remarks,
        i.updated_by_user_id,u.username,true,NULL FROM invoices i LEFT JOIN users u ON u.id=i.updated_by_user_id
        WHERE nullif(btrim(i.remarks),'') IS NOT NULL"""),{'offset':offset})
    count = connection.scalar(sa.text('SELECT count(*) FROM invoices WHERE paid OR payment_date IS NOT NULL'))
    offset = _reserve(connection,'IPY',count)
    connection.execute(sa.text("""INSERT INTO invoice_payments(payment_ref,invoice_id,status,payment_date,actor_user_id,actor_name,legacy,created_at)
        SELECT 'IPY-'||lpad((row_number() OVER(ORDER BY i.id)+:offset)::text,6,'0'),i.id,
        CASE WHEN paid THEN 'PAID' ELSE 'PENDING' END,payment_date,i.updated_by_user_id,u.username,true,NULL
        FROM invoices i LEFT JOIN users u ON u.id=i.updated_by_user_id WHERE paid OR payment_date IS NOT NULL"""),{'offset':offset})
    count = connection.scalar(sa.text("SELECT count(*) FROM invoices WHERE status='CANCELLED'"))
    offset = _reserve(connection,'ICN',count)
    connection.execute(sa.text("""INSERT INTO invoice_cancellations(cancellation_ref,invoice_id,mode,reason,idempotency_key,amount,remaining_value,
        external_reconciliation_required,actor_user_id,actor_name,legacy,created_at)
        SELECT 'ICN-'||lpad((row_number() OVER(ORDER BY i.id)+:offset)::text,6,'0'),i.id,'FULL',
        coalesce(nullif(btrim(i.cancel_reason),''),'Legacy cancellation reason not recorded'),'legacy-'||i.id,
        coalesce((SELECT sum(l.line_value) FROM invoice_lines l WHERE l.invoice_id=i.id),0),0,
        (i.paid OR i.sus_number IS NOT NULL),i.cancelled_by_user_id,u.username,true,i.cancelled_at
        FROM invoices i LEFT JOIN users u ON u.id=i.cancelled_by_user_id WHERE i.status='CANCELLED'"""),{'offset':offset})
    count = connection.scalar(sa.text("SELECT count(*) FROM invoice_lines l JOIN invoices i ON i.id=l.invoice_id WHERE i.status='CANCELLED'"))
    offset = _reserve(connection,'ICL',count)
    connection.execute(sa.text("""INSERT INTO invoice_cancellation_lines(cancellation_line_ref,cancellation_id,invoice_line_id,cancelled_qty,remaining_qty,
        amount,original_unit_price,original_net_unit_price,vat_rate)
        SELECT 'ICL-'||lpad((row_number() OVER(ORDER BY l.id)+:offset)::text,6,'0'),c.id,l.id,l.invoice_qty,0,l.line_value,l.unit_price,l.net_unit_price,l.vat_rate
        FROM invoice_lines l JOIN invoice_cancellations c ON c.invoice_id=l.invoice_id AND c.legacy=true"""),{'offset':offset})
    # Preserve historical grants, split them into independently managed capabilities.
    for key in ('invoices_gr','invoices_workflow','invoices_payment','invoices_remarks'):
        connection.execute(sa.text("""INSERT INTO user_module_permissions(user_id,permission_key,can_view,can_edit,created_at,updated_at)
            SELECT user_id,:key,can_view,can_edit,now(),now() FROM user_module_permissions WHERE permission_key='invoices' AND can_edit
            ON CONFLICT(user_id,permission_key) DO NOTHING"""),{'key':key})
    connection.execute(sa.text("""INSERT INTO user_module_permissions(user_id,permission_key,can_view,can_edit,created_at,updated_at)
        SELECT user_id,'invoices_export',can_view,false,now(),now() FROM user_module_permissions WHERE permission_key='invoices' AND can_view
        ON CONFLICT(user_id,permission_key) DO NOTHING"""))
    if errors := precheck(connection,applied=True):
        raise RuntimeError('0249 invoicing verification: '+' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only invoice migration: issued records, payments, cancellations and audit history must be preserved.')
