"""Collective replacement ownership, revision lineage and requested PO fields.

Revision ID: 20261027_0104_flow
Revises: 20261027_0103_compat

Existing migration history and business rows are retained. Existing replacement
records remain EXPLICIT. New collective proposals use one physical allocation
owner; linked originals record requirement coverage without copying stock.
Apply only after testing a restored local PostgreSQL copy. No automatic stamp,
reset, history rewrite, data conversion, or destructive downgrade is provided.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261029_0105_flow'
down_revision = '20261029_0104_compat'
branch_labels = None
depends_on = None

ADDITIONS = {
    'operations_orders': {'po_date':'date'},
    'sales_order_approvals': {'po_date':'date'},
    'sales_order_approval_lines': {'requested_line_number':'varchar'},
    'delivery_replacement_groups': {'mapping_mode':'varchar','allocation_owner_request_line_id':'bigint'},
    'delivery_request_offer_lines': {'replacement_group_id':'bigint','fulfillment_owner_line_id':'bigint'},
    'delivery_offer_revision_lines': {'replacement_group_id':'bigint','fulfillment_owner_request_line_id':'bigint'},
    'operations_bookings': {'replacement_group_id':'bigint','fulfillment_owner_booking_id':'bigint'},
    'transfer_out_replacement_original_lines': {'operations_order_line_id':'bigint','operations_booking_id':'bigint'},
}

OFFER_CHECK = "(disposition = 'STOCK_PROPOSED' AND original_qty_consumed > 0 AND ((fulfillment_owner_line_id IS NULL AND actual_fulfillment_qty > 0) OR (fulfillment_owner_line_id IS NOT NULL AND actual_fulfillment_qty = 0 AND actual_item_id IS NULL)) AND unable_remark IS NULL) OR (disposition = 'UNABLE_TO_SUPPLY' AND fulfillment_owner_line_id IS NULL AND actual_item_id IS NULL AND proposed_qty = 0 AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 AND unable_remark IS NOT NULL AND length(trim(unable_remark)) > 0)"
BOOKING_CHECK = "(fulfillment_owner_booking_id IS NULL AND actual_fulfillment_qty > 0) OR (fulfillment_owner_booking_id IS NOT NULL AND actual_fulfillment_qty = 0 AND fulfillment_mode = 'REPLACEMENT' AND transfer_out_id IS NULL)"
FK_COLUMNS = (
    ('delivery_replacement_groups','allocation_owner_request_line_id','delivery_request_lines'),
    ('delivery_request_offer_lines','replacement_group_id','delivery_replacement_groups'),
    ('delivery_request_offer_lines','fulfillment_owner_line_id','delivery_request_offer_lines'),
    ('delivery_offer_revision_lines','replacement_group_id','delivery_replacement_groups'),
    ('delivery_offer_revision_lines','fulfillment_owner_request_line_id','delivery_request_lines'),
    ('operations_bookings','replacement_group_id','delivery_replacement_groups'),
    ('operations_bookings','fulfillment_owner_booking_id','operations_bookings'),
    ('transfer_out_replacement_original_lines','operations_order_line_id','operations_order_lines'),
    ('transfer_out_replacement_original_lines','operations_booking_id','operations_bookings'),
)


def precheck(connection, *, applied=False):
    """Read-only structural check, not proof of complete business compatibility."""
    inspector = sa.inspect(connection)
    if connection.dialect.name != 'postgresql':
        return ['This revision requires PostgreSQL.']
    problems, tables = [], set(inspector.get_table_names())
    for table, additions in ADDITIONS.items():
        if table not in tables:
            problems.append(f'Required table {table} is missing.')
            continue
        columns = {column['name']:column for column in inspector.get_columns(table)}
        for column, expected in additions.items():
            if applied:
                if column not in columns:
                    problems.append(f'Required column {table}.{column} is missing.')
                elif expected == 'bigint' and not isinstance(columns[column]['type'],sa.BigInteger):
                    problems.append(f'{table}.{column} must be BIGINT.')
                elif expected == 'date' and not isinstance(columns[column]['type'],sa.Date):
                    problems.append(f'{table}.{column} must be DATE.')
                elif expected == 'varchar' and not isinstance(columns[column]['type'],sa.String):
                    problems.append(f'{table}.{column} must be character data.')
            elif column in columns:
                problems.append(f'{table}.{column} already exists under an older revision. Stop and audit its provenance; do not stamp.')
    if applied:
        for table,column,target in FK_COLUMNS:
            if table not in tables: continue
            matching = [fk for fk in inspector.get_foreign_keys(table) if fk.get('constrained_columns') == [column] and fk.get('referred_table') == target and fk.get('referred_columns') == ['id']]
            if not matching: problems.append(f'Missing canonical FK {table}.{column} → {target}.id.')
        for table, expected in (
            ('delivery_replacement_groups',{'ck_delivery_group_mapping_mode'}),
            ('delivery_request_offer_lines',{'ck_dr_offer_owner_not_self','ck_dr_offer_lines_disposition_values'}),
            ('operations_bookings',{'ck_operations_booking_owner_not_self','ck_operations_bookings_actual_fulfillment_qty_positive'}),
        ):
            if table in tables:
                names = {check['name'] for check in inspector.get_check_constraints(table)}
                if expected - names: problems.append(f'Missing checks on {table}: {sorted(expected-names)}')
    else:
        for table, name in (('delivery_request_offer_lines','ck_dr_offer_lines_disposition_values'),('operations_bookings','ck_operations_bookings_actual_fulfillment_qty_positive')):
            if table in tables and name not in {c['name'] for c in inspector.get_check_constraints(table)}:
                problems.append(f'Expected parent constraint {name} is missing.')
    return problems


def upgrade():
    connection = op.get_bind()
    if not op.get_context().as_sql:
        # Bound waiting and acquire one migration lock; no runtime DDL fallback.
        connection.execute(sa.text("SET LOCAL lock_timeout = '15s'"))
        connection.execute(sa.text("SET LOCAL statement_timeout = '120s'"))
        connection.execute(sa.text("SELECT pg_advisory_xact_lock(7041027, 104)"))
        problems = precheck(connection)
        if problems: raise RuntimeError('0104 flow precheck failed: ' + ' '.join(problems))
    op.add_column('operations_orders',sa.Column('po_date',sa.Date(),nullable=True))
    op.add_column('sales_order_approvals',sa.Column('po_date',sa.Date(),nullable=True))
    op.add_column('sales_order_approval_lines',sa.Column('requested_line_number',sa.String(80),nullable=True))
    op.add_column('delivery_replacement_groups',sa.Column('mapping_mode',sa.String(16),server_default='EXPLICIT',nullable=False))
    for table,column,target in FK_COLUMNS:
        op.add_column(table,sa.Column(column,sa.BigInteger(),nullable=True))
        # Explicit names kept under PostgreSQL's 63-byte identifier limit.
        short = {'delivery_replacement_groups':'drg','delivery_request_offer_lines':'drol','delivery_offer_revision_lines':'drl','operations_bookings':'ob','transfer_out_replacement_original_lines':'tro'}.get(table,table)
        op.create_foreign_key(f'fk_0104_{short}_{column}',table,target,[column],['id'],ondelete='RESTRICT')
        # Model index names are dialect-truncated consistently by SQLAlchemy.
        op.create_index(op.f(f'ix_{table}_{column}'),table,[column])
    op.create_check_constraint('ck_delivery_group_mapping_mode','delivery_replacement_groups',"mapping_mode IN ('EXPLICIT','COLLECTIVE') AND (mapping_mode = 'EXPLICIT' OR allocation_owner_request_line_id IS NOT NULL)")
    op.drop_constraint('ck_dr_offer_lines_disposition_values','delivery_request_offer_lines',type_='check')
    op.create_check_constraint('ck_dr_offer_lines_disposition_values','delivery_request_offer_lines',OFFER_CHECK)
    op.create_check_constraint('ck_dr_offer_owner_not_self','delivery_request_offer_lines','fulfillment_owner_line_id IS NULL OR fulfillment_owner_line_id <> id')
    op.drop_constraint('ck_operations_bookings_actual_fulfillment_qty_positive','operations_bookings',type_='check')
    op.create_check_constraint('ck_operations_bookings_actual_fulfillment_qty_positive','operations_bookings',BOOKING_CHECK)
    op.create_check_constraint('ck_operations_booking_owner_not_self','operations_bookings','fulfillment_owner_booking_id IS NULL OR fulfillment_owner_booking_id <> id')
    op.create_unique_constraint('uq_tro_collective_booking_coverage','transfer_out_replacement_original_lines',['transfer_out_id','operations_booking_id'])


def downgrade():
    raise RuntimeError('Automatic downgrade is disabled: collective bookings and proposal history must not lose their lineage. Restore the rehearsed full database backup together with matching source in a separate recovery environment.')
