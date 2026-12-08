"""Initialize reference decisions without manufacturing references or dates.

Independent decisions are stored separately from downstream-derived approvals.
The existing authoritative projection derives effective Approved values. This
keeps later reference removal reversible and preserves genuine manual evidence.
Only this migration normalizes existing rows; application reads never backfill.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261208_0286_reference_empty'
down_revision = '20261208_0285_invoice_delete'
branch_labels = None
depends_on = None

STATUS_COLUMNS = ('asn_status', 'proforma_status', 'rgr_status', 'nupco_gr_status',
                  'nupco_invoice_status', 'marketplace_manual_status')


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for name in STATUS_COLUMNS:
        op.alter_column('invoice_workflows', name, existing_type=sa.String(16),
                        nullable=True, server_default=None)
    op.add_column('invoice_workflows', sa.Column('marketplace_added_at', sa.DateTime(timezone=True), nullable=True))
    for name in ('status', 'manual_status'):
        op.alter_column('invoice_marketplace_submissions', name, existing_type=sa.String(16),
                        nullable=True, server_default=None)
    op.alter_column('invoice_marketplace_submissions', 'submitted_at',
                    existing_type=sa.DateTime(timezone=True), nullable=True)

    # A missing workflow is created only when its existing invoice has genuine
    # document/payment evidence. An empty Direct Customer needs no new stages.
    # IWF-M0286-* and IHT-M0286-* are deterministic migration references, never
    # replacements for the database-generated BIGINT primary keys.
    op.execute("""WITH missing AS (
        SELECT i.* FROM invoices i WHERE NOT EXISTS (
            SELECT 1 FROM invoice_workflows w WHERE w.invoice_id=i.id)),
        payments AS (SELECT p.invoice_id, bool_or(p.status='PAID') AS paid,
            bool_or(p.status='PARTIAL' OR p.amount>0) AS partial
            FROM invoice_payments p JOIN missing i ON i.id=p.invoice_id
            GROUP BY p.invoice_id), initialized AS (
        INSERT INTO invoice_workflows (
            workflow_ref, invoice_id, nupco_gr_number, nupco_invoice_number,
            payment_status, created_at, updated_at)
        SELECT 'IWF-M0286-' || i.id::text, i.id, i.gr_number, i.sus_number,
            CASE WHEN i.paid OR p.paid THEN 'PAID' WHEN p.partial THEN 'PARTIAL' ELSE 'PENDING' END, now(), now()
        FROM missing i LEFT JOIN payments p ON p.invoice_id=i.id
        WHERE (NULLIF(btrim(i.asn_number), '') IS NOT NULL
            OR NULLIF(btrim(i.gr_number), '') IS NOT NULL
            OR NULLIF(btrim(i.sus_number), '') IS NOT NULL OR i.paid OR p.paid OR p.partial)
        ON CONFLICT (invoice_id) DO NOTHING RETURNING id, invoice_id)
        INSERT INTO invoice_history (history_ref, invoice_id, action,
            previous_values, new_values, reason, actor_name, created_at)
        SELECT 'IHT-M0286-IWF-' || invoice_id::text, invoice_id,
            'REFERENCE_WORKFLOW_INITIALIZED', jsonb_build_object('workflow_id', NULL),
            jsonb_build_object('workflow_id', id::text, 'migration', '0286',
                'source', 'Existing invoice document/payment evidence',
                'reference_dates_invented', false),
            'Initialize an absent canonical workflow from existing invoice evidence; no reference date was inferred.',
            'APEX Migration 0286', now() FROM initialized
        ON CONFLICT (history_ref) DO NOTHING""")

    # Preserve genuine orphan master-submission evidence even for an unlinked
    # submission. The existing generic audit owns its permanent master identity.
    op.execute("""INSERT INTO audit_events (created_at, module, entity_type,
        entity_id, reference, action, summary, metadata)
        SELECT now(), 'INVOICES', 'MarketplaceSubmission', s.id, s.submission_ref,
            'REFERENCE_EMPTY_NORMALIZED',
            'Archive reference status/date evidence before clearing an empty active Marketplace reference.',
            jsonb_build_object('migration', '0286', 'previous', jsonb_build_object(
                'status', s.status, 'manual_status', s.manual_status,
                'submitted_at', s.submitted_at, 'approved_at', s.approved_at),
                'reference_dates_invented', false)
        FROM invoice_marketplace_submissions s
        WHERE NULLIF(btrim(s.external_reference), '') IS NULL
          AND (s.status IN ('APPROVED','REJECTED') OR s.manual_status IN ('APPROVED','REJECTED')
            OR s.submitted_at IS NOT NULL OR s.approved_at IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM audit_events a WHERE a.entity_type='MarketplaceSubmission'
            AND a.entity_id=s.id AND a.action='REFERENCE_EMPTY_NORMALIZED'
            AND a.metadata->>'migration'='0286')""")
    op.execute("""UPDATE invoice_marketplace_submissions
        SET status=NULL, manual_status=NULL, submitted_at=NULL, approved_at=NULL
        WHERE NULLIF(btrim(external_reference), '') IS NULL
          AND (status IS NOT NULL OR manual_status IS NOT NULL OR submitted_at IS NOT NULL OR approved_at IS NOT NULL)""")
    op.execute("""UPDATE invoice_marketplace_submissions s
        SET manual_status=CASE WHEN s.status='REJECTED' THEN 'REJECTED'
            WHEN s.status='APPROVED' AND NOT EXISTS (
                SELECT 1 FROM invoice_marketplace_links l JOIN invoice_workflows w ON w.invoice_id=l.invoice_id
                WHERE l.submission_id=s.id AND NULLIF(btrim(w.nupco_gr_number),'') IS NOT NULL)
                THEN 'APPROVED' ELSE 'SUBMITTED' END
        WHERE NULLIF(btrim(s.external_reference),'') IS NOT NULL AND s.manual_status IS NULL""")
    op.execute("""UPDATE invoice_marketplace_submissions s SET status = CASE
        WHEN s.manual_status='REJECTED' THEN 'REJECTED'
        WHEN s.manual_status='APPROVED' OR EXISTS (
            SELECT 1 FROM invoice_marketplace_links l JOIN invoice_workflows w ON w.invoice_id=l.invoice_id
            WHERE l.submission_id=s.id AND NULLIF(btrim(w.nupco_gr_number),'') IS NOT NULL)
            THEN 'APPROVED' ELSE 'SUBMITTED' END
        WHERE NULLIF(btrim(s.external_reference),'') IS NOT NULL AND s.status IS NULL""")

    # One set-based snapshot makes the original orphan values available to the
    # audit insert before active fields are normalized. No per-invoice queries.
    op.execute("""CREATE TEMPORARY TABLE apex0286_reference_state ON COMMIT DROP AS
        WITH historical AS (
            SELECT DISTINCT ON (invoice_id) invoice_id, new_values
            FROM invoice_history WHERE action IN ('HISTORICAL_DOCUMENTS_IMPORTED','INVOICE_FOLLOWUP_CORRECTED')
            ORDER BY invoice_id, created_at DESC, id DESC), source AS (
        SELECT w.*, i.asn_number, i.gr_number,
            NULLIF(btrim(i.asn_number),'') IS NOT NULL AS has_asn,
            NULLIF(btrim(w.proforma_number),'') IS NOT NULL AS has_proforma,
            NULLIF(btrim(w.rgr_number),'') IS NOT NULL AS has_rgr,
            (NULLIF(btrim(i.gr_number),'') IS NOT NULL OR NULLIF(btrim(w.nupco_gr_number),'') IS NOT NULL) AS has_gr,
            NULLIF(btrim(w.nupco_invoice_number),'') IS NOT NULL AS has_final,
            NULLIF(btrim(CASE WHEN COALESCE(h.new_values->'manual_overrides' ? 'marketplace_reference',false)
                THEN w.marketplace_reference ELSE coalesce(w.marketplace_reference,s.external_reference,
                    h.new_values->'values'->>'marketplace_reference') END),'') IS NOT NULL AS has_mp,
            NULLIF(btrim(w.hospital_portal_reference),'') IS NOT NULL AS has_hospital
        FROM invoice_workflows w JOIN invoices i ON i.id=w.invoice_id
        LEFT JOIN invoice_marketplace_links l ON l.invoice_id=i.id
        LEFT JOIN invoice_marketplace_submissions s ON s.id=l.submission_id
        LEFT JOIN historical h ON h.invoice_id=i.id)
        SELECT source.*, jsonb_strip_nulls(jsonb_build_object(
            'asn', CASE WHEN NOT has_asn AND (asn_status IN ('APPROVED','REJECTED') OR asn_added_at IS NOT NULL)
                THEN jsonb_build_object('status',asn_status,'added_at',asn_added_at) END,
            'proforma', CASE WHEN NOT has_proforma AND (proforma_status IN ('APPROVED','REJECTED') OR proforma_added_at IS NOT NULL)
                THEN jsonb_build_object('status',proforma_status,'added_at',proforma_added_at) END,
            'rgr', CASE WHEN NOT has_rgr AND (rgr_status IN ('APPROVED','REJECTED') OR rgr_added_at IS NOT NULL)
                THEN jsonb_build_object('status',rgr_status,'added_at',rgr_added_at) END,
            'nupco_gr', CASE WHEN NOT has_gr AND (nupco_gr_status IN ('APPROVED','REJECTED') OR gr_added_at IS NOT NULL OR nupco_gr_added_at IS NOT NULL)
                THEN jsonb_build_object('status',nupco_gr_status,'gr_added_at',gr_added_at,'added_at',nupco_gr_added_at) END,
            'nupco_invoice', CASE WHEN NOT has_final AND (nupco_invoice_status IN ('APPROVED','REJECTED') OR nupco_invoice_added_at IS NOT NULL)
                THEN jsonb_build_object('status',nupco_invoice_status,'added_at',nupco_invoice_added_at) END,
            'marketplace', CASE WHEN NOT has_mp AND marketplace_manual_status IN ('APPROVED','REJECTED')
                THEN jsonb_build_object('status',marketplace_manual_status) END,
            'hospital', CASE WHEN NOT has_hospital AND (hospital_portal_status='UPLOADED'
                OR hospital_approval_status IN ('APPROVED','REJECTED') OR hospital_portal_added_at IS NOT NULL
                OR hospital_approval_added_at IS NOT NULL OR hospital_approval_reference IS NOT NULL)
                THEN jsonb_build_object('portal_status',hospital_portal_status,'status',hospital_approval_status,
                    'added_at',hospital_portal_added_at,'approval_added_at',hospital_approval_added_at,
                    'approval_reference',hospital_approval_reference) END)) AS orphan_evidence
        FROM source""")
    op.execute("""INSERT INTO invoice_history (history_ref, invoice_id, action,
        previous_values, new_values, reason, actor_name, created_at)
        SELECT 'IHT-M0286-EMPTY-' || invoice_id::text, invoice_id, 'REFERENCE_EMPTY_NORMALIZED',
            jsonb_build_object('workflow_id',id::text,'orphan_reference_evidence',orphan_evidence),
            jsonb_build_object('migration','0286','active_reference_values','cleared',
                'original_evidence_retained',true,'reference_dates_invented',false),
            'Preserve original approval and date evidence in history before clearing values belonging to an empty reference.',
            'APEX Migration 0286',now()
        FROM apex0286_reference_state WHERE orphan_evidence <> '{}'::jsonb
        ON CONFLICT (history_ref) DO NOTHING""")
    decisions = [('asn_status','has_asn'),('proforma_status','has_proforma'),
        ('rgr_status','has_rgr'),('nupco_gr_status','has_gr'),
        ('nupco_invoice_status','has_final'),('marketplace_manual_status','has_mp')]
    expressions = [f"CASE WHEN s.{present} THEN COALESCE(s.{column},'SUBMITTED') ELSE NULL END"
        for column, present in decisions]
    assignments = [f'{column}={value}' for (column,_),value in zip(decisions,expressions)]
    assignments.extend([
        'asn_added_at=CASE WHEN s.has_asn THEN w.asn_added_at END',
        'proforma_added_at=CASE WHEN s.has_proforma THEN w.proforma_added_at END',
        'rgr_added_at=CASE WHEN s.has_rgr THEN w.rgr_added_at END',
        'gr_added_at=CASE WHEN s.has_gr THEN w.gr_added_at END',
        'nupco_gr_added_at=CASE WHEN s.has_gr THEN w.nupco_gr_added_at END',
        'nupco_invoice_added_at=CASE WHEN s.has_final THEN w.nupco_invoice_added_at END',
        'hospital_portal_added_at=CASE WHEN s.has_hospital THEN w.hospital_portal_added_at END',
        'hospital_approval_added_at=CASE WHEN s.has_hospital THEN w.hospital_approval_added_at END',
        'hospital_approval_reference=CASE WHEN s.has_hospital THEN w.hospital_approval_reference END',
        "hospital_portal_status=CASE WHEN s.has_hospital THEN w.hospital_portal_status ELSE 'PENDING' END",
        "hospital_approval_status=CASE WHEN s.has_hospital THEN w.hospital_approval_status ELSE 'PENDING' END",
    ])
    old_values=', '.join('w.'+column for column,_ in decisions)
    new_values=', '.join(expressions)
    op.execute('UPDATE invoice_workflows w SET '+', '.join(assignments)+
        ' FROM apex0286_reference_state s WHERE w.id=s.id AND (ROW('+old_values+
        ') IS DISTINCT FROM ROW('+new_values+
        ") OR s.orphan_evidence <> '{}'::jsonb)")
    op.create_check_constraint('ck_invoice_marketplace_reference_state', 'invoice_marketplace_submissions',
        "NULLIF(btrim(external_reference), '') IS NOT NULL OR "
        "(status IS NULL AND manual_status IS NULL AND submitted_at IS NULL AND approved_at IS NULL)")


def downgrade():
    raise RuntimeError('Reference decisions and archived evidence must be retained; use a reviewed forward correction.')
