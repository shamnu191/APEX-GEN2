"""Permanent factory item references. Child routing remains independent."""
from alembic import op
import sqlalchemy as sa

revision = "life_0040_item_line_refs"
down_revision = "life_0039_qa_approval"
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.add_column("flow_work", sa.Column("item_root_line_id", sa.BigInteger(),
        sa.ForeignKey("purchase_order_lines.id", name="fk_flow_item_root_line")))
    op.add_column("flow_work", sa.Column("item_sequence", sa.BigInteger()))
    op.add_column("flow_work", sa.Column("item_line_reference", sa.String(160)))
    op.add_column("flow_work", sa.Column("reference_pending", sa.Boolean(), nullable=False, server_default=sa.false()))
    # A split schedule records its original Work, including a self-link for the
    # retained first line. Walk only non-self edges to the actual source root.
    op.execute("""
    WITH RECURSIVE edges AS (
        SELECT DISTINCT ON (s.work_id) s.work_id, s.source_work_id
        FROM flow_schedule_line s JOIN flow_work w ON w.id=s.work_id
        JOIN flow_work parent ON parent.id=s.source_work_id AND parent.po_id=w.po_id
        WHERE s.work_id<>s.source_work_id ORDER BY s.work_id,s.id
    ), roots AS (
        SELECT w.id,w.po_id,w.po_line_id,
          row_number() OVER (PARTITION BY w.po_id ORDER BY pl.added_version,
             CASE WHEN pl.line_number ~ '^[0-9]+$' THEN pl.line_number::numeric END,
             pl.line_number, coalesce(sl.source_line_id,w.po_line_id), w.id) AS seq
        FROM flow_work w JOIN purchase_order_lines pl ON pl.id=w.po_line_id AND pl.purchase_order_id=w.po_id
        LEFT JOIN flow_source_line sl ON sl.po_line_id=w.po_line_id
        WHERE NOT EXISTS(SELECT 1 FROM edges WHERE work_id=w.id)
    ), tree AS (
        SELECT * FROM roots UNION ALL
        SELECT e.work_id,t.po_id,t.po_line_id,t.seq FROM tree t JOIN edges e ON e.source_work_id=t.id
    )
    UPDATE flow_work w SET item_root_line_id=t.po_line_id,item_sequence=t.seq,
        item_line_reference=p.po_ref||'-'||t.seq::text, reference_pending=true
    FROM tree t JOIN purchase_orders p ON p.id=t.po_id WHERE w.id=t.id
    """)
    for name in ('item_root_line_id','item_sequence','item_line_reference'):
        op.alter_column("flow_work", name, nullable=False)
    op.create_check_constraint('ck_flow_item_sequence','flow_work','item_sequence > 0')
    op.create_index('uq_flow_item_sequence','flow_work',['po_id','item_sequence'],unique=True,
                    postgresql_where=sa.text('po_line_id=item_root_line_id'))
    op.create_index('ix_flow_item_reference','flow_work',['item_line_reference'])
    op.create_index('ix_flow_reference_pending','flow_work',['po_id'],postgresql_where=sa.text('reference_pending'))
    op.execute("""
    CREATE FUNCTION apex_check_item_reference_0324() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' AND (NEW.po_id,NEW.po_line_id,NEW.item_root_line_id,NEW.item_sequence,NEW.item_line_reference)
        IS DISTINCT FROM (OLD.po_id,OLD.po_line_id,OLD.item_root_line_id,OLD.item_sequence,OLD.item_line_reference)
      THEN RAISE EXCEPTION 'An assigned Life item reference is permanent'; END IF;
      IF TG_OP='INSERT' THEN
        IF NOT EXISTS (SELECT 1 FROM purchase_orders p JOIN purchase_order_lines l ON l.purchase_order_id=p.id
             WHERE p.id=NEW.po_id AND l.id=NEW.po_line_id AND NEW.item_line_reference=p.po_ref||'-'||NEW.item_sequence::text)
          OR (NEW.po_line_id<>NEW.item_root_line_id AND NOT EXISTS
              (SELECT 1 FROM flow_work w WHERE w.po_id=NEW.po_id AND w.po_line_id=NEW.item_root_line_id
                 AND w.item_root_line_id=w.po_line_id AND w.item_sequence=NEW.item_sequence
                 AND w.item_id=NEW.item_id AND w.item_line_reference=NEW.item_line_reference))
        THEN RAISE EXCEPTION 'Invalid Life item reference lineage'; END IF;
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER protect_flow_item_reference BEFORE INSERT OR UPDATE OF
        po_id,po_line_id,item_root_line_id,item_sequence,item_line_reference ON flow_work
        FOR EACH ROW EXECUTE FUNCTION apex_check_item_reference_0324()""")


def downgrade():
    raise RuntimeError("Permanent Life references require a forward upgrade.")
