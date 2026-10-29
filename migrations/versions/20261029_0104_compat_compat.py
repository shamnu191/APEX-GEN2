"""Forward compatibility from the authentic 0102 release to controlled workflows.

Original 0102 data remains in place. This revision supports the audited state:
no legacy Sales requests/group mappings/workflow links and one current offer per
request. Other states fail before DDL and require an explicit data conversion.
The released, unapplied 20261027_controlled script is retained outside versions.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261029_0104_compat'
down_revision = '20261029_0103_workflow'
branch_labels = None
depends_on = None

LEGACY_BUSINESS_TABLES = (
    'sales_order_requests', 'sales_order_request_lines', 'workflow_task_links',
    'delivery_replacement_groups', 'delivery_replacement_rows',
    'delivery_replacement_mappings', 'delivery_replacement_allocation_links',
)
RENAMED_TABLES = {
    'delivery_replacement_groups': 'legacy_0102_delivery_replacement_groups',
    'delivery_replacement_mappings': 'legacy_0102_delivery_replacement_mappings',
}
NEW_TABLES = (
    'sales_order_approvals', 'sales_order_approval_lines', 'delivery_offer_revisions',
    'delivery_offer_revision_lines', 'delivery_offer_revision_allocations',
    'delivery_replacement_originals', 'delivery_replacement_items',
)
REQUIRED_COLUMNS = {
    'delivery_replacement_groups': {'id','delivery_request_id','offer_id','mode','remarks'},
    'delivery_replacement_mappings': {'id','replacement_row_id','delivery_request_line_id','operations_entry_id','offer_line_id','physical_qty','satisfied_qty','mapping_basis'},
    'delivery_replacement_rows': {'id','group_id','item_id','physical_qty'},
    'delivery_replacement_allocation_links': {'id','mapping_id','offer_allocation_id'},
    'delivery_request_offers': {'id','delivery_request_id','is_current','revision_number','supersedes_offer_id','submission_token','payload_digest','decision_remarks'},
    'user_dashboard_layouts': {'id','user_id'},
}


def precheck(connection):
    """Read only; return reasons to stop rather than infer missing history."""
    if connection.dialect.name != 'postgresql':
        return ['The canonical PostgreSQL database is required.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    errors = []
    for table in LEGACY_BUSINESS_TABLES:
        if table not in tables:
            errors.append(f'Missing authentic 0102 table: {table}.')
        elif connection.execute(sa.text(f'SELECT EXISTS (SELECT 1 FROM "{table}" LIMIT 1)')).scalar_one():
            errors.append(f'{table} contains legacy business history; a reviewed conversion is required.')
    for table, required in REQUIRED_COLUMNS.items():
        if table not in tables:
            errors.append(f'Missing required table: {table}.')
            continue
        columns = {column['name']: column for column in inspector.get_columns(table)}
        if required - set(columns):
            errors.append(f'{table} does not match the authentic 0102 schema.')
        if any(str(columns[name]['type']) != 'BIGINT' for name in required if (name=='id' or name.endswith('_id')) and name in columns):
            errors.append(f'{table} has a non-BIGINT canonical relationship.')
    for table in (*NEW_TABLES, *RENAMED_TABLES.values()):
        if table in tables:
            errors.append(f'{table} already exists; this is not an untouched 0102 schema.')
    for table, reserved in {'delivery_request_offers': {'version','change_request_remarks'}, 'user_dashboard_layouts': {'ui_preferences'}}.items():
        if table in tables and reserved & {column['name'] for column in inspector.get_columns(table)}:
            errors.append(f'{table} already contains candidate columns. Investigate partial/mixed history.')
    if errors:
        return errors
    if connection.execute(sa.text('SELECT EXISTS (SELECT 1 FROM delivery_request_offers GROUP BY delivery_request_id HAVING count(*)>1)')).scalar_one():
        errors.append('Multiple historical offers exist for a request; preserve and convert that history explicitly.')
    if connection.execute(sa.text('SELECT EXISTS (SELECT 1 FROM delivery_request_offers WHERE NOT is_current OR revision_number<>1 OR supersedes_offer_id IS NOT NULL)')).scalar_one():
        errors.append('Historical/noncurrent offer revisions require an explicit conversion.')
    return errors


def _retain_legacy_table(connection, old, new):
    # Foreign keys retain their referenced table OID across a rename. Preserve
    # the old tables/constraints/sequences; free index names for new canonical tables.
    schema = connection.execute(sa.text('SELECT current_schema()')).scalar_one()
    indexes = list(connection.execute(sa.text('SELECT indexname FROM pg_indexes WHERE schemaname=:schema AND tablename=:table ORDER BY indexname'), {'schema':schema,'table':old}).scalars())
    quote = connection.dialect.identifier_preparer.quote
    op.rename_table(old,new,schema=schema)
    for name in indexes:
        retained = 'legacy_0102_' + name
        if len(retained)>63:
            raise RuntimeError('Legacy index name is too long for safe retention.')
        op.execute(sa.text(f'ALTER INDEX {quote(schema)}.{quote(name)} RENAME TO {quote(retained)}'))


def upgrade():
    connection = op.get_bind()
    op.execute("SET LOCAL lock_timeout='5s'")
    # Stop concurrent legacy writers while checking the assumptions again inside
    # the same transaction that performs DDL. No business rows are changed.
    lock_tables = ','.join('"'+name+'"' for name in (*LEGACY_BUSINESS_TABLES,'delivery_requests','delivery_request_offers'))
    op.execute(sa.text('LOCK TABLE '+lock_tables+' IN ACCESS EXCLUSIVE MODE'))
    errors = precheck(connection)
    if errors:
        raise RuntimeError('0103 compatibility check stopped the upgrade: '+' '.join(errors))
    for old,new in RENAMED_TABLES.items():
        _retain_legacy_table(connection,old,new)
    uniques = {item['name'] for item in sa.inspect(connection).get_unique_constraints('delivery_request_offers')}
    if 'uq_delivery_request_offers_request' not in uniques:
        op.create_unique_constraint('uq_delivery_request_offers_request','delivery_request_offers',['delivery_request_id'])
    op.add_column('user_dashboard_layouts', sa.Column('ui_preferences', postgresql.JSONB(), nullable=True))
    op.add_column('delivery_request_offers', sa.Column('version', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('delivery_request_offers', sa.Column('change_request_remarks', sa.Text(), nullable=True))
    op.execute("CREATE TABLE sales_order_approvals (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\trequest_ref VARCHAR(32) NOT NULL, \n\trequester_id BIGINT NOT NULL, \n\tsubmission_token VARCHAR(64) NOT NULL, \n\tpayload_digest VARCHAR(64) NOT NULL, \n\tpo_number VARCHAR(120) NOT NULL, \n\tstatus VARCHAR(16) NOT NULL, \n\tversion INTEGER NOT NULL, \n\toperations_order_id BIGINT, \n\tpo_type_id BIGINT, \n\tsupervisor_user_id BIGINT, \n\tsalesman_user_id BIGINT NOT NULL, \n\tarea VARCHAR(180), \n\thospital VARCHAR(300), \n\thospital_internal_po VARCHAR(180), \n\ttender VARCHAR(180), \n\tmoh_code VARCHAR(160), \n\thospital_code VARCHAR(160), \n\tremarks TEXT, \n\treviewed_by_user_id BIGINT, \n\treviewed_at TIMESTAMP WITH TIME ZONE, \n\treview_remarks TEXT, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_sales_approval_submit UNIQUE (requester_id, submission_token), \n\tCONSTRAINT uq_sales_approval_ref UNIQUE (request_ref), \n\tCONSTRAINT ck_sales_approval_status CHECK (status IN ('PENDING','APPROVED','REJECTED')), \n\tFOREIGN KEY(requester_id) REFERENCES users (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(operations_order_id) REFERENCES operations_orders (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(po_type_id) REFERENCES po_types (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(supervisor_user_id) REFERENCES users (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(salesman_user_id) REFERENCES users (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(reviewed_by_user_id) REFERENCES users (id) ON DELETE RESTRICT\n)")
    op.execute('CREATE INDEX ix_sales_order_approvals_operations_order_id ON sales_order_approvals (operations_order_id)')
    op.execute('CREATE INDEX ix_sales_order_approvals_po_number ON sales_order_approvals (po_number)')
    op.execute('CREATE INDEX ix_sales_order_approvals_po_type_id ON sales_order_approvals (po_type_id)')
    op.execute('CREATE INDEX ix_sales_order_approvals_requester_id ON sales_order_approvals (requester_id)')
    op.execute('CREATE INDEX ix_sales_order_approvals_reviewed_by_user_id ON sales_order_approvals (reviewed_by_user_id)')
    op.execute('CREATE INDEX ix_sales_order_approvals_salesman_user_id ON sales_order_approvals (salesman_user_id)')
    op.execute('CREATE INDEX ix_sales_order_approvals_status ON sales_order_approvals (status)')
    op.execute('CREATE INDEX ix_sales_order_approvals_supervisor_user_id ON sales_order_approvals (supervisor_user_id)')
    op.execute('CREATE TABLE sales_order_approval_lines (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\tapproval_id BIGINT NOT NULL, \n\tposition INTEGER NOT NULL, \n\titem_id BIGINT NOT NULL, \n\tquantity BIGINT NOT NULL, \n\tschedule_date DATE, \n\tprice_wo_vat NUMERIC(18, 3), \n\tvat_rate INTEGER, \n\toperations_order_line_id BIGINT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_sales_approval_line_position UNIQUE (approval_id, position), \n\tCONSTRAINT ck_sales_approval_line_qty CHECK (quantity > 0), \n\tFOREIGN KEY(approval_id) REFERENCES sales_order_approvals (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(item_id) REFERENCES items (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(operations_order_line_id) REFERENCES operations_order_lines (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_sales_order_approval_lines_approval_id ON sales_order_approval_lines (approval_id)')
    op.execute('CREATE INDEX ix_sales_order_approval_lines_item_id ON sales_order_approval_lines (item_id)')
    op.execute('CREATE UNIQUE INDEX ix_sales_order_approval_lines_operations_order_line_id ON sales_order_approval_lines (operations_order_line_id)')
    op.execute('CREATE TABLE delivery_offer_revisions (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\toffer_id BIGINT NOT NULL, \n\tversion INTEGER NOT NULL, \n\tevent VARCHAR(32) NOT NULL, \n\tstatus VARCHAR(32) NOT NULL, \n\tactor_id BIGINT NOT NULL, \n\tremarks TEXT, \n\twarehouse_remarks TEXT, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_revision_version UNIQUE (offer_id, version), \n\tFOREIGN KEY(offer_id) REFERENCES delivery_request_offers (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_offer_revisions_actor_id ON delivery_offer_revisions (actor_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revisions_offer_id ON delivery_offer_revisions (offer_id)')
    op.execute('CREATE TABLE delivery_replacement_groups (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\toffer_id BIGINT NOT NULL, \n\tversion INTEGER NOT NULL, \n\tposition INTEGER NOT NULL, \n\toperations_order_id BIGINT NOT NULL, \n\tconfirmed_by_user_id BIGINT NOT NULL, \n\tequivalence_remarks TEXT NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_replacement_group_position UNIQUE (offer_id, version, position), \n\tFOREIGN KEY(offer_id) REFERENCES delivery_request_offers (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(operations_order_id) REFERENCES operations_orders (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(confirmed_by_user_id) REFERENCES users (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_replacement_groups_confirmed_by_user_id ON delivery_replacement_groups (confirmed_by_user_id)')
    op.execute('CREATE INDEX ix_delivery_replacement_groups_offer_id ON delivery_replacement_groups (offer_id)')
    op.execute('CREATE INDEX ix_delivery_replacement_groups_operations_order_id ON delivery_replacement_groups (operations_order_id)')
    op.execute('CREATE TABLE delivery_offer_revision_lines (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\trevision_id BIGINT NOT NULL, \n\trequest_line_id BIGINT NOT NULL, \n\tdisposition VARCHAR(24) NOT NULL, \n\toriginal_qty BIGINT NOT NULL, \n\tphysical_qty BIGINT NOT NULL, \n\tunable_remark TEXT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_revision_line UNIQUE (revision_id, request_line_id), \n\tFOREIGN KEY(revision_id) REFERENCES delivery_offer_revisions (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(request_line_id) REFERENCES delivery_request_lines (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_lines_request_line_id ON delivery_offer_revision_lines (request_line_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_lines_revision_id ON delivery_offer_revision_lines (revision_id)')
    op.execute('CREATE TABLE delivery_replacement_items (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\tgroup_id BIGINT NOT NULL, \n\titem_id BIGINT NOT NULL, \n\tquantity BIGINT NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_group_item UNIQUE (group_id, item_id), \n\tCONSTRAINT ck_delivery_group_item_qty CHECK (quantity > 0), \n\tFOREIGN KEY(group_id) REFERENCES delivery_replacement_groups (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(item_id) REFERENCES items (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_replacement_items_group_id ON delivery_replacement_items (group_id)')
    op.execute('CREATE INDEX ix_delivery_replacement_items_item_id ON delivery_replacement_items (item_id)')
    op.execute('CREATE TABLE delivery_replacement_originals (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\tgroup_id BIGINT NOT NULL, \n\trequest_line_id BIGINT NOT NULL, \n\tqty_to_satisfy BIGINT NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_group_original UNIQUE (group_id, request_line_id), \n\tCONSTRAINT ck_delivery_group_original_qty CHECK (qty_to_satisfy > 0), \n\tFOREIGN KEY(group_id) REFERENCES delivery_replacement_groups (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(request_line_id) REFERENCES delivery_request_lines (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_replacement_originals_group_id ON delivery_replacement_originals (group_id)')
    op.execute('CREATE INDEX ix_delivery_replacement_originals_request_line_id ON delivery_replacement_originals (request_line_id)')
    op.execute('CREATE TABLE delivery_offer_revision_allocations (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\trevision_line_id BIGINT NOT NULL, \n\titem_id BIGINT NOT NULL, \n\tinventory_receipt_id BIGINT NOT NULL, \n\tinventory_allocation_id BIGINT NOT NULL, \n\tlocation_id BIGINT NOT NULL, \n\tquantity BIGINT NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT ck_delivery_revision_allocation_qty CHECK (quantity > 0), \n\tFOREIGN KEY(revision_line_id) REFERENCES delivery_offer_revision_lines (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(item_id) REFERENCES items (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(inventory_receipt_id) REFERENCES inventory_receipts (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(inventory_allocation_id) REFERENCES inventory_receipt_locations (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(location_id) REFERENCES locations (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_allocations_inventory_allocation_id ON delivery_offer_revision_allocations (inventory_allocation_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_allocations_inventory_receipt_id ON delivery_offer_revision_allocations (inventory_receipt_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_allocations_item_id ON delivery_offer_revision_allocations (item_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_allocations_location_id ON delivery_offer_revision_allocations (location_id)')
    op.execute('CREATE INDEX ix_delivery_offer_revision_allocations_revision_line_id ON delivery_offer_revision_allocations (revision_line_id)')
    op.execute('CREATE TABLE delivery_replacement_mappings (\n\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n\toriginal_id BIGINT NOT NULL, \n\treplacement_id BIGINT NOT NULL, \n\tphysical_qty BIGINT NOT NULL, \n\tsatisfied_qty BIGINT NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_delivery_group_mapping UNIQUE (original_id, replacement_id), \n\tCONSTRAINT ck_delivery_group_mapping_qty CHECK (physical_qty > 0 AND satisfied_qty > 0), \n\tFOREIGN KEY(original_id) REFERENCES delivery_replacement_originals (id) ON DELETE RESTRICT, \n\tFOREIGN KEY(replacement_id) REFERENCES delivery_replacement_items (id) ON DELETE RESTRICT\n)')
    op.execute('CREATE INDEX ix_delivery_replacement_mappings_original_id ON delivery_replacement_mappings (original_id)')
    op.execute('CREATE INDEX ix_delivery_replacement_mappings_replacement_id ON delivery_replacement_mappings (replacement_id)')


def downgrade():
    raise RuntimeError("This compatibility revision preserves auditable history. Use a verified backup/reviewed forward repair; automatic downgrade is disabled.")
