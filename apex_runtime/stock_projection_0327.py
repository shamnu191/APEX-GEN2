"""Frozen 0327 PostgreSQL balance projection for the two existing ledgers.

The two SQL statements below are compiled, constant-free, scoped versions of
0326 inventory_location_balance_subquery. Only the source BIGINT array varies.
Healthcare's date cutoff is applied to the resulting availability at read time.
The SQL functions are used for cold/dirty reads while the worker independently
checks each batch against the application ledger. Change them through a new
revision alongside any future quantity semantics.
"""
from alembic import op


def _affected(life):
    # Each statement inspects both transition sets. Parent changes fan out
    # through their own exact foreign keys, never through references or labels.
    paths = {
        'inventory_receipt_locations': 'SELECT id FROM change_set',
        'inventory_receipts': 'SELECT p.id FROM change_set c JOIN inventory_receipt_locations p ON p.receipt_id=c.id',
        'locations': 'SELECT p.id FROM change_set c JOIN inventory_receipt_locations p ON p.location_id=c.id',
        'transfer_out_lines': 'SELECT inventory_receipt_location_id FROM change_set',
        'transfer_outs': 'SELECT x.inventory_receipt_location_id FROM change_set c JOIN transfer_out_lines x ON x.transfer_out_id=c.id',
        'transfer_out_return_locations': 'SELECT inventory_receipt_location_id FROM change_set',
        'transfer_out_return_lines': 'SELECT x.inventory_receipt_location_id FROM change_set c JOIN transfer_out_return_locations x ON x.return_line_id=c.id',
        'transfer_out_returns': '''SELECT x.inventory_receipt_location_id FROM change_set c
             JOIN transfer_out_return_lines l ON l.return_id=c.id JOIN transfer_out_return_locations x ON x.return_line_id=l.id''',
        'inventory_stock_removals': 'SELECT p.id FROM change_set c JOIN inventory_receipt_locations p ON p.receipt_id=c.inventory_receipt_id',
        'stock_activities': '''SELECT from_inventory_allocation_id FROM change_set
             UNION ALL SELECT to_inventory_allocation_id FROM change_set''' + (
             ' UNION ALL SELECT balance_allocation_id FROM change_set' if life else
             ' UNION ALL SELECT reset_inventory_allocation_id FROM change_set UNION ALL SELECT clearance_inventory_allocation_id FROM change_set'),
        'operations_batch_allocation_lines': 'SELECT inventory_allocation_id FROM change_set',
        'operations_batch_allocations': 'SELECT p.inventory_allocation_id FROM change_set c JOIN operations_batch_allocation_lines p ON p.allocation_id=c.id',
        'delivery_request_offer_allocation_lines': 'SELECT inventory_allocation_id FROM change_set',
        'delivery_request_offer_lines': 'SELECT p.inventory_allocation_id FROM change_set c JOIN delivery_request_offer_allocation_lines p ON p.offer_line_id=c.id',
        'delivery_request_offers': '''SELECT p.inventory_allocation_id FROM change_set c
             JOIN delivery_request_offer_lines l ON l.offer_id=c.id JOIN delivery_request_offer_allocation_lines p ON p.offer_line_id=l.id''',
        'warehouse_stock_holding_positions': 'SELECT inventory_allocation_id FROM change_set',
        'warehouse_stock_holding_lines': 'SELECT p.inventory_allocation_id FROM change_set c JOIN warehouse_stock_holding_positions p ON p.holding_line_id=c.id',
        'warehouse_stock_holdings': '''SELECT p.inventory_allocation_id FROM change_set c
             JOIN warehouse_stock_holding_lines l ON l.holding_id=c.id JOIN warehouse_stock_holding_positions p ON p.holding_line_id=l.id''',
    }
    if life:
        paths['flow_item'] = '''SELECT p.id FROM change_set c JOIN inventory_receipts i ON i.item_id=c.item_id
              JOIN inventory_receipt_locations p ON p.receipt_id=i.id'''
    else:
        paths.update({
            'raw_lots': 'SELECT position_id FROM change_set',
            'direct_excel_allocation_positions': 'SELECT inventory_allocation_id FROM change_set',
            'direct_excel_allocation_lines': 'SELECT p.inventory_allocation_id FROM change_set c JOIN direct_excel_allocation_positions p ON p.line_id=c.id',
            'direct_excel_allocations': '''SELECT p.inventory_allocation_id FROM change_set c
                 JOIN direct_excel_allocation_lines l ON l.allocation_id=c.id JOIN direct_excel_allocation_positions p ON p.line_id=l.id''',
            'operations_bookings': '''SELECT p.inventory_allocation_id FROM change_set c
                 JOIN operations_batch_allocations a ON a.operations_booking_id=c.id
                 JOIN operations_batch_allocation_lines p ON p.allocation_id=a.id''',
        })
        # Healthcare's legacy issued fallback is per booking owner. First
        # issued evidence can therefore affect siblings of the changed line.
        paths['operations_batch_allocations'] += ''' UNION ALL SELECT p.inventory_allocation_id FROM change_set c
             JOIN operations_batch_allocations a ON a.operations_booking_id=c.operations_booking_id
             JOIN operations_batch_allocation_lines p ON p.allocation_id=a.id'''
        paths['operations_batch_allocation_lines'] += ''' UNION ALL SELECT p.inventory_allocation_id FROM change_set c
             JOIN operations_batch_allocations parent ON parent.id=c.allocation_id
             JOIN operations_batch_allocations a ON a.operations_booking_id=parent.operations_booking_id
             JOIN operations_batch_allocation_lines p ON p.allocation_id=a.id'''
    return paths


def _watch(table, path):
    for action, sets, relation in (
        ('INSERT', 'NEW TABLE AS changed_new', 'SELECT * FROM changed_new'),
        ('UPDATE', 'OLD TABLE AS changed_old NEW TABLE AS changed_new', 'SELECT * FROM changed_old UNION ALL SELECT * FROM changed_new'),
        ('DELETE', 'OLD TABLE AS changed_old', 'SELECT * FROM changed_old'),
    ):
        if table == 'inventory_receipt_locations' and action == 'DELETE':
            continue  # exact position FK cascades to the derived row
        name = f'apx27_{action[0].lower()}_{table}'
        op.execute(f"""CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
                WITH change_set AS ({relation}), affected(id) AS ({path})
                INSERT INTO stock_position_balances(allocation_id)
                SELECT DISTINCT p.id FROM affected a
                JOIN inventory_receipt_locations p ON p.id=a.id ORDER BY p.id
                ON CONFLICT(allocation_id) DO UPDATE SET verified_at=NULL, valid_until=NULL;
                RETURN NULL;
            END $fn$""")
        op.execute(f"""CREATE TRIGGER apx_balance_{action.lower()} AFTER {action} ON {table}
                     REFERENCING {sets} FOR EACH STATEMENT EXECUTE FUNCTION {name}()""")


def upgrade(workspace):
    assert workspace in ('healthcare', 'life')
    life = workspace == 'life'
    op.execute("SET LOCAL lock_timeout='8s'")
    fields = _LIFE_FIELDS if life else _HEALTHCARE_FIELDS
    sql = _LIFE_SQL if life else _HEALTHCARE_SQL
    op.execute(f"""CREATE TABLE stock_position_balances (
        id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        {fields},
        verified_at TIMESTAMPTZ, valid_until TIMESTAMPTZ,
        UNIQUE(allocation_id),
        FOREIGN KEY(allocation_id) REFERENCES inventory_receipt_locations(id) ON DELETE CASCADE,
        CHECK(verified_at IS NULL OR (remaining_qty>=0 AND allocated_qty>=0 AND available_qty>=0)))""")
    op.execute('ALTER TABLE stock_position_balances ALTER COLUMN allocation_id SET NOT NULL')
    op.execute('CREATE INDEX ix_stock_dirty_0327 ON stock_position_balances(allocation_id) WHERE verified_at IS NULL')
    op.execute('CREATE INDEX ix_stock_deadline_0327 ON stock_position_balances(valid_until, allocation_id) WHERE valid_until IS NOT NULL')
    op.execute('CREATE INDEX ix_stock_verified_0327 ON stock_position_balances(verified_at, allocation_id)')
    op.execute('CREATE INDEX ix_stock_receipt_0327 ON stock_position_balances(receipt_id, allocation_id)')
    op.execute("""CREATE TABLE stock_projection_progress (
         id BIGINT PRIMARY KEY, seeded_through BIGINT, initialized BOOLEAN NOT NULL DEFAULT false,
         last_checked_at TIMESTAMPTZ, checked_rows BIGINT NOT NULL DEFAULT 0,
         repaired_rows BIGINT NOT NULL DEFAULT 0, CHECK(id=1))""")
    op.execute("INSERT INTO stock_projection_progress(id) VALUES(1)")
    op.execute("""CREATE TABLE stock_projection_repairs (
         id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
         repaired_at TIMESTAMPTZ NOT NULL DEFAULT now(),
         allocation_id BIGINT NOT NULL, previous_check TIMESTAMPTZ NOT NULL,
         reason VARCHAR(48) NOT NULL)""")
    op.execute(f"""CREATE FUNCTION apx_ledger_0327(bigint[]) RETURNS TABLE ({fields})
                LANGUAGE SQL STABLE STRICT ROWS 256 AS $ledger$
                {sql}
                $ledger$""")
    for table, path in sorted(_affected(life).items()):
        _watch(table, path)



_HEALTHCARE_FIELDS = 'allocation_id BIGINT, receipt_id BIGINT, location_id BIGINT, received_location_qty BIGINT, transferred_out_qty NUMERIC, returned_qty NUMERIC, remaining_qty NUMERIC, raw_remaining_qty NUMERIC, booking_allocated_qty NUMERIC, on_hold_qty NUMERIC, warehouse_held_qty NUMERIC, held_stock_qty NUMERIC, direct_allocated_qty NUMERIC, allocated_qty NUMERIC, available_qty NUMERIC'
_HEALTHCARE_SQL = """WITH anon_1 AS MATERIALIZED 
(SELECT inventory_receipt_locations.id AS allocation_id 
FROM inventory_receipt_locations 
WHERE inventory_receipt_locations.id = ANY($1)), 
anon_2 AS MATERIALIZED 
(SELECT operations_batch_allocation_lines.id AS id, operations_batch_allocation_lines.allocation_id AS allocation_id, operations_batch_allocation_lines.inventory_receipt_id AS inventory_receipt_id, operations_batch_allocation_lines.inventory_allocation_id AS inventory_allocation_id, operations_batch_allocation_lines.location_id AS location_id, operations_batch_allocation_lines.allocated_qty AS allocated_qty, operations_batch_allocation_lines.issued_qty AS issued_qty, operations_batch_allocation_lines.created_at AS created_at 
FROM operations_batch_allocation_lines 
WHERE operations_batch_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1))
 SELECT inventory_location_balance.allocation_id, inventory_location_balance.receipt_id, inventory_location_balance.location_id, inventory_location_balance.received_location_qty, inventory_location_balance.transferred_out_qty, inventory_location_balance.returned_qty, inventory_location_balance.remaining_qty, inventory_location_balance.raw_remaining_qty, inventory_location_balance.booking_allocated_qty, inventory_location_balance.on_hold_qty, inventory_location_balance.warehouse_held_qty, inventory_location_balance.held_stock_qty, inventory_location_balance.direct_allocated_qty, inventory_location_balance.allocated_qty, inventory_location_balance.available_qty 
FROM (SELECT inventory_receipt_locations.id AS allocation_id, inventory_receipt_locations.receipt_id AS receipt_id, inventory_receipt_locations.location_id AS location_id, inventory_receipt_locations.quantity AS received_location_qty, coalesce(inventory_location_balance_transferred.transferred_out_qty, 0) AS transferred_out_qty, coalesce(inventory_location_balance_returned.returned_qty, 0) AS returned_qty, greatest(0, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE ((((((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_material_out.quantity, 0)) - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0)) - coalesce(inventory_location_balance_reset_out.quantity, 0)) - coalesce(inventory_location_balance_clearance_out.quantity, 0) END) AS remaining_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE ((((((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_material_out.quantity, 0)) - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0)) - coalesce(inventory_location_balance_reset_out.quantity, 0)) - coalesce(inventory_location_balance_clearance_out.quantity, 0) END AS raw_remaining_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.booking_allocated_qty, 0) END AS booking_allocated_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.on_hold_qty, 0) END AS on_hold_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0) END AS warehouse_held_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0) END + CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.on_hold_qty, 0) END AS held_stock_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.direct_allocated_qty, 0) END AS direct_allocated_qty, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.allocated_qty, 0) END AS allocated_qty, CASE WHEN (inventory_receipts.exp_date < DATE '0001-01-01') THEN 0 WHEN (locations.location_kind = 'WAREHOUSE_HOLDING') THEN 0 WHEN (inventory_receipts.stock_issue_status != 'ACTIVE') THEN CASE WHEN (inventory_receipts.sfda_status = 'CLEARED') THEN greatest(0, (greatest(0, CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE ((((((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_material_out.quantity, 0)) - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0)) - coalesce(inventory_location_balance_reset_out.quantity, 0)) - coalesce(inventory_location_balance_clearance_out.quantity, 0) END) - CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_allocated.allocated_qty, 0) END) - CASE WHEN (inventory_stock_removals.id IS NOT NULL) THEN 0 ELSE coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0) END) ELSE 0 END ELSE 0 END AS available_qty 
FROM inventory_receipt_locations JOIN inventory_receipts ON inventory_receipts.id = inventory_receipt_locations.receipt_id JOIN locations ON locations.id = inventory_receipt_locations.location_id LEFT OUTER JOIN inventory_stock_removals ON inventory_stock_removals.inventory_receipt_id = inventory_receipts.id LEFT OUTER JOIN (SELECT stock_activities.from_inventory_allocation_id AS allocation_id, sum(stock_activities.internal_quantity) AS quantity 
FROM stock_activities 
WHERE stock_activities.internal_quantity IS NOT NULL AND stock_activities.from_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.from_inventory_allocation_id) AS inventory_location_balance_internal_out ON inventory_location_balance_internal_out.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT stock_activities.to_inventory_allocation_id AS allocation_id, sum(stock_activities.internal_quantity) AS quantity 
FROM stock_activities 
WHERE stock_activities.internal_quantity IS NOT NULL AND stock_activities.to_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.to_inventory_allocation_id) AS inventory_location_balance_internal_in ON inventory_location_balance_internal_in.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT stock_activities.reset_inventory_allocation_id AS allocation_id, sum(stock_activities.quantity_out) AS quantity 
FROM stock_activities 
WHERE stock_activities.activity_type = 'ADMIN_INVENTORY_RESET' AND stock_activities.reset_inventory_allocation_id IS NOT NULL AND stock_activities.reset_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.reset_inventory_allocation_id) AS inventory_location_balance_reset_out ON inventory_location_balance_reset_out.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT raw_lots.position_id AS position_id, sum(raw_lots.qty) AS quantity 
FROM raw_lots 
WHERE raw_lots.position_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY raw_lots.position_id) AS inventory_location_balance_material_out ON inventory_location_balance_material_out.position_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT stock_activities.clearance_inventory_allocation_id AS allocation_id, sum(stock_activities.quantity_out) AS quantity 
FROM stock_activities 
WHERE stock_activities.activity_type = 'EXPIRED_CLEARANCE' AND stock_activities.clearance_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.clearance_inventory_allocation_id) AS inventory_location_balance_clearance_out ON inventory_location_balance_clearance_out.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT transfer_out_lines.inventory_receipt_location_id AS allocation_id, sum(transfer_out_lines.quantity) AS transferred_out_qty 
FROM transfer_out_lines JOIN transfer_outs ON transfer_outs.id = transfer_out_lines.transfer_out_id 
WHERE transfer_outs.status = 'Confirmed' AND transfer_out_lines.inventory_receipt_location_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY transfer_out_lines.inventory_receipt_location_id) AS inventory_location_balance_transferred ON inventory_location_balance_transferred.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT transfer_out_return_locations.inventory_receipt_location_id AS allocation_id, sum(transfer_out_return_locations.quantity) AS returned_qty 
FROM transfer_out_return_locations JOIN transfer_out_return_lines ON transfer_out_return_lines.id = transfer_out_return_locations.return_line_id JOIN transfer_out_returns ON transfer_out_returns.id = transfer_out_return_lines.return_id 
WHERE transfer_out_returns.status = 'Confirmed' AND transfer_out_return_locations.inventory_receipt_location_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY transfer_out_return_locations.inventory_receipt_location_id) AS inventory_location_balance_returned ON inventory_location_balance_returned.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT inventory_location_balance_allocated_combined.allocation_id AS allocation_id, sum(inventory_location_balance_allocated_combined.booking_qty) AS booking_allocated_qty, sum(inventory_location_balance_allocated_combined.hold_qty) AS on_hold_qty, sum(inventory_location_balance_allocated_combined.direct_qty) AS direct_allocated_qty, sum(inventory_location_balance_allocated_combined.booking_qty) + sum(inventory_location_balance_allocated_combined.hold_qty) + sum(inventory_location_balance_allocated_combined.direct_qty) AS allocated_qty 
FROM (SELECT inventory_location_balance_allocated_booked_positions.allocation_id AS allocation_id, inventory_location_balance_allocated_booked_positions.quantity AS booking_qty, 0 AS hold_qty, 0 AS direct_qty 
FROM (SELECT 'booking' AS kind, anon_2.id AS position_id, operations_bookings.booking_header_id AS parent_id, operations_bookings.id AS booking_id, operations_bookings.operations_entry_id AS operations_entry_id, operations_order_lines.line_number AS line_number, operations_orders.external_po_number AS po_number, asn_booking_headers.asn_number AS asn_number, coalesce(asn_booking_headers.asn_number, operations_bookings.booking_ref) AS reference, operations_bookings.booking_ref AS booking_ref, operations_bookings.booked_qty AS committed_qty, operations_bookings.created_by AS created_by, operations_bookings.created_at AS created_at, operations_bookings.delivery_date AS delivery_date, coalesce(asn_booking_headers.status, 'Awaiting Delivery') AS display_status, anon_2.inventory_allocation_id AS allocation_id, anon_2.inventory_receipt_id AS receipt_id, anon_2.location_id AS location_id, inventory_receipts.item_id AS item_id, greatest(0, anon_2.allocated_qty - CASE WHEN (EXISTS (SELECT booked_progress_child.id 
FROM operations_batch_allocation_lines AS booked_progress_child JOIN operations_batch_allocations AS booked_progress_parent ON booked_progress_parent.id = booked_progress_child.allocation_id 
WHERE booked_progress_parent.operations_booking_id = operations_bookings.id AND booked_progress_child.issued_qty > 0)) THEN anon_2.issued_qty ELSE coalesce(anon_3.quantity, 0) END) AS quantity, operations_batch_allocations.id AS group_id 
FROM anon_2 JOIN operations_batch_allocations ON operations_batch_allocations.id = anon_2.allocation_id JOIN operations_bookings ON operations_bookings.id = operations_batch_allocations.operations_booking_id JOIN operations_order_lines ON operations_order_lines.id = operations_bookings.operations_entry_id JOIN operations_orders ON operations_orders.id = operations_order_lines.operations_order_id JOIN inventory_receipts ON inventory_receipts.id = anon_2.inventory_receipt_id LEFT OUTER JOIN asn_booking_headers ON asn_booking_headers.id = operations_bookings.booking_header_id LEFT OUTER JOIN inventory_stock_removals ON inventory_stock_removals.inventory_receipt_id = inventory_receipts.id LEFT OUTER JOIN (SELECT transfer_out_lines.transfer_out_id AS transfer_out_id, transfer_out_lines.inventory_receipt_location_id AS source_id, sum(transfer_out_lines.quantity) AS quantity 
FROM transfer_out_lines JOIN transfer_outs ON transfer_outs.id = transfer_out_lines.transfer_out_id 
WHERE transfer_outs.status = 'Confirmed' AND transfer_out_lines.inventory_receipt_location_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY transfer_out_lines.transfer_out_id, transfer_out_lines.inventory_receipt_location_id) AS anon_3 ON anon_3.transfer_out_id = operations_bookings.transfer_out_id AND anon_3.source_id = anon_2.inventory_allocation_id 
WHERE operations_batch_allocations.status = 'ACTIVE' AND greatest(0, anon_2.allocated_qty - CASE WHEN (EXISTS (SELECT booked_progress_child.id 
FROM operations_batch_allocation_lines AS booked_progress_child JOIN operations_batch_allocations AS booked_progress_parent ON booked_progress_parent.id = booked_progress_child.allocation_id 
WHERE booked_progress_parent.operations_booking_id = operations_bookings.id AND booked_progress_child.issued_qty > 0)) THEN anon_2.issued_qty ELSE coalesce(anon_3.quantity, 0) END) > 0 AND inventory_stock_removals.id IS NULL AND inventory_receipts.inventory_reset_run_id IS NULL AND anon_2.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1)) AS inventory_location_balance_allocated_booked_positions 
WHERE true UNION ALL SELECT inventory_location_balance_allocated_response_owners.allocation_id AS allocation_id, 0 AS booking_qty, inventory_location_balance_allocated_response_owners.quantity AS hold_qty, 0 AS direct_qty 
FROM (SELECT 'response' AS kind, delivery_request_offer_allocation_lines.id AS position_id, delivery_request_offers.id AS owner_id, delivery_request_offer_lines.id AS line_id, delivery_request_offers.delivery_request_id AS request_id, delivery_request_offer_allocation_lines.inventory_allocation_id AS allocation_id, delivery_request_offer_allocation_lines.inventory_receipt_id AS receipt_id, delivery_request_offer_allocation_lines.location_id AS location_id, inventory_receipts.item_id AS item_id, delivery_request_offer_allocation_lines.allocated_qty - delivery_request_offer_allocation_lines.issued_qty AS quantity, delivery_request_offers.offer_ref AS reference, delivery_request_offers.status AS status, delivery_request_offers.created_by_user_id AS creator_id, delivery_request_offers.response_at AS created_at, delivery_request_offer_allocation_lines.location_id AS original_location_id, delivery_request_offer_allocation_lines.allocated_qty AS original_quantity, CAST('RESPONSE' AS VARCHAR(16)) AS reservation_mode 
FROM delivery_request_offer_allocation_lines JOIN delivery_request_offer_lines ON delivery_request_offer_lines.id = delivery_request_offer_allocation_lines.offer_line_id JOIN delivery_request_offers ON delivery_request_offers.id = delivery_request_offer_lines.offer_id JOIN inventory_receipts ON inventory_receipts.id = delivery_request_offer_allocation_lines.inventory_receipt_id LEFT OUTER JOIN inventory_stock_removals ON inventory_stock_removals.inventory_receipt_id = inventory_receipts.id 
WHERE delivery_request_offer_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) AND delivery_request_offer_allocation_lines.inventory_removal_run_id IS NULL AND ((delivery_request_offers.status IN ('AWAITING_RESPONSE') OR delivery_request_offers.status = 'CHANGES_REQUESTED' AND delivery_request_offers.inventory_removal_run_id IS NOT NULL) AND (delivery_request_offers.expires_at IS NULL OR delivery_request_offers.expires_at > CURRENT_TIMESTAMP) OR delivery_request_offers.status = 'ACCEPTED' AND delivery_request_offers.requires_delivery_confirmation IS true) AND delivery_request_offers.celiac_holding_response IS false AND delivery_request_offer_allocation_lines.allocated_qty > delivery_request_offer_allocation_lines.issued_qty AND inventory_stock_removals.id IS NULL AND inventory_receipts.inventory_reset_run_id IS NULL) AS inventory_location_balance_allocated_response_owners 
WHERE true UNION ALL SELECT inventory_location_balance_allocated_direct_positions.allocation_id AS allocation_id, 0 AS booking_qty, 0 AS hold_qty, inventory_location_balance_allocated_direct_positions.quantity AS direct_qty 
FROM (SELECT 'direct' AS kind, direct_excel_allocation_positions.id AS position_id, direct_excel_allocations.id AS parent_id, direct_excel_allocation_lines.id AS booking_id, CAST(NULL AS BIGINT) AS operations_entry_id, direct_excel_allocation_lines.line_number AS line_number, direct_excel_allocation_lines.po_number AS po_number, CAST(NULL AS VARCHAR) AS asn_number, direct_excel_allocations.reference AS reference, direct_excel_allocations.reference AS booking_ref, direct_excel_allocation_lines.requested_qty AS committed_qty, direct_excel_allocations.created_by AS created_by, direct_excel_allocations.created_at AS created_at, CAST(NULL AS DATE) AS delivery_date, 'ACTIVE' AS display_status, direct_excel_allocation_positions.inventory_allocation_id AS allocation_id, direct_excel_allocation_positions.inventory_receipt_id AS receipt_id, direct_excel_allocation_positions.location_id AS location_id, inventory_receipts.item_id AS item_id, direct_excel_allocation_positions.allocated_qty AS quantity, direct_excel_allocations.id AS group_id 
FROM direct_excel_allocation_positions JOIN direct_excel_allocation_lines ON direct_excel_allocation_lines.id = direct_excel_allocation_positions.line_id JOIN direct_excel_allocations ON direct_excel_allocations.id = direct_excel_allocation_lines.allocation_id JOIN inventory_receipts ON inventory_receipts.id = direct_excel_allocation_positions.inventory_receipt_id LEFT OUTER JOIN inventory_stock_removals ON inventory_stock_removals.inventory_receipt_id = inventory_receipts.id 
WHERE direct_excel_allocations.status = 'ACTIVE' AND direct_excel_allocation_positions.allocated_qty > 0 AND inventory_stock_removals.id IS NULL AND inventory_receipts.inventory_reset_run_id IS NULL AND direct_excel_allocation_positions.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1)) AS inventory_location_balance_allocated_direct_positions) AS inventory_location_balance_allocated_combined GROUP BY inventory_location_balance_allocated_combined.allocation_id) AS inventory_location_balance_allocated ON inventory_location_balance_allocated.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT inventory_location_balance_warehouse_held_owners.allocation_id AS allocation_id, sum(inventory_location_balance_warehouse_held_owners.quantity) AS warehouse_held_qty 
FROM (SELECT 'manual' AS kind, warehouse_stock_holding_positions.id AS position_id, warehouse_stock_holdings.id AS owner_id, warehouse_stock_holding_lines.id AS line_id, CAST(NULL AS BIGINT) AS request_id, warehouse_stock_holding_positions.inventory_allocation_id AS allocation_id, warehouse_stock_holding_positions.inventory_receipt_id AS receipt_id, warehouse_stock_holding_positions.location_id AS location_id, inventory_receipts.item_id AS item_id, warehouse_stock_holding_positions.allocated_qty AS quantity, CASE WHEN ((warehouse_stock_holdings.holding_ref LIKE 'WHH-' || '%') AND ((EXISTS (SELECT 1 
FROM operations_stock_holding_origins 
WHERE operations_stock_holding_origins.holding_id = warehouse_stock_holdings.id)) OR (EXISTS (SELECT 1 
FROM stock_activities JOIN warehouse_holding_actions ON CAST((stock_activities.metadata ->> 'holding_action_id') AS VARCHAR) = CAST(warehouse_holding_actions.id AS VARCHAR) 
WHERE warehouse_holding_actions.holding_id = warehouse_stock_holdings.id AND warehouse_holding_actions.kind = 'RECONCILE' AND CAST((stock_activities.metadata ->> 'holding_id') AS VARCHAR) = CAST(warehouse_stock_holdings.id AS VARCHAR) AND CAST((stock_activities.metadata ->> 'movement_type') AS VARCHAR) = 'OPERATIONS_HOLDING_RECONCILE')))) THEN 'OH-' || substr(warehouse_stock_holdings.holding_ref, 5) ELSE warehouse_stock_holdings.holding_ref END AS reference, warehouse_stock_holdings.status AS status, warehouse_stock_holdings.created_by AS creator_id, warehouse_stock_holdings.created_at AS created_at, warehouse_stock_holding_lines.original_location_id AS original_location_id, warehouse_stock_holding_lines.held_qty AS original_quantity, warehouse_stock_holdings.reservation_mode AS reservation_mode 
FROM warehouse_stock_holding_positions JOIN warehouse_stock_holding_lines ON warehouse_stock_holding_lines.id = warehouse_stock_holding_positions.holding_line_id JOIN warehouse_stock_holdings ON warehouse_stock_holdings.id = warehouse_stock_holding_lines.holding_id JOIN inventory_receipts ON inventory_receipts.id = warehouse_stock_holding_positions.inventory_receipt_id LEFT OUTER JOIN inventory_stock_removals ON inventory_stock_removals.inventory_receipt_id = inventory_receipts.id 
WHERE warehouse_stock_holding_positions.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) AND warehouse_stock_holdings.status IN ('ACTIVE', 'PARTIALLY TRANSFERRED') AND warehouse_stock_holdings.reservation_mode != 'BOOKED' AND warehouse_stock_holding_positions.allocated_qty > 0 AND inventory_stock_removals.id IS NULL AND inventory_receipts.inventory_reset_run_id IS NULL) AS inventory_location_balance_warehouse_held_owners GROUP BY inventory_location_balance_warehouse_held_owners.allocation_id) AS inventory_location_balance_warehouse_held ON inventory_location_balance_warehouse_held.allocation_id = inventory_receipt_locations.id 
WHERE inventory_receipt_locations.id IN (SELECT anon_1.allocation_id 
FROM anon_1)) AS inventory_location_balance"""

_LIFE_FIELDS = 'allocation_id BIGINT, receipt_id BIGINT, location_id BIGINT, received_location_qty NUMERIC, transferred_out_qty NUMERIC, returned_qty NUMERIC, removed_qty NUMERIC, remaining_qty NUMERIC, raw_remaining_qty NUMERIC, booking_allocated_qty NUMERIC, on_hold_qty NUMERIC, warehouse_held_qty NUMERIC, held_stock_qty NUMERIC, allocated_qty NUMERIC, available_qty NUMERIC'
_LIFE_SQL = """WITH anon_1 AS MATERIALIZED 
(SELECT inventory_receipt_locations.id AS allocation_id 
FROM inventory_receipt_locations 
WHERE inventory_receipt_locations.id = ANY($1))
 SELECT inventory_location_balance.allocation_id, inventory_location_balance.receipt_id, inventory_location_balance.location_id, inventory_location_balance.received_location_qty, inventory_location_balance.transferred_out_qty, inventory_location_balance.returned_qty, inventory_location_balance.removed_qty, inventory_location_balance.remaining_qty, inventory_location_balance.raw_remaining_qty, inventory_location_balance.booking_allocated_qty, inventory_location_balance.on_hold_qty, inventory_location_balance.warehouse_held_qty, inventory_location_balance.held_stock_qty, inventory_location_balance.allocated_qty, inventory_location_balance.available_qty 
FROM (SELECT inventory_receipt_locations.id AS allocation_id, inventory_receipt_locations.receipt_id AS receipt_id, inventory_receipt_locations.location_id AS location_id, inventory_receipt_locations.quantity AS received_location_qty, coalesce(inventory_location_balance_transferred.transferred_out_qty, 0) AS transferred_out_qty, coalesce(inventory_location_balance_returned.returned_qty, 0) AS returned_qty, coalesce(inventory_location_balance_ledger.removed_qty, 0) AS removed_qty, greatest(0, (((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0) + coalesce(inventory_location_balance_ledger.delta, 0)) AS remaining_qty, (((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0) + coalesce(inventory_location_balance_ledger.delta, 0) AS raw_remaining_qty, coalesce(inventory_location_balance_allocated.booking_allocated_qty, 0) AS booking_allocated_qty, coalesce(inventory_location_balance_allocated.on_hold_qty, 0) AS on_hold_qty, coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0) AS warehouse_held_qty, coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0) + coalesce(inventory_location_balance_allocated.on_hold_qty, 0) AS held_stock_qty, coalesce(inventory_location_balance_allocated.allocated_qty, 0) AS allocated_qty, CASE WHEN (EXISTS (SELECT flow_item.item_id 
FROM flow_item 
WHERE flow_item.item_id = inventory_receipts.item_id AND flow_item.kind = 'RAW')) THEN 0 WHEN (locations.location_kind = 'WAREHOUSE_HOLDING') THEN 0 WHEN (inventory_receipts.stock_issue_status != 'ACTIVE') THEN CASE WHEN (inventory_receipts.sfda_status IN ('CLEARED', 'NOT_APPLICABLE')) THEN greatest(0, (greatest(0, (((inventory_receipt_locations.quantity - coalesce(inventory_location_balance_transferred.transferred_out_qty, 0)) + coalesce(inventory_location_balance_returned.returned_qty, 0)) - coalesce(inventory_location_balance_internal_out.quantity, 0)) + coalesce(inventory_location_balance_internal_in.quantity, 0) + coalesce(inventory_location_balance_ledger.delta, 0)) - coalesce(inventory_location_balance_allocated.allocated_qty, 0)) - coalesce(inventory_location_balance_warehouse_held.warehouse_held_qty, 0)) ELSE 0 END ELSE 0 END AS available_qty 
FROM inventory_receipt_locations JOIN inventory_receipts ON inventory_receipts.id = inventory_receipt_locations.receipt_id JOIN locations ON locations.id = inventory_receipt_locations.location_id LEFT OUTER JOIN (SELECT stock_activities.from_inventory_allocation_id AS allocation_id, sum(stock_activities.internal_quantity) AS quantity 
FROM stock_activities 
WHERE stock_activities.internal_quantity IS NOT NULL AND stock_activities.from_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.from_inventory_allocation_id) AS inventory_location_balance_internal_out ON inventory_location_balance_internal_out.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT stock_activities.to_inventory_allocation_id AS allocation_id, sum(stock_activities.internal_quantity) AS quantity 
FROM stock_activities 
WHERE stock_activities.internal_quantity IS NOT NULL AND stock_activities.to_inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.to_inventory_allocation_id) AS inventory_location_balance_internal_in ON inventory_location_balance_internal_in.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT transfer_out_lines.inventory_receipt_location_id AS allocation_id, sum(transfer_out_lines.quantity) AS transferred_out_qty 
FROM transfer_out_lines JOIN transfer_outs ON transfer_outs.id = transfer_out_lines.transfer_out_id 
WHERE transfer_outs.status = 'Confirmed' AND transfer_out_lines.inventory_receipt_location_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY transfer_out_lines.inventory_receipt_location_id) AS inventory_location_balance_transferred ON inventory_location_balance_transferred.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT transfer_out_return_locations.inventory_receipt_location_id AS allocation_id, sum(transfer_out_return_locations.quantity) AS returned_qty 
FROM transfer_out_return_locations JOIN transfer_out_return_lines ON transfer_out_return_lines.id = transfer_out_return_locations.return_line_id JOIN transfer_out_returns ON transfer_out_returns.id = transfer_out_return_lines.return_id 
WHERE transfer_out_returns.status = 'Confirmed' AND transfer_out_return_locations.inventory_receipt_location_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY transfer_out_return_locations.inventory_receipt_location_id) AS inventory_location_balance_returned ON inventory_location_balance_returned.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT stock_activities.balance_allocation_id AS allocation_id, sum(coalesce(stock_activities.quantity_in, 0) - coalesce(stock_activities.quantity_out, 0)) AS delta, sum(CASE WHEN (stock_activities.activity_type = 'REMOVED') THEN stock_activities.quantity_out ELSE 0 END) AS removed_qty 
FROM stock_activities 
WHERE stock_activities.balance_allocation_id IS NOT NULL AND stock_activities.balance_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY stock_activities.balance_allocation_id) AS inventory_location_balance_ledger ON inventory_location_balance_ledger.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT inventory_location_balance_allocated_sources.allocation_id AS allocation_id, coalesce(inventory_location_balance_allocated_booking.allocated_qty, 0) AS booking_allocated_qty, coalesce(inventory_location_balance_allocated_delivery.allocated_qty, 0) AS on_hold_qty, coalesce(inventory_location_balance_allocated_booking.allocated_qty, 0) + coalesce(inventory_location_balance_allocated_delivery.allocated_qty, 0) AS allocated_qty 
FROM (SELECT DISTINCT inventory_location_balance_allocated_combined.allocation_id AS allocation_id 
FROM (SELECT operations_batch_allocation_lines.inventory_allocation_id AS allocation_id, sum(operations_batch_allocation_lines.allocated_qty) AS allocated_qty 
FROM operations_batch_allocation_lines JOIN operations_batch_allocations ON operations_batch_allocations.id = operations_batch_allocation_lines.allocation_id 
WHERE operations_batch_allocations.status = 'ACTIVE' AND operations_batch_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY operations_batch_allocation_lines.inventory_allocation_id UNION ALL SELECT delivery_request_offer_allocation_lines.inventory_allocation_id AS allocation_id, sum(delivery_request_offer_allocation_lines.allocated_qty) AS allocated_qty 
FROM delivery_request_offer_allocation_lines JOIN delivery_request_offer_lines ON delivery_request_offer_lines.id = delivery_request_offer_allocation_lines.offer_line_id JOIN delivery_request_offers ON delivery_request_offers.id = delivery_request_offer_lines.offer_id 
WHERE delivery_request_offers.status IN ('AWAITING_RESPONSE') AND (delivery_request_offers.expires_at IS NULL OR delivery_request_offers.expires_at > CURRENT_TIMESTAMP) AND delivery_request_offer_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY delivery_request_offer_allocation_lines.inventory_allocation_id) AS inventory_location_balance_allocated_combined) AS inventory_location_balance_allocated_sources LEFT OUTER JOIN (SELECT operations_batch_allocation_lines.inventory_allocation_id AS allocation_id, sum(operations_batch_allocation_lines.allocated_qty) AS allocated_qty 
FROM operations_batch_allocation_lines JOIN operations_batch_allocations ON operations_batch_allocations.id = operations_batch_allocation_lines.allocation_id 
WHERE operations_batch_allocations.status = 'ACTIVE' AND operations_batch_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY operations_batch_allocation_lines.inventory_allocation_id) AS inventory_location_balance_allocated_booking ON inventory_location_balance_allocated_booking.allocation_id = inventory_location_balance_allocated_sources.allocation_id LEFT OUTER JOIN (SELECT delivery_request_offer_allocation_lines.inventory_allocation_id AS allocation_id, sum(delivery_request_offer_allocation_lines.allocated_qty) AS allocated_qty 
FROM delivery_request_offer_allocation_lines JOIN delivery_request_offer_lines ON delivery_request_offer_lines.id = delivery_request_offer_allocation_lines.offer_line_id JOIN delivery_request_offers ON delivery_request_offers.id = delivery_request_offer_lines.offer_id 
WHERE delivery_request_offers.status IN ('AWAITING_RESPONSE') AND (delivery_request_offers.expires_at IS NULL OR delivery_request_offers.expires_at > CURRENT_TIMESTAMP) AND delivery_request_offer_allocation_lines.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY delivery_request_offer_allocation_lines.inventory_allocation_id) AS inventory_location_balance_allocated_delivery ON inventory_location_balance_allocated_delivery.allocation_id = inventory_location_balance_allocated_sources.allocation_id) AS inventory_location_balance_allocated ON inventory_location_balance_allocated.allocation_id = inventory_receipt_locations.id LEFT OUTER JOIN (SELECT warehouse_stock_holding_positions.inventory_allocation_id AS allocation_id, sum(warehouse_stock_holding_positions.allocated_qty) AS warehouse_held_qty 
FROM warehouse_stock_holding_positions JOIN warehouse_stock_holding_lines ON warehouse_stock_holding_lines.id = warehouse_stock_holding_positions.holding_line_id JOIN warehouse_stock_holdings ON warehouse_stock_holdings.id = warehouse_stock_holding_lines.holding_id 
WHERE warehouse_stock_holdings.status IN ('ACTIVE', 'PARTIALLY TRANSFERRED') AND warehouse_stock_holding_positions.allocated_qty > 0 AND warehouse_stock_holding_positions.inventory_allocation_id IN (SELECT anon_1.allocation_id 
FROM anon_1) GROUP BY warehouse_stock_holding_positions.inventory_allocation_id) AS inventory_location_balance_warehouse_held ON inventory_location_balance_warehouse_held.allocation_id = inventory_receipt_locations.id 
WHERE inventory_receipt_locations.id IN (SELECT anon_1.allocation_id 
FROM anon_1)) AS inventory_location_balance"""

