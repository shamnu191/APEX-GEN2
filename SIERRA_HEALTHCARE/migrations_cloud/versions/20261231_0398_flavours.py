"""Optional child identifiers shared by every position of a Healthcare receipt."""
from alembic import op
import sqlalchemy as sa

revision = '20261231_0398_flavours'
down_revision = '20261231_0397_asn_evidence'
branch_labels = depends_on = None


def upgrade():
    op.create_table('item_flavours',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('name', sa.String(150), nullable=False),
        sa.Column('code', sa.String(100), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('item_id','id', name='uq_flavour_owner'),
        sa.UniqueConstraint('code', name='uq_flavour_code'))
    op.add_column('inventory_receipts', sa.Column('flavour_id', sa.BigInteger(), nullable=True))
    # New values must belong to the receipt's item. Old rows have NULL and
    # remain valid without scanning or rewriting a populated receipt table.
    op.execute("ALTER TABLE inventory_receipts ADD CONSTRAINT fk_receipt_flavour_owner FOREIGN KEY(item_id,flavour_id) REFERENCES item_flavours(item_id,id) NOT VALID")
    op.execute("CREATE UNIQUE INDEX uq_flavour_code_folded ON item_flavours (lower(btrim(code)))")
    op.execute("CREATE UNIQUE INDEX uq_flavour_name_folded ON item_flavours (item_id,lower(btrim(name)))")
    op.execute("""
        CREATE FUNCTION apx_child_item_code_0398() RETURNS trigger LANGUAGE plpgsql AS $body$
        DECLARE folded text;
        BEGIN
            IF TG_TABLE_NAME='items' THEN
                IF TG_OP='UPDATE' AND NEW.item_code IS NOT DISTINCT FROM OLD.item_code THEN RETURN NEW; END IF;
                folded := lower(btrim(NEW.item_code));
            ELSE
                IF TG_OP='UPDATE' AND NEW.item_id <> OLD.item_id THEN
                    RAISE EXCEPTION 'A flavour cannot be moved to another item';
                END IF;
                folded := lower(btrim(NEW.code));
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('hc.item.code.'||folded,398));
            IF TG_TABLE_NAME='items' THEN
                IF NOT EXISTS(SELECT 1 FROM public.item_flavours WHERE lower(btrim(code))=folded)
                THEN RETURN NEW; END IF;
            ELSE
                IF NOT EXISTS(SELECT 1 FROM public.items WHERE lower(btrim(item_code))=folded)
                THEN RETURN NEW; END IF;
            END IF;
            RAISE EXCEPTION 'Item Code already in use' USING ERRCODE='23505', CONSTRAINT='uq_flavour_code';
        END $body$
    """)
    op.execute("CREATE TRIGGER apx_child_code_0398 BEFORE INSERT OR UPDATE OF code,item_id ON item_flavours FOR EACH ROW EXECUTE FUNCTION apx_child_item_code_0398()")
    op.execute("CREATE TRIGGER apx_parent_code_0398 BEFORE INSERT OR UPDATE OF item_code ON items FOR EACH ROW EXECUTE FUNCTION apx_child_item_code_0398()")


def downgrade():
    raise RuntimeError('Roll back application code with receipt identities retained.')
