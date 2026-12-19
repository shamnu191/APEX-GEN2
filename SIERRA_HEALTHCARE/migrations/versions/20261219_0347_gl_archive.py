"""Retain the immutable GL lineage when a mistaken ASN is removed in full."""
from alembic import op
import sqlalchemy as sa

revision = '20261219_0347_gl_archive'
down_revision = '20261217_0345_notes'
branch_labels = depends_on = None


def upgrade():
    op.create_table('hc_gl_link_history',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('letter_id', sa.BigInteger(), sa.ForeignKey('healthcare_guarantee_letters.id'), nullable=False),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id'), nullable=False),
        sa.Column('original_asn_id', sa.BigInteger(), nullable=False),
        sa.Column('original_link_id', sa.BigInteger(), nullable=False),
        sa.Column('source_table', sa.String(64), nullable=False),
        sa.Column('original_row_id', sa.BigInteger(), nullable=False),
        sa.Column('original_row', sa.JSON(), nullable=False),
        sa.UniqueConstraint('source_table','original_row_id',name='uq_hc_archived_gl_row'))
    op.create_index('ix_hc_gl_link_history_letter','hc_gl_link_history',['letter_id','id'])
    op.execute("""
CREATE FUNCTION public.hc_archive_asn_link() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  link public.healthcare_guarantee_letter_asns%ROWTYPE;
  event_key bigint;
BEGIN
  IF TG_OP <> 'DELETE' THEN
    RAISE EXCEPTION 'Guarantee Letter linkage is immutable';
  END IF;
  IF TG_TABLE_NAME = 'healthcare_guarantee_letter_asns' THEN
    link := OLD;
  ELSE
    SELECT * INTO STRICT link FROM public.healthcare_guarantee_letter_asns WHERE id=OLD.link_id;
  END IF;
  SELECT id INTO STRICT event_key FROM public.audit_events
    WHERE entity_type='asn_booking' AND entity_id=link.asn_id AND module='asn_booking'
      AND action='asn_deleted' AND actor_id IS NOT NULL AND xmin=pg_current_xact_id()::xid
      AND (metadata->'letters') ? (link.letter_id::text);
  IF EXISTS (SELECT FROM public.operations_bookings WHERE booking_header_id=link.asn_id
        AND (status IS DISTINCT FROM 'CANCELLED' OR delivered_at IS NOT NULL OR
             transfer_out_id IS NOT NULL OR delivered_coverage_qty>0)) THEN
    RAISE EXCEPTION 'The ASN still has outstanding or posted booking lines';
  END IF;
  INSERT INTO public.hc_gl_link_history
    (letter_id,event_id,original_asn_id,original_link_id,source_table,original_row_id,original_row)
    VALUES (link.letter_id,event_key,link.asn_id,link.id,TG_TABLE_NAME,OLD.id,row_to_json(OLD));
  RETURN OLD;
END $$;
CREATE FUNCTION public.hc_require_removed_asn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT FROM public.operations_booking_headers WHERE id=NEW.original_asn_id)
     OR EXISTS (SELECT FROM public.asn_booking_headers WHERE id=NEW.original_asn_id) THEN
    RAISE EXCEPTION 'An archived link requires deletion of the entire mistaken booking';
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER hc_gl_history_immutable BEFORE UPDATE OR DELETE ON public.hc_gl_link_history
 FOR EACH ROW EXECUTE FUNCTION public.hc_gl_protect_snapshot();
CREATE CONSTRAINT TRIGGER hc_gl_verify_deletion AFTER INSERT ON public.hc_gl_link_history
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hc_require_removed_asn();
CREATE OR REPLACE TRIGGER hc_gl_asns_immutable BEFORE UPDATE OR DELETE ON public.healthcare_guarantee_letter_asns
 FOR EACH ROW EXECUTE FUNCTION public.hc_archive_asn_link();
CREATE OR REPLACE TRIGGER hc_gl_asn_allocations_immutable BEFORE UPDATE OR DELETE ON public.healthcare_guarantee_letter_asn_allocations
 FOR EACH ROW EXECUTE FUNCTION public.hc_archive_asn_link();
""")


def downgrade():
    raise RuntimeError('Keep historical evidence when reverting application code.')
