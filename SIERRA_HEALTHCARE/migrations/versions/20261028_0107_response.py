"""Separate explicit supplier answers from unsubmitted placeholder rows.

Revision ID: 20261028_0107_response
Revises: 20261028_0106_confirm
Only additive fields and explicitly expanded checks. All existing business
columns and append-only confirmation history remain unchanged. A zero quantity
is answered unless the known 0106 writer's exact placeholder evidence is present.
"""
from alembic import op
import sqlalchemy as sa
revision="20261028_0107_response"
down_revision="20261028_0106_confirm"
branch_labels=None
depends_on=None
ADDITIONS={
 "supplier_response_lines":{"response_recorded":"BOOLEAN"},
 "supplier_confirmation_events":{"response_mode":"VARCHAR(24)"},
 "supplier_confirmation_event_lines":{"shortfall_qty":"BIGINT"},
}
NEW_TABLES=()
CHECKS={
 "purchase_orders":{"ck_purchase_orders_status":"status IN ('DRAFT','EMAIL_FAILED','OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED','SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','SUPPLIER_SHORTFALL','CANCELLATION_REQUESTED','PARTIALLY_CANCELLED','CANCELLED','PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')"},
 "supplier_responses":{"ck_supplier_responses_status":"status IN ('CONFIRMED','PARTIALLY_CONFIRMED','NOT_CONFIRMED','SHORTFALL')"},
 "supplier_confirmation_events":{"ck_supplier_confirmation_status":"status IN ('CONFIRMED','PARTIALLY_CONFIRMED','SHORTFALL')"},
 "supplier_confirmation_event_lines":{
   "ck_supplier_confirmation_increment":"added_qty >= 0 AND previous_qty >= 0 AND current_qty = previous_qty + added_qty",
   "ck_supplier_confirmation_waiting":"ordered_qty >= current_qty AND waiting_qty >= 0 AND shortfall_qty >= 0 AND waiting_qty + shortfall_qty = ordered_qty - current_qty",
 },
}
BACKFILL_SQL="""
WITH events AS (
 SELECT supplier_response_id,min(created_at) AS first_event,max(created_at) AS last_event
 FROM public.supplier_confirmation_events GROUP BY supplier_response_id
)
UPDATE public.supplier_response_lines AS line
SET response_recorded = false
FROM public.supplier_responses AS response, events
WHERE line.supplier_response_id=response.id AND events.supplier_response_id=response.id
  AND line.approved_qty=0
  AND line.created_at >= events.first_event
  AND response.updated_at=events.last_event
  AND line.updated_at=events.last_event
  AND NOT EXISTS (
    SELECT 1 FROM public.supplier_confirmation_event_lines AS event_line
    JOIN public.supplier_confirmation_events AS event ON event.id=event_line.event_id
    WHERE event.supplier_response_id=response.id
      AND event_line.purchase_order_line_id=line.purchase_order_line_id
  )
"""

def precheck(connection,*,applied=False):
 if connection.dialect.name!='postgresql':return ['0107 requires PostgreSQL.']
 inspector=sa.inspect(connection);tables=set(inspector.get_table_names(schema='public'));problems=[]
 required=set(ADDITIONS)|set(CHECKS)|{'purchase_order_lines'}
 if required-tables:return ['0107 prerequisite tables missing: '+', '.join(sorted(required-tables))]
 for table in required:
  columns={c['name']:c for c in inspector.get_columns(table,schema='public')}
  if not isinstance(columns.get('id',{}).get('type'),sa.BigInteger):problems.append('Canonical BIGINT key missing: '+table+'.id')
 for table,fields in ADDITIONS.items():
  columns={c['name']:c for c in inspector.get_columns(table,schema='public')}
  for name,kind in fields.items():
   col=columns.get(name)
   if not applied:
    if col:problems.append('0107 column already exists before revision: '+table+'.'+name+'; audit instead of stamping.')
   elif col is None:problems.append('Missing 0107 column: '+table+'.'+name)
   elif col['nullable']:problems.append('Required NOT NULL missing: '+table+'.'+name)
   elif kind=='BOOLEAN' and not isinstance(col['type'],sa.Boolean):problems.append('Wrong Boolean type: '+table+'.'+name)
   elif kind=='BIGINT' and not isinstance(col['type'],sa.BigInteger):problems.append('Wrong BIGINT type: '+table+'.'+name)
   elif kind.startswith('VARCHAR') and (not isinstance(col['type'],sa.String) or col['type'].length!=24):problems.append('Wrong response mode type.')
 for table,checks in CHECKS.items():
  actual={c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
  for name in checks:
   if name not in actual:problems.append('Missing required constraint: '+table+'.'+name)
   elif applied:
    sql=actual[name].lower()
    if name.endswith('_status') and 'shortfall' not in sql:problems.append('Shortfall status not accepted by '+name)
    if name=='ck_supplier_confirmation_waiting' and 'shortfall_qty' not in sql:problems.append('Missing separate shortfall constraint.')
    if name=='ck_supplier_confirmation_increment' and not __import__('re').search(r'added_qty\s*>=\s*0',sql):problems.append('Explicit zero response is not accepted by the event constraint.')
 if applied:
  bad=connection.execute(sa.text("SELECT count(*) FROM public.supplier_response_lines WHERE NOT response_recorded AND approved_qty<>0")).scalar_one()
  if bad:problems.append('Unanswered rows unexpectedly contain confirmed quantities.')
  bad=connection.execute(sa.text("SELECT count(*) FROM public.supplier_confirmation_events WHERE response_mode NOT IN ('INCREMENTAL_LEGACY','LINE_RESPONSE')")).scalar_one()
  if bad:problems.append('Unrecognized confirmation history mode.')
 return problems

def upgrade():
 conn=op.get_bind()
 if not op.get_context().as_sql:
  conn.execute(sa.text("SET LOCAL lock_timeout='15s'"));conn.execute(sa.text("SET LOCAL statement_timeout='180s'"))
  conn.execute(sa.text('SELECT pg_advisory_xact_lock(7041028,107)'))
  problems=precheck(conn)
  if problems:raise RuntimeError('0107 precheck failed: '+' '.join(problems))
 op.add_column('supplier_response_lines',sa.Column('response_recorded',sa.Boolean(),nullable=False,server_default=sa.true()))
 op.add_column('supplier_confirmation_events',sa.Column('response_mode',sa.String(24),nullable=False,server_default='INCREMENTAL_LEGACY'))
 op.add_column('supplier_confirmation_event_lines',sa.Column('shortfall_qty',sa.BigInteger(),nullable=False,server_default='0'))
 op.execute(sa.text(BACKFILL_SQL))
 # New explicit responses use the current semantics; historic event rows retain
 # their actual incremental meaning and original waiting snapshots.
 op.alter_column('supplier_confirmation_events','response_mode',server_default='LINE_RESPONSE')
 for table,checks in CHECKS.items():
  for name,expression in checks.items():
   op.drop_constraint(name,table,type_='check');op.create_check_constraint(name,table,expression)
 if not op.get_context().as_sql:
  problems=precheck(conn,applied=True)
  if problems:raise RuntimeError('0107 postcheck failed: '+' '.join(problems))

def downgrade():
 raise RuntimeError('No automatic destructive downgrade. Restore a verified backup with its matching source.')
