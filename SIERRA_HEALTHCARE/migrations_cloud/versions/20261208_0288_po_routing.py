"""Keep commercial PO identity separate from durable invoice workflow routing.

Existing Marketplace POs remain normal Marketplace. Snapshot the established
pre-update source classification exactly once, before any user can enable ASN.
No reference, financial, stock, quantity or delivery evidence is changed.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261208_0288_po_routing'
down_revision = '20261208_0286_reference_empty'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('operations_orders', sa.Column('marketplace_asn_po', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('sales_order_approvals', sa.Column('marketplace_asn_po', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('sales_order_approvals', sa.Column('po_type_mode', sa.String(16), nullable=False, server_default='single'))
    op.add_column('sales_order_approval_lines', sa.Column('po_type_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_sales_approval_lines_po_type', 'sales_order_approval_lines', 'po_types', ['po_type_id'], ['id'], ondelete='RESTRICT')
    op.execute('''UPDATE sales_order_approval_lines l SET po_type_id=a.po_type_id
        FROM sales_order_approvals a WHERE l.approval_id=a.id AND a.po_type_id IS NOT NULL''')
    op.add_column('invoice_lines', sa.Column('po_type_id_snapshot', sa.BigInteger(), nullable=True))
    op.add_column('invoice_lines', sa.Column('po_type_name_snapshot', sa.Text(), nullable=True))
    op.add_column('invoice_lines', sa.Column('operation_type_snapshot', sa.String(32), nullable=True))
    op.add_column('invoice_lines', sa.Column('workflow_family_snapshot', sa.String(16), nullable=True))
    op.create_foreign_key('fk_invoice_lines_po_type_snapshot', 'invoice_lines', 'po_types', ['po_type_id_snapshot'], ['id'], ondelete='RESTRICT')
    # These aliases are the frozen 0287 canonical resolver. Never import mutable
    # application code into a migration or guess a family from a future flag.
    op.execute('''WITH sources AS (
        SELECT il.id, l.po_type_id,
            CASE WHEN il.operations_order_line_id IS NULL THEN 'Direct Customers'
                 ELSE coalesce(p.name,l.type,'Review Required') END AS type_name,
            CASE WHEN il.operations_order_line_id IS NULL THEN 'direct_customers'
                 WHEN p.workflow_key='CELIAC_TENDER' OR cp.workflow_key='CELIAC_TENDER' THEN 'celiac_tender'
                 ELSE CASE btrim(regexp_replace(lower(coalesce(p.name,l.type,'')), '[^a-z0-9]+',' ','g'))
                    WHEN 'bags tender' THEN 'bags_tender' WHEN 'bags' THEN 'bags_tender' WHEN 'bag tender' THEN 'bags_tender'
                    WHEN 'direct purchase' THEN 'direct_purchase'
                    WHEN 'formula tender' THEN 'formula_tender' WHEN 'formula' THEN 'formula_tender'
                    WHEN 'celiac tender' THEN 'celiac_tender' WHEN 'celiac' THEN 'celiac_tender'
                    WHEN 'low protein tender' THEN 'low_protein_tender' WHEN 'low protein' THEN 'low_protein_tender'
                    WHEN 'gluten free tender' THEN 'gluten_free_tender' WHEN 'gluten free' THEN 'gluten_free_tender'
                    WHEN 'marketplace' THEN 'marketplace' WHEN 'market place' THEN 'marketplace'
                    WHEN 'hospital po' THEN 'hospital_po' WHEN 'hospital' THEN 'hospital_po'
                    WHEN 'direct customers' THEN 'direct_customers' ELSE 'review' END END AS operation,
            w.resolved_operation_type AS reviewed_operation
        FROM invoice_lines il
        LEFT JOIN operations_order_lines l ON l.id=il.operations_order_line_id
        LEFT JOIN po_types p ON p.id=l.po_type_id
        LEFT JOIN po_types cp ON cp.id=p.canonical_type_id
        LEFT JOIN invoice_workflows w ON w.invoice_id=il.invoice_id), resolved AS (
        SELECT *, CASE WHEN reviewed_operation='direct_customers' THEN reviewed_operation
            WHEN operation='review' THEN coalesce(reviewed_operation,operation) ELSE operation END AS established
        FROM sources)
        UPDATE invoice_lines il SET po_type_id_snapshot=s.po_type_id, po_type_name_snapshot=s.type_name,
            operation_type_snapshot=s.operation,
            workflow_family_snapshot=CASE
                WHEN s.established IN ('bags_tender','direct_purchase','formula_tender') THEN 'asn'
                WHEN s.established IN ('celiac_tender','low_protein_tender','gluten_free_tender') THEN 'rgr'
                WHEN s.established='marketplace' THEN 'marketplace'
                WHEN s.established='hospital_po' THEN 'hospital'
                WHEN s.established='direct_customers' THEN 'direct' ELSE 'review' END
        FROM resolved s WHERE s.id=il.id''')
    for name, typ in (('po_type_name_snapshot',sa.Text()), ('operation_type_snapshot',sa.String(32)), ('workflow_family_snapshot',sa.String(16))):
        op.alter_column('invoice_lines', name, existing_type=typ, nullable=False)
    op.create_check_constraint('ck_invoice_line_routing_family', 'invoice_lines',
        "workflow_family_snapshot IN ('asn','rgr','marketplace','hospital','direct','review')")
    op.create_index('ix_invoice_lines_type_snapshot', 'invoice_lines',
        ['po_type_id_snapshot', 'invoice_id'])
    # Existing BIGINT InvoiceHistory identities own invoice-level provenance;
    # permanent line IDs identify each original snapshot without duplicate masters.
    op.execute('''INSERT INTO invoice_history (history_ref,invoice_id,action,previous_values,new_values,reason,actor_name,created_at)
        SELECT 'IHT-M0288-ROUTE-'||il.invoice_id::text, il.invoice_id, 'WORKFLOW_ROUTING_INITIALIZED',
            '{}'::jsonb, jsonb_build_object('migration','0288','marketplace_asn_po',false,
                'source','Established 0287 commercial line identity and authorized review',
                'lines',jsonb_agg(jsonb_build_object('invoice_line_id',il.id::text,
                    'operations_order_id',il.operations_order_id::text,'operations_line_id',il.operations_order_line_id::text,
                    'po_type_id',il.po_type_id_snapshot::text,'po_type',il.po_type_name_snapshot,
                    'operation_type',il.operation_type_snapshot,'workflow_family',il.workflow_family_snapshot) ORDER BY il.id)),
            'Preserve issued invoice routing before introducing editable Marketplace ASN PO settings.',
            'APEX Migration 0288',now()
        FROM invoice_lines il GROUP BY il.invoice_id
        ON CONFLICT (history_ref) DO NOTHING''')


def downgrade():
    raise RuntimeError('Issued invoice routing provenance must be retained; use a reviewed forward correction.')
