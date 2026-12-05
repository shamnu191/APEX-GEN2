"""Keep Direct Entry availability plans separate from physical reservations."""
from alembic import op
import sqlalchemy as sa

revision = '20261203_0259_direct_proposals'
down_revision = '20261203_0258_asn_proforma'
branch_labels = None
depends_on = None

CORRECTION_ACTION = 'direct_excel_allocation.availability_corrected'
CORRECTION_REASON = (
    'Build 0259: released the proven Direct Entry availability-check reservation. '
    'Original plan, source identities and audit history are preserved; no physical stock was moved.'
)

# The original service did not populate AuditEvent.reference, so NULL is valid
# evidence only together with its exact authoritative parent/actor/action IDs.
# Inconsistent or unproven history remains reserved for authorized review.
ELIGIBLE = """
    h.mode = 'DIRECT_ENTRY' AND h.status = 'ACTIVE'
    AND h.link_status = 'PENDING_PO_LINK'
    AND h.closed_at IS NULL AND h.closed_by IS NULL AND h.close_reason IS NULL
    AND EXISTS (
        SELECT 1 FROM audit_events e
        WHERE e.entity_type = 'direct_excel_allocation' AND e.entity_id = h.id
          AND e.module = 'auto_allocation' AND e.action = 'direct_excel_allocation.created'
          AND e.actor_id = h.created_by AND (e.reference IS NULL OR e.reference = h.reference)
          AND e.metadata ->> 'mode' = 'DIRECT_ENTRY'
    )
    AND NOT EXISTS (
        SELECT 1 FROM audit_events e
        WHERE e.entity_type = 'direct_excel_allocation' AND e.entity_id = h.id
          AND e.action = 'direct_excel_allocation.availability_corrected'
    )
    AND EXISTS (
        SELECT 1 FROM direct_excel_allocation_lines l
        JOIN direct_excel_allocation_positions p ON p.line_id = l.id
        WHERE l.allocation_id = h.id AND p.allocated_qty > 0
    )
    AND NOT EXISTS (
        SELECT 1 FROM direct_excel_allocation_lines l
        JOIN direct_excel_allocation_positions p ON p.line_id = l.id
        LEFT JOIN inventory_receipt_locations a ON a.id = p.inventory_allocation_id
        LEFT JOIN inventory_receipts r ON r.id = p.inventory_receipt_id
        WHERE l.allocation_id = h.id AND (
            a.id IS NULL OR r.id IS NULL OR a.receipt_id <> p.inventory_receipt_id
            OR a.location_id <> p.location_id OR r.item_id <> l.item_id
        )
    )
    AND NOT EXISTS (
        SELECT 1 FROM direct_excel_allocation_lines l
        WHERE l.allocation_id = h.id AND l.reserved_qty < (
            SELECT COALESCE(SUM(p.allocated_qty), 0)
            FROM direct_excel_allocation_positions p WHERE p.line_id = l.id
        )
    )
"""


def _release_proven_availability_reservations(connection):
    # Constraint replacement already holds the parent table's transaction lock.
    # Batch the candidate read and use the established header -> source ->
    # position lock order. No receipt balance, movement or Sales PO row changes.
    cursor = 0
    while True:
        headers = connection.execute(sa.text(
            'SELECT h.id FROM direct_excel_allocations h WHERE h.id > :cursor AND '
            + ELIGIBLE + ' ORDER BY h.id LIMIT 100 FOR UPDATE OF h'
        ), {'cursor': cursor}).scalars().all()
        if not headers:
            break
        for identity in headers:
            connection.execute(sa.text("""
                SELECT a.id FROM inventory_receipt_locations a WHERE a.id IN (
                    SELECT p.inventory_allocation_id
                    FROM direct_excel_allocation_positions p
                    JOIN direct_excel_allocation_lines l ON l.id = p.line_id
                    WHERE l.allocation_id = :identity
                ) ORDER BY a.id FOR UPDATE OF a
            """), {'identity': identity}).all()
            connection.execute(sa.text("""
                SELECT p.id FROM direct_excel_allocation_positions p
                JOIN direct_excel_allocation_lines l ON l.id = p.line_id
                WHERE l.allocation_id = :identity ORDER BY p.id FOR UPDATE OF p
            """), {'identity': identity}).all()
            # Recheck the exact lineage after the source locks, then record the
            # original position quantities before zeroing active commitments.
            corrected = connection.execute(sa.text("""
                INSERT INTO audit_events (
                    created_at, actor_id, module, entity_type, entity_id,
                    reference, action, summary, metadata
                )
                SELECT CURRENT_TIMESTAMP, NULL, 'auto_allocation', 'direct_excel_allocation',
                    h.id, h.reference, :action, h.reference || ': ' || :reason,
                    jsonb_build_object(
                        'workspace', 'healthcare', 'mode', 'DIRECT_ENTRY',
                        'revision', CAST(:revision AS text), 'system_generated', true,
                        'before', jsonb_build_object(
                            'status', h.status, 'link_status', h.link_status,
                            'positions', (
                                SELECT jsonb_agg(jsonb_build_object(
                                    'position_id', p.id::text, 'line_id', l.id::text,
                                    'source_id', p.inventory_allocation_id::text,
                                    'inventory_receipt_id', p.inventory_receipt_id::text,
                                    'location_id', p.location_id::text,
                                    'quantity', p.allocated_qty
                                ) ORDER BY p.id)
                                FROM direct_excel_allocation_positions p
                                JOIN direct_excel_allocation_lines l ON l.id = p.line_id
                                WHERE l.allocation_id = h.id
                            )
                        ),
                        'after', jsonb_build_object('status', 'RELEASED', 'reserved_qty', 0),
                        'physical_moved_qty', 0, 'original_snapshots_preserved', true
                    )
                FROM direct_excel_allocations h WHERE h.id = :identity AND
            """ + ELIGIBLE + ' RETURNING entity_id'), {
                'identity': identity, 'action': CORRECTION_ACTION,
                'reason': CORRECTION_REASON, 'revision': revision,
            }).scalar_one_or_none()
            if corrected is None:
                continue
            connection.execute(sa.text("""
                UPDATE direct_excel_allocation_positions p SET allocated_qty = 0
                FROM direct_excel_allocation_lines l
                WHERE l.id = p.line_id AND l.allocation_id = :identity
                  AND p.allocated_qty > 0
            """), {'identity': identity})
            connection.execute(sa.text("""
                UPDATE direct_excel_allocations
                SET status = 'RELEASED', closed_at = CURRENT_TIMESTAMP,
                    closed_by = NULL, close_reason = :reason
                WHERE id = :identity
            """), {'identity': identity, 'reason': CORRECTION_REASON})
        cursor = headers[-1]


def upgrade():
    op.drop_constraint('ck_direct_excel_status', 'direct_excel_allocations', type_='check')
    op.create_check_constraint('ck_direct_excel_status', 'direct_excel_allocations',
        "status IN ('ACTIVE','UNALLOCATED','RELEASED','CANCELLED','PROPOSED')")
    op.drop_constraint('ck_direct_excel_link_status', 'direct_excel_allocations', type_='check')
    op.create_check_constraint('ck_direct_excel_link_status', 'direct_excel_allocations',
        "link_status IN ('PENDING_PO_LINK','NOT_REQUIRED')")
    _release_proven_availability_reservations(op.get_bind())


def downgrade():
    raise RuntimeError('Availability plans and audited releases are retained business history. Use a reviewed forward migration.')
