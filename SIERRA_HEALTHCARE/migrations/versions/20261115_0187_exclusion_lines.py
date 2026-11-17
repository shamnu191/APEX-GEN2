"""Healthcare-only line exclusions, preserving 0186 whole-PO history."""
from alembic import op
import sqlalchemy as sa

revision = '20261115_0187_exclusion_lines'
down_revision = '20261115_0186_po_comments'
branch_labels = None
depends_on = None


def upgrade():
    owner = op.get_bind().execute(sa.text('SELECT workspace FROM apex_database_identity WHERE id=1')).scalar_one_or_none()
    if owner != 'healthcare':
        raise RuntimeError('0187 exclusion scope migration is Healthcare-only.')
    op.create_unique_constraint('uq_operations_lines_id_order', 'operations_order_lines', ['id', 'operations_order_id'])
    op.add_column('auto_allocation_excluded_pos', sa.Column('operations_order_line_id', sa.BigInteger(), nullable=True))
    op.add_column('auto_allocation_excluded_pos', sa.Column('scope', sa.String(8), nullable=False, server_default='PO'))
    op.create_foreign_key('fk_aa_exclusion_canonical_line', 'auto_allocation_excluded_pos', 'operations_order_lines',
        ['operations_order_line_id','operations_order_id'], ['id','operations_order_id'], ondelete='RESTRICT')
    op.create_check_constraint('ck_aa_exclusion_scope', 'auto_allocation_excluded_pos',
        "(scope = 'PO' AND operations_order_line_id IS NULL) OR (scope = 'LINE' AND operations_order_line_id IS NOT NULL)")
    op.drop_index('uq_auto_allocation_excluded_active_po', table_name='auto_allocation_excluded_pos')
    op.create_index('uq_auto_allocation_excluded_active_po', 'auto_allocation_excluded_pos', ['operations_order_id'], unique=True,
        postgresql_where=sa.text('is_active = true AND operations_order_line_id IS NULL'))
    op.create_index('uq_auto_allocation_excluded_active_line', 'auto_allocation_excluded_pos', ['operations_order_line_id'], unique=True,
        postgresql_where=sa.text('is_active = true AND operations_order_line_id IS NOT NULL'))
    op.create_index('ix_aa_exclusion_active_lookup', 'auto_allocation_excluded_pos', ['operations_order_id','operations_order_line_id','is_active'])
    # Header lock is shared with exclusion services and Auto Allocation confirmation.
    # The trigger also protects writes outside the HTTP boundary from conflicting scopes.
    op.execute("""
    CREATE FUNCTION apex_aa_exclusion_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'UPDATE' AND (NEW.operations_order_id IS DISTINCT FROM OLD.operations_order_id
        OR NEW.operations_order_line_id IS DISTINCT FROM OLD.operations_order_line_id
        OR NEW.scope IS DISTINCT FROM OLD.scope) THEN
        RAISE EXCEPTION 'Exclusion identity is immutable; restore and add a new scope' USING ERRCODE='23514';
      END IF;
      PERFORM id FROM operations_orders WHERE id=NEW.operations_order_id FOR UPDATE;
      IF NEW.is_active AND EXISTS (
        SELECT 1 FROM auto_allocation_excluded_pos e
        WHERE e.operations_order_id=NEW.operations_order_id AND e.is_active
          AND e.id IS DISTINCT FROM NEW.id
          AND (e.operations_order_line_id IS NULL OR NEW.operations_order_line_id IS NULL
            OR e.operations_order_line_id=NEW.operations_order_line_id)
      ) THEN
        RAISE EXCEPTION 'Conflicting active PO or line exclusion' USING ERRCODE='23505';
      END IF;
      RETURN NEW;
    END; $$;
    CREATE TRIGGER trg_aa_exclusion_scope_guard BEFORE INSERT OR UPDATE
      ON auto_allocation_excluded_pos FOR EACH ROW EXECUTE FUNCTION apex_aa_exclusion_scope_guard();
    """)


def downgrade():
    raise RuntimeError('Forward-only migration; exclusion history must not be deleted.')
