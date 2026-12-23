"""Keep historical ASN evidence independent and authorize only audited whole GL removal."""
from alembic import op
import sqlalchemy as sa

revision = '20261223_0367_gl_delete'
down_revision = '20261222_0362_units'
branch_labels = depends_on = None


def upgrade():
    # Original immutable letter identities survive a deletion or prior ASN removal.
    op.create_table('hc_gl_record_keys',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column('reference', sa.String(48), nullable=False),
        sa.Column('deleted_event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id'), nullable=True))
    op.execute("""
INSERT INTO public.hc_gl_record_keys(id,reference)
  SELECT DISTINCT l.id,l.reference FROM public.hc_gl_link_history h
  JOIN public.healthcare_guarantee_letters l ON l.id=h.letter_id;
ALTER TABLE public.hc_gl_link_history ADD CONSTRAINT hc_gl_history_key_fk
  FOREIGN KEY (letter_id) REFERENCES public.hc_gl_record_keys(id);
DO $body$
DECLARE old_fk name;
BEGIN
  SELECT conname INTO STRICT old_fk FROM pg_constraint
    WHERE conrelid='public.hc_gl_link_history'::regclass AND contype='f'
      AND confrelid='public.healthcare_guarantee_letters'::regclass;
  EXECUTE format('ALTER TABLE public.hc_gl_link_history DROP CONSTRAINT %I',old_fk);
END $body$;

CREATE FUNCTION public.hc_gl_deleting(parent_id bigint) RETURNS boolean LANGUAGE sql AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.hc_gl_record_keys k
    JOIN public.audit_events e ON e.id=k.deleted_event_id
    JOIN public.healthcare_workflow_actions a ON a.id=(e.metadata->>'request_id')::bigint
    WHERE k.id=parent_id AND e.entity_id=k.id AND e.reference=k.reference
      AND e.module='guarantee_letters' AND e.entity_type='guarantee_letter'
      AND e.action='gl_deleted' AND e.actor_id=a.actor_id AND a.kind='gl_delete'
      AND a.xmin=pg_current_xact_id()::xid AND e.xmin=pg_current_xact_id()::xid
      AND k.xmin=pg_current_xact_id()::xid)
$$;

CREATE FUNCTION public.hc_check_gl_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Original GL identities cannot be removed'; END IF;
  IF TG_OP='UPDATE' AND (NEW.id<>OLD.id OR NEW.reference<>OLD.reference
      OR OLD.deleted_event_id IS NOT NULL OR NEW.deleted_event_id IS NULL) THEN
    RAISE EXCEPTION 'Original GL identities cannot be changed';
  END IF;
  IF NEW.deleted_event_id IS NOT NULL AND
     (NOT public.hc_gl_deleting(NEW.id) OR EXISTS(SELECT FROM public.healthcare_guarantee_letters WHERE id=NEW.id)) THEN
    RAISE EXCEPTION 'A GL deletion must be audited and complete';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER hc_gl_record_verified AFTER INSERT OR UPDATE OR DELETE ON public.hc_gl_record_keys
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hc_check_gl_record();

CREATE OR REPLACE FUNCTION public.hc_gl_protect_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE parent_id bigint;
    BEGIN
      IF TG_OP='DELETE' THEN
        IF TG_TABLE_NAME='healthcare_guarantee_letters' THEN parent_id := OLD.id;
        ELSIF TG_TABLE_NAME='healthcare_guarantee_letter_lines' THEN parent_id := OLD.letter_id;
        ELSIF TG_TABLE_NAME='healthcare_guarantee_letter_stock' THEN
          SELECT letter_id INTO STRICT parent_id FROM public.healthcare_guarantee_letter_lines WHERE id=OLD.letter_line_id;
        END IF;
        IF parent_id IS NOT NULL AND public.hc_gl_deleting(parent_id) THEN RETURN OLD; END IF;
      END IF;
      IF TG_TABLE_NAME = 'healthcare_guarantee_letters' AND TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW) - ARRAY['document_status','proforma_number','voided_by','voided_at','void_reason'])
          IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['document_status','proforma_number','voided_by','voided_at','void_reason']) THEN
          RAISE EXCEPTION 'Issued GL document details are immutable';
        END IF;
        IF OLD.document_status = 'Void' AND NEW IS DISTINCT FROM OLD THEN
          RAISE EXCEPTION 'A void GL is historical and immutable';
        END IF;
        IF NEW.document_status='Void' AND (NEW.voided_by IS NULL OR NEW.voided_at IS NULL OR length(btrim(coalesce(NEW.void_reason,'')))=0) THEN
          RAISE EXCEPTION 'GL void requires actor, timestamp and audit reason';
        END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'GL document and linkage history cannot be rewritten or deleted';
    END $$;

CREATE OR REPLACE FUNCTION public.hc_archive_asn_link() RETURNS trigger LANGUAGE plpgsql AS $$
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
  IF public.hc_gl_deleting(link.letter_id) THEN
    RETURN OLD;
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
  INSERT INTO public.hc_gl_record_keys(id,reference)
    SELECT id,reference FROM public.healthcare_guarantee_letters WHERE id=link.letter_id
    ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.hc_gl_link_history
    (letter_id,event_id,original_asn_id,original_link_id,source_table,original_row_id,original_row)
    VALUES (link.letter_id,event_key,link.asn_id,link.id,TG_TABLE_NAME,OLD.id,row_to_json(OLD));
  RETURN OLD;
END $$;
""")


def downgrade():
    raise RuntimeError('Retain GL audit history when rolling application code back.')
