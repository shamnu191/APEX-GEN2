"""Keep the existing stock guard and consume an exact, single-transaction review."""
from alembic import op
import sqlalchemy as sa

revision = '20261222_0362_units'
down_revision = '20261220_0354_qty'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('item_stock_unit_reviews',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('transaction_id', sa.BigInteger(), nullable=False),
        sa.Column('old_unit', sa.Text()),
        sa.Column('new_unit', sa.Text()),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('evidence', sa.JSON(), nullable=False),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('item_id','transaction_id', name='uq_item_unit_review_once'))
    op.execute("""
    DO $verify$
    BEGIN
      IF NOT EXISTS (
        SELECT FROM pg_proc p JOIN pg_trigger t ON t.tgfoid=p.oid
        WHERE p.oid=to_regprocedure('public.apex_stock_default()')
          AND t.tgrelid='public.items'::regclass AND t.tgname='stock_default'
          AND t.tgenabled IN ('O','A')
          AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')=
            '3a68872997d08ad56895487cde56ecc88b666b1a0d2dc45805a06284db8bb7f1'
      ) THEN
        RAISE EXCEPTION 'The original Healthcare stock unit guard is missing or has changed';
      END IF;
    END
    $verify$;
    CREATE OR REPLACE FUNCTION public.apex_stock_default() RETURNS trigger LANGUAGE plpgsql AS $guard$
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF (NEW.stock_uom IS DISTINCT FROM OLD.stock_uom OR NEW.item_type_id IS DISTINCT FROM OLD.item_type_id)
           AND NEW.id=OLD.id AND (NEW.stock_confirmed OR NOT OLD.stock_confirmed) THEN
          UPDATE public.item_stock_unit_reviews SET applied_at=clock_timestamp()
             WHERE item_id=OLD.id AND transaction_id=txid_current()
               AND actor_id=NEW.updated_by AND length(btrim(reason))>0
               AND old_unit IS NOT DISTINCT FROM OLD.stock_uom
               AND new_unit IS NOT DISTINCT FROM NEW.stock_uom AND applied_at IS NULL
               AND ((NEW.stock_confirmed AND NEW.stock_uom IS NOT NULL AND NEW.stock_uom<>'' AND
                     NEW.stock_uom IS DISTINCT FROM OLD.stock_uom AND evidence->>'decision'='reviewed')
                    OR (NEW.stock_uom IS NOT DISTINCT FROM OLD.stock_uom AND
                        NEW.stock_confirmed=OLD.stock_confirmed AND evidence->>'decision'='preserve'));
          IF FOUND THEN
            RETURN NEW;
          END IF;
        END IF;
        IF OLD.stock_confirmed AND (NEW.stock_uom IS DISTINCT FROM OLD.stock_uom OR NOT NEW.stock_confirmed) THEN
          RAISE EXCEPTION 'Changing an established inventory unit requires a reviewed conversion';
        END IF;
      END IF;
      IF NOT NEW.stock_confirmed THEN
        NEW.stock_uom=CASE WHEN EXISTS(SELECT FROM public.item_types WHERE id=NEW.item_type_id AND raw_material)
                           THEN NULL ELSE 'H87' END;
      END IF;
      RETURN NEW;
    END
    $guard$;
    """)


def downgrade():
    raise RuntimeError('Roll back the web release and retain the unit review evidence.')

