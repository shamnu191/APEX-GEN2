"""0321 independent Quality decisions, exact dispatch picks and actual material input."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0036_factory_controls'
down_revision = 'life_0035_schedule_lines'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.add_column('flow_quality_decision', sa.Column('request_key', sa.String(128)))
    op.add_column('flow_quality_decision', sa.Column('payload_sha256', sa.String(64)))
    op.create_unique_constraint('uq_flow_quality_decision_request_key', 'flow_quality_decision', ['request_key'])
    op.create_table('flow_load_pick_position',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('pick_id', sa.BigInteger(), sa.ForeignKey('flow_load_pick.id'), nullable=False),
        sa.Column('position_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('pick_id', 'position_id', name='uq_flow_load_pick_position'),
        sa.CheckConstraint('qty>0', name='ck_flow_load_pick_position_qty'))
    op.create_index('ix_flow_load_pick_position_pick_id', 'flow_load_pick_position', ['pick_id'])
    op.create_index('ix_flow_load_pick_position_position_id', 'flow_load_pick_position', ['position_id'])
    op.create_table('flow_completion_material',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('completion_id', sa.BigInteger(), sa.ForeignKey('flow_production_completion.id'), nullable=False),
        sa.Column('material_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('unit_id', sa.BigInteger(), sa.ForeignKey('item_measurement_units.id'), nullable=False),
        sa.Column('conversion_id', sa.BigInteger(), sa.ForeignKey('flow_conversion.id')),
        *[sa.Column(name, sa.Numeric(29,9), nullable=False) for name in
          ('booked_qty','entered_consumed','entered_returned','entered_loss','consumed','returned','loss','extra_issued')],
        sa.Column('selection_method', sa.String(8), nullable=False),
        sa.UniqueConstraint('completion_id', 'material_id', name='uq_flow_completion_material'),
        sa.CheckConstraint('booked_qty>=0 AND entered_consumed>=0 AND entered_returned>=0 AND entered_loss>=0 AND '
                           'consumed>=0 AND returned>=0 AND loss>=0 AND extra_issued>=0',
                           name='ck_flow_completion_material_qty'),
        sa.CheckConstraint("selection_method IN ('FEFO','MANUAL')", name='ck_flow_completion_material_selection'))
    op.create_index('ix_flow_completion_material_completion_id', 'flow_completion_material', ['completion_id'])
    op.execute("""CREATE FUNCTION flow_completion_input_immutable_0321() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Completion input history is permanent. Use an audited material correction.'; END $$""")
    op.execute('CREATE TRIGGER flow_completion_input_immutable_0321 BEFORE UPDATE OR DELETE ON flow_completion_material '
               'FOR EACH ROW EXECUTE FUNCTION flow_completion_input_immutable_0321()')
    for table in ('flow_completion_material','flow_load_pick_position'):
        op.execute(f"INSERT INTO browser_cache_sources(source_table,identity_column) VALUES ('{table}','id') ON CONFLICT DO NOTHING")
        for operation,reference in [('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')]:
            op.execute(f"CREATE OR REPLACE TRIGGER apex_bc_{operation.lower()}_0304 AFTER {operation} ON {table} {reference} FOR EACH STATEMENT EXECUTE FUNCTION apex_business_cache_changed_0304('id')")
    # Historical dispatch picks have no proven location attribution. Preserve
    # them unchanged; live dispatch resolves their currently eligible positions
    # under lock and records the actual selection before any stock issue.


def downgrade():
    raise RuntimeError('Retain permanent Quality, consumption and dispatch provenance; use a reviewed forward migration.')
