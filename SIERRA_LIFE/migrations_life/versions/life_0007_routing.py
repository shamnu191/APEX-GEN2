"""Factory demand routing uses the explicit local customer-order relationship.

The Healthcare name-based routing triggers remain unchanged in Healthcare.
Native Life purchases must not loop into the intercompany Factory workflow.
"""
from alembic import op
revision='life_0007_routing'
down_revision='life_0006_modules'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("""CREATE OR REPLACE FUNCTION apex_0120_route_po_line() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      NEW.procurement_route := CASE WHEN EXISTS(SELECT 1 FROM life_customer_orders WHERE purchase_order_id=NEW.purchase_order_id)
        THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END;
      RETURN NEW;
    END; $$""")
    for name in ('apex_0120_route_supplier_orders','apex_0120_route_po_supplier'):
        op.execute(f'CREATE OR REPLACE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$')
    op.execute("""CREATE FUNCTION apex_life_customer_order_route() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      UPDATE purchase_order_lines SET procurement_route='LOCAL_FACTORY' WHERE purchase_order_id=NEW.purchase_order_id;
      RETURN NEW;
    END; $$""")
    op.execute('CREATE TRIGGER trg_life_customer_order_route AFTER INSERT ON life_customer_orders FOR EACH ROW EXECUTE FUNCTION apex_life_customer_order_route()')
    # Classify already installed Life records by their actual ownership, never by
    # display name. No quantities, source records, or history are modified.
    op.execute("""UPDATE purchase_order_lines l SET procurement_route=CASE WHEN EXISTS
      (SELECT 1 FROM life_customer_orders c WHERE c.purchase_order_id=l.purchase_order_id)
      THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END WHERE l.procurement_route IS DISTINCT FROM
      CASE WHEN EXISTS(SELECT 1 FROM life_customer_orders c WHERE c.purchase_order_id=l.purchase_order_id)
      THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END""")


def downgrade():
    raise RuntimeError('Life ownership routing is forward-only; use a reviewed restore plan.')
