"""Standalone Life production. Existing Work, schedules and production orders remain mandatory-linked."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0052_direct'
down_revision = 'life_0051_studio'
branch_labels = depends_on = None


def upgrade():
    op.create_table('flow_direct_order',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('bom_id', sa.BigInteger, sa.ForeignKey('flow_bom.id'), nullable=False),
        sa.Column('line_id', sa.BigInteger, sa.ForeignKey('flow_line.id'), nullable=False),
        sa.Column('qty', sa.BigInteger, nullable=False),
        sa.Column('produced_qty', sa.BigInteger, nullable=False),
        sa.Column('loss_qty', sa.BigInteger, nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('created_by', sa.BigInteger, sa.ForeignKey('users.id'), nullable=False),
        sa.Column('started_by', sa.BigInteger, sa.ForeignKey('users.id')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True)),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.Column('parked_at', sa.DateTime(timezone=True)),
        sa.Column('clock_stop', sa.DateTime(timezone=True)),
        sa.Column('idle_ms', sa.BigInteger),
        sa.Column('draft_text', sa.Text),
        sa.Column('run_batch_id', sa.BigInteger, sa.ForeignKey('flow_batch.id')),
        sa.Column('remarks', sa.Text),
        sa.Column('item_id', sa.BigInteger, sa.ForeignKey('items.id'), nullable=False),
        sa.Column('pieces_per_unit', sa.BigInteger, nullable=False),
        sa.Column('pack_rate_id', sa.BigInteger, sa.ForeignKey('flow_conversion.id')),
        sa.UniqueConstraint('request_key'),
        sa.UniqueConstraint('run_batch_id'))
    op.create_index('ix_flow_direct_order_line_id', 'flow_direct_order', ['line_id'])
    op.create_index('ix_flow_direct_order_status', 'flow_direct_order', ['status'])
    op.create_index('ix_flow_direct_order_item_id', 'flow_direct_order', ['item_id'])
    op.create_table('flow_direct_booking',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('order_id', sa.BigInteger, sa.ForeignKey('flow_direct_order.id'), nullable=False),
        sa.Column('material_id', sa.BigInteger, sa.ForeignKey('items.id'), nullable=False),
        sa.Column('lot_id', sa.BigInteger, sa.ForeignKey('flow_raw_lot.id'), nullable=False),
        sa.Column('qty', sa.Numeric(29, 9), nullable=False),
        sa.UniqueConstraint('order_id', 'lot_id'))
    op.create_index('ix_flow_direct_booking_order_id', 'flow_direct_booking', ['order_id'])
    op.create_index('ix_flow_direct_booking_lot_id', 'flow_direct_booking', ['lot_id'])
    op.create_table('flow_direct_completion',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('order_id', sa.BigInteger, sa.ForeignKey('flow_direct_order.id'), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('actor_id', sa.BigInteger, sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('qty', sa.BigInteger, nullable=False),
        sa.Column('loss_qty', sa.BigInteger, nullable=False),
        sa.Column('remarks', sa.Text),
        sa.UniqueConstraint('request_key'))
    op.create_index('ix_flow_direct_completion_order_id', 'flow_direct_completion', ['order_id'])
    op.create_table('flow_direct_usage',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger, sa.ForeignKey('flow_batch.id'), nullable=False),
        sa.Column('lot_id', sa.BigInteger, sa.ForeignKey('flow_raw_lot.id'), nullable=False),
        sa.Column('material_id', sa.BigInteger, sa.ForeignKey('items.id'), nullable=False),
        sa.Column('expected', sa.Numeric(29, 9), nullable=False),
        sa.Column('issued', sa.Numeric(29, 9), nullable=False),
        sa.Column('consumed', sa.Numeric(29, 9), nullable=False),
        sa.Column('returned', sa.Numeric(29, 9), nullable=False),
        sa.Column('loss', sa.Numeric(29, 9), nullable=False),
        sa.Column('settled', sa.Boolean, nullable=False),
        sa.UniqueConstraint('batch_id', 'lot_id'))
    op.create_index('ix_flow_direct_usage_batch_id', 'flow_direct_usage', ['batch_id'])
    op.create_table('flow_direct_consumption',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('completion_id', sa.BigInteger, sa.ForeignKey('flow_direct_completion.id'), nullable=False),
        sa.Column('usage_id', sa.BigInteger, sa.ForeignKey('flow_direct_usage.id'), nullable=False),
        sa.Column('unit_id', sa.BigInteger, sa.ForeignKey('item_measurement_units.id'), nullable=False),
        sa.Column('conversion_id', sa.BigInteger, sa.ForeignKey('flow_conversion.id')),
        sa.Column('entered_consumed', sa.Numeric(29, 9), nullable=False),
        sa.Column('entered_returned', sa.Numeric(29, 9), nullable=False),
        sa.Column('entered_loss', sa.Numeric(29, 9), nullable=False),
        sa.Column('consumed', sa.Numeric(29, 9), nullable=False),
        sa.Column('returned', sa.Numeric(29, 9), nullable=False),
        sa.Column('loss', sa.Numeric(29, 9), nullable=False),
        sa.UniqueConstraint('completion_id', 'usage_id'))
    op.create_index('ix_flow_direct_consumption_completion_id', 'flow_direct_consumption', ['completion_id'])
    op.create_index('ix_flow_direct_consumption_usage_id', 'flow_direct_consumption', ['usage_id'])
    op.create_table('flow_direct_completion_material',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('completion_id', sa.BigInteger, sa.ForeignKey('flow_direct_completion.id'), nullable=False),
        sa.Column('material_id', sa.BigInteger, sa.ForeignKey('items.id'), nullable=False),
        sa.Column('unit_id', sa.BigInteger, sa.ForeignKey('item_measurement_units.id'), nullable=False),
        sa.Column('conversion_id', sa.BigInteger, sa.ForeignKey('flow_conversion.id')),
        sa.Column('booked_qty', sa.Numeric(29, 9), nullable=False),
        sa.Column('entered_consumed', sa.Numeric(29, 9), nullable=False),
        sa.Column('entered_returned', sa.Numeric(29, 9), nullable=False),
        sa.Column('entered_loss', sa.Numeric(29, 9), nullable=False),
        sa.Column('consumed', sa.Numeric(29, 9), nullable=False),
        sa.Column('returned', sa.Numeric(29, 9), nullable=False),
        sa.Column('loss', sa.Numeric(29, 9), nullable=False),
        sa.Column('extra_issued', sa.Numeric(29, 9), nullable=False),
        sa.Column('selection_method', sa.String(8), nullable=False),
        sa.UniqueConstraint('completion_id', 'material_id', name='uq_flow_direct_completion_material'))
    op.create_index('ix_flow_direct_completion_material_completion_id', 'flow_direct_completion_material', ['completion_id'])
    op.create_table('flow_direct_output',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger, sa.ForeignKey('flow_batch.id'), nullable=False),
        sa.Column('order_id', sa.BigInteger, sa.ForeignKey('flow_direct_order.id'), nullable=False),
        sa.Column('completion_id', sa.BigInteger, sa.ForeignKey('flow_direct_completion.id'), nullable=False),
        sa.UniqueConstraint('batch_id'))
    op.create_index('ix_flow_direct_output_order_id', 'flow_direct_output', ['order_id'])
    op.create_index('ix_flow_direct_output_completion_id', 'flow_direct_output', ['completion_id'])


def downgrade():
    raise RuntimeError('Roll back code and retain the additive direct production records.')
