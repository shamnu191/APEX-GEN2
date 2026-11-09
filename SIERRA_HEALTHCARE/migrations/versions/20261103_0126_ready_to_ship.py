"""Normalized Ready staging, source allocation history and narrow permissions.

Forward-only. Existing readiness events, canonical PO/confirmation/dispatch/
receipt records and permissions are retained. Outstanding legacy staging is
copied once with durable source identity; runtime validity remains canonical.
"""
from alembic import op
import sqlalchemy as sa
import re

revision = '20261103_0126_ready'
down_revision = '20261103_0125_personal'
branch_labels = None
depends_on = None
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = {}
EXISTING_UNIQUE = {}
EXISTING_CHECKS = {}
PREVIOUS_CHECKS = {}
REPLACED_CHECKS = {}

# Frozen schema contract is inserted below by the build script, not imported
# from application models at migration time.
NEW_TABLE_CONTRACT = {'ready_to_ship': {'columns': {'id': ('BIGINT', False),
                               'ready_ref': ('VARCHAR(64)', False),
                               'purchase_order_id': ('BIGINT', False),
                               'supplier_id': ('BIGINT', False),
                               'created_by_user_id': ('BIGINT', False),
                               'request_key': ('VARCHAR(80)', False),
                               'payload_sha256': ('VARCHAR(64)', False),
                               'remarks': ('TEXT', True),
                               'legacy_purchase_order_id': ('BIGINT', True),
                               'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                   'foreign_keys': [(('purchase_order_id',), 'purchase_orders', ('id',), 'RESTRICT'),
                                    (('legacy_purchase_order_id',), 'purchase_orders', ('id',), 'RESTRICT'),
                                    (('created_by_user_id',), 'users', ('id',), 'RESTRICT'),
                                    (('supplier_id',), 'suppliers', ('id',), 'RESTRICT')],
                   'unique': {'uq_ready_to_ship_ref': ('ready_ref',),
                              'uq_ready_to_ship_legacy_po': ('legacy_purchase_order_id',),
                              'uq_ready_to_ship_request': ('request_key',)},
                   'checks': {},
                   'indexes': {'ix_ready_to_ship_po_created': (('purchase_order_id', 'created_at', 'id'), False, None),
                               'ix_ready_to_ship_supplier_created': (('supplier_id', 'created_at', 'id'), False, None),
                               'ix_ready_to_ship_actor': (('created_by_user_id',), False, None),
                               'ix_ready_to_ship_created': (('created_at', 'id'), False, None)}},
 'ready_to_ship_lines': {'columns': {'id': ('BIGINT', False),
                                     'ready_id': ('BIGINT', False),
                                     'purchase_order_line_id': ('BIGINT', False),
                                     'item_id': ('BIGINT', False),
                                     'staged_qty': ('BIGINT', False),
                                     'legacy_ready_event_id': ('BIGINT', True),
                                     'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                         'foreign_keys': [(('item_id',), 'items', ('id',), 'RESTRICT'),
                                          (('purchase_order_line_id',), 'purchase_order_lines', ('id',), 'RESTRICT'),
                                          (('legacy_ready_event_id',),
                                           'purchase_order_ready_events',
                                           ('id',),
                                           'RESTRICT'),
                                          (('ready_id',), 'ready_to_ship', ('id',), 'RESTRICT')],
                         'unique': {'uq_ready_lines_legacy_event': ('legacy_ready_event_id',),
                                    'uq_ready_lines_parent_po_line': ('ready_id', 'purchase_order_line_id')},
                         'checks': {'ck_ready_lines_staged_positive': 'staged_qty > 0'},
                         'indexes': {'ix_ready_lines_item': (('item_id', 'id'), False, None),
                                     'ix_ready_lines_po_line': (('purchase_order_line_id', 'id'), False, None)}},
 'ready_to_ship_releases': {'columns': {'id': ('BIGINT', False),
                                        'ready_line_id': ('BIGINT', False),
                                        'released_qty': ('BIGINT', False),
                                        'actor_id': ('BIGINT', False),
                                        'request_key': ('VARCHAR(80)', False),
                                        'payload_sha256': ('VARCHAR(64)', False),
                                        'remarks': ('TEXT', False),
                                        'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                            'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                             (('ready_line_id',), 'ready_to_ship_lines', ('id',), 'RESTRICT')],
                            'unique': {'uq_ready_release_request_line': ('request_key', 'ready_line_id')},
                            'checks': {'ck_ready_release_positive': 'released_qty > 0'},
                            'indexes': {'ix_ready_release_line_created': (('ready_line_id', 'created_at', 'id'),
                                                                          False,
                                                                          None),
                                        'ix_ready_release_actor': (('actor_id',), False, None)}},
 'ready_dispatch_batches': {'columns': {'id': ('BIGINT', False),
                                        'batch_ref': ('VARCHAR(64)', False),
                                        'actor_id': ('BIGINT', False),
                                        'supplier_id': ('BIGINT', False),
                                        'workflow': ('VARCHAR(16)', False),
                                        'request_key': ('VARCHAR(80)', False),
                                        'payload_sha256': ('VARCHAR(64)', False),
                                        'remarks': ('TEXT', True),
                                        'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                            'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                             (('supplier_id',), 'suppliers', ('id',), 'RESTRICT')],
                            'unique': {'uq_ready_dispatch_batch_request': ('request_key',),
                                       'uq_ready_dispatch_batch_ref': ('batch_ref',)},
                            'checks': {'ck_ready_dispatch_workflow': "workflow IN ('LOCAL','INTERNATIONAL')"},
                            'indexes': {'ix_ready_dispatch_batch_actor': (('actor_id', 'created_at', 'id'),
                                                                          False,
                                                                          None),
                                        'ix_ready_dispatch_batch_supplier': (('supplier_id', 'created_at', 'id'),
                                                                             False,
                                                                             None)}},
 'ready_dispatch_allocations': {'columns': {'id': ('BIGINT', False),
                                            'batch_id': ('BIGINT', False),
                                            'ready_line_id': ('BIGINT', False),
                                            'dispatch_line_id': ('BIGINT', False),
                                            'quantity': ('BIGINT', False),
                                            'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                'foreign_keys': [(('ready_line_id',), 'ready_to_ship_lines', ('id',), 'RESTRICT'),
                                                 (('dispatch_line_id',),
                                                  'purchase_order_dispatch_lines',
                                                  ('id',),
                                                  'RESTRICT'),
                                                 (('batch_id',), 'ready_dispatch_batches', ('id',), 'RESTRICT')],
                                'unique': {'uq_ready_dispatch_batch_source': ('batch_id', 'ready_line_id')},
                                'checks': {'ck_ready_dispatch_allocation_positive': 'quantity > 0'},
                                'indexes': {'ix_ready_dispatch_source': (('ready_line_id', 'id'), False, None),
                                            'ix_ready_dispatch_canonical_line': (('dispatch_line_id', 'id'),
                                                                                 False,
                                                                                 None)}}}
NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)

PERMISSION_KEYS = ('procurement_ready_to_ship', 'procurement_ready_stage',
    'procurement_ready_release', 'procurement_ready_dispatch',
    'procurement_ready_multi_dispatch', 'procurement_ready_history')

PERMISSION_SELECT = """
WITH old_permissions AS (
 SELECT user_id,
 bool_or(permission_key='procurement_open_orders' AND (can_view OR can_edit)) AS procurement_view,
 bool_or(permission_key='procurement_open_orders' AND can_edit) AS procurement_edit,
 bool_or(permission_key='factory_confirmed_orders' AND (can_view OR can_edit)) AS factory_view,
 bool_or(permission_key='factory_confirmed_orders' AND can_edit) AS factory_edit
 FROM user_module_permissions
 WHERE permission_key IN ('procurement_open_orders','factory_confirmed_orders') GROUP BY user_id
), expected AS (
 SELECT p.user_id,k.permission_key,TRUE AS can_view,
 CASE WHEN k.permission_key IN ('procurement_ready_to_ship','procurement_ready_history') THEN FALSE
 WHEN k.permission_key IN ('procurement_ready_stage','procurement_ready_release') THEN p.procurement_edit
 ELSE p.procurement_edit OR p.factory_edit END AS can_edit
 FROM old_permissions p CROSS JOIN (VALUES
 ('procurement_ready_to_ship'),('procurement_ready_stage'),('procurement_ready_release'),
 ('procurement_ready_dispatch'),('procurement_ready_multi_dispatch'),('procurement_ready_history')) k(permission_key)
 WHERE CASE WHEN k.permission_key IN ('procurement_ready_to_ship','procurement_ready_history')
 THEN p.procurement_view OR p.factory_view
 WHEN k.permission_key IN ('procurement_ready_stage','procurement_ready_release') THEN p.procurement_edit
 ELSE p.procurement_edit OR p.factory_edit END
) SELECT user_id,permission_key,can_view,can_edit FROM expected
"""

LEGACY_SELECT = """
WITH totals AS (
 SELECT purchase_order_line_id AS line_id,SUM(ready_qty_delta) AS total,
 MIN(created_at) AS cutover_at,MIN(id) AS source_event_id
 FROM purchase_order_ready_events GROUP BY purchase_order_line_id
), consumed AS (
 SELECT dl.purchase_order_line_id AS line_id,SUM(dl.dispatched_qty) AS qty
 FROM purchase_order_dispatch_lines dl JOIN purchase_order_dispatches d ON d.id=dl.dispatch_id
 JOIN totals t ON t.line_id=dl.purchase_order_line_id
 WHERE d.is_active AND dl.created_at>=t.cutover_at GROUP BY dl.purchase_order_line_id
)
SELECT pl.id AS line_id,pl.purchase_order_id AS po_id,pl.item_id,p.supplier_id,
 t.source_event_id,e.created_by_user_id AS actor_id,t.cutover_at,
 GREATEST(t.total-COALESCE(c.qty,0),0)::BIGINT AS outstanding
 FROM totals t JOIN purchase_order_lines pl ON pl.id=t.line_id
 JOIN purchase_orders p ON p.id=pl.purchase_order_id
 JOIN purchase_order_ready_events e ON e.id=t.source_event_id
 LEFT JOIN consumed c ON c.line_id=pl.id
 WHERE t.total-COALESCE(c.qty,0)>0
"""


def permission_backfill_problems(connection):
    """Exact migration-only append mapping; call immediately after upgrade."""
    actual = "SELECT user_id,permission_key,can_view,can_edit FROM user_module_permissions WHERE permission_key IN (" + ','.join("'"+key+"'" for key in PERMISSION_KEYS) + ')'
    mismatch = connection.execute(sa.text('WITH expected AS ('+PERMISSION_SELECT+'),actual AS ('+actual+') SELECT EXISTS((SELECT * FROM expected EXCEPT SELECT * FROM actual) UNION ALL (SELECT * FROM actual EXCEPT SELECT * FROM expected))')).scalar_one()
    return ['126 Ready permission append differs from the authorized legacy mapping.'] if mismatch else []


def legacy_backfill_problems(connection):
    expected = LEGACY_SELECT
    mismatch = connection.execute(sa.text("""WITH expected AS ("""+expected+"""),actual AS (
      SELECT l.purchase_order_line_id AS line_id,h.purchase_order_id AS po_id,l.item_id,h.supplier_id,
      l.legacy_ready_event_id AS source_event_id,l.staged_qty AS outstanding
      FROM ready_to_ship_lines l JOIN ready_to_ship h ON h.id=l.ready_id
      WHERE h.legacy_purchase_order_id IS NOT NULL OR l.legacy_ready_event_id IS NOT NULL)
      SELECT EXISTS((SELECT line_id,po_id,item_id,supplier_id,source_event_id,outstanding FROM expected EXCEPT SELECT * FROM actual)
      UNION ALL (SELECT * FROM actual EXCEPT SELECT line_id,po_id,item_id,supplier_id,source_event_id,outstanding FROM expected))""")).scalar_one()
    bad_headers = connection.execute(sa.text("""SELECT EXISTS(SELECT 1 FROM ready_to_ship h WHERE
      h.legacy_purchase_order_id IS NULL OR h.legacy_purchase_order_id<>h.purchase_order_id
      OR h.ready_ref<>'RTS-LEGACY-'||h.purchase_order_id::TEXT
      OR h.request_key<>'legacy-ready-0126-'||h.purchase_order_id::TEXT
      OR NOT EXISTS(SELECT 1 FROM ready_to_ship_lines l WHERE l.ready_id=h.id))""")).scalar_one()
    extra = any(connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM '+table+')')).scalar_one()
        for table in ('ready_to_ship_releases','ready_dispatch_batches','ready_dispatch_allocations'))
    return (['126 outstanding legacy Ready balance/source copy is not exact.'] if mismatch or bad_headers else []) + (['126 migration invented a release or Dispatch.'] if extra else [])


def _normalized_check(expression):
    value = str(expression).lower().replace('"', '')
    value = re.sub(r'::(?:character varying|text|bigint|integer|boolean)(?:\[\])?', '', value)
    value = re.sub(r'=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)', r' in (\1)', value)
    return re.sub(r'[\s()]', '', value)


def precheck(connection, *, applied=False, verify_backfill=False, verify_empty=False):
    if connection.dialect.name != 'postgresql': return ['126 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    problems = []
    for table in ('users','suppliers','items','purchase_orders','purchase_order_lines','purchase_order_dispatch_lines','purchase_order_ready_events'):
        if table not in tables:
            problems.append('126 canonical table missing: '+table); continue
        columns = {c['name']:c for c in inspector.get_columns(table,schema='public')}
        if not isinstance(columns.get('id',{}).get('type'),sa.BigInteger): problems.append('126 requires canonical BIGINT identity: '+table)
    if problems: return problems
    if not applied:
        if connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM user_module_permissions WHERE permission_key IN ('+','.join("'"+key+"'" for key in PERMISSION_KEYS)+'))')).scalar_one():
            problems.append('Future126 Ready permissions exist under an earlier revision.')
    for table,spec in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables: problems.append('Future126 Ready table exists under an earlier revision: '+table)
            continue
        if table not in tables:
            problems.append('126 Ready table missing: '+table); continue
        columns = {column['name']:column for column in inspector.get_columns(table,schema='public')}
        for name,(kind,nullable) in spec['columns'].items():
            column = columns.get(name)
            good = column is not None and (isinstance(column['type'],sa.DateTime) and column['type'].timezone if kind=='TIMESTAMP WITH TIME ZONE' else str(column['type']).upper()==kind)
            if not good or bool(column['nullable'])!=nullable: problems.append('126 field missing/wrong: '+table+'.'+name)
        if inspector.get_pk_constraint(table,schema='public').get('constrained_columns')!=['id'] or not columns.get('id',{}).get('identity'):
            problems.append('126 BIGINT identity primary key missing: '+table)
        fks = inspector.get_foreign_keys(table,schema='public')
        for fields,target,target_fields,ondelete in spec['foreign_keys']:
            if not any(tuple(x['constrained_columns'])==fields and x['referred_table']==target and tuple(x['referred_columns'])==target_fields and x.get('options',{}).get('ondelete')==ondelete for x in fks):
                problems.append('126 canonical relationship missing/wrong: '+table)
        unique = {x['name']:tuple(x['column_names']) for x in inspector.get_unique_constraints(table,schema='public')}
        for name,fields in spec['unique'].items():
            if unique.get(name)!=fields: problems.append('126 unique identity missing/wrong: '+table+'.'+name)
        checks = {x['name']:x['sqltext'] for x in inspector.get_check_constraints(table,schema='public')}
        for name,expression in spec['checks'].items():
            if _normalized_check(checks.get(name,''))!=_normalized_check(expression): problems.append('126 check missing/wrong: '+table+'.'+name)
        indexes = {x['name']:x for x in inspector.get_indexes(table,schema='public')}
        for name,(fields,is_unique,predicate) in spec['indexes'].items():
            actual=indexes.get(name)
            if actual is None or tuple(actual['column_names'])!=fields or bool(actual['unique'])!=is_unique: problems.append('126 index missing/wrong: '+table+'.'+name)
    if applied and not problems:
        problems.extend(_trigger_problems(connection))
        if verify_backfill:
            problems.extend(permission_backfill_problems(connection)); problems.extend(legacy_backfill_problems(connection))
    return problems


LINEAGE_FUNCTION = """
DECLARE source RECORD; used NUMERIC; actual RECORD; batch RECORD;
BEGIN
 IF TG_TABLE_NAME='ready_to_ship' THEN
  IF NOT EXISTS(SELECT 1 FROM purchase_orders p WHERE p.id=NEW.purchase_order_id AND p.supplier_id=NEW.supplier_id)
    OR (NEW.legacy_purchase_order_id IS NOT NULL AND NEW.legacy_purchase_order_id<>NEW.purchase_order_id) THEN
   RAISE EXCEPTION 'Ready header must retain its canonical PO and Supplier' USING ERRCODE='23514'; END IF;
 ELSIF TG_TABLE_NAME='ready_to_ship_lines' THEN
  IF NOT EXISTS(SELECT 1 FROM ready_to_ship h JOIN purchase_order_lines l ON l.purchase_order_id=h.purchase_order_id
      WHERE h.id=NEW.ready_id AND l.id=NEW.purchase_order_line_id AND l.item_id=NEW.item_id)
    OR (NEW.legacy_ready_event_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM purchase_order_ready_events e WHERE e.id=NEW.legacy_ready_event_id AND e.purchase_order_line_id=NEW.purchase_order_line_id)) THEN
   RAISE EXCEPTION 'Ready line must retain canonical PO line, Item and legacy source' USING ERRCODE='23514'; END IF;
 ELSIF TG_TABLE_NAME IN ('ready_to_ship_releases','ready_dispatch_allocations') THEN
  SELECT l.*,h.purchase_order_id,h.supplier_id INTO source FROM ready_to_ship_lines l JOIN ready_to_ship h ON h.id=l.ready_id WHERE l.id=NEW.ready_line_id FOR UPDATE OF l;
  IF NOT FOUND THEN RAISE EXCEPTION 'Ready source line is missing' USING ERRCODE='23514'; END IF;
  SELECT COALESCE((SELECT SUM(r.released_qty) FROM ready_to_ship_releases r WHERE r.ready_line_id=source.id),0)
    +COALESCE((SELECT SUM(a.quantity) FROM ready_dispatch_allocations a JOIN purchase_order_dispatch_lines dl ON dl.id=a.dispatch_line_id JOIN purchase_order_dispatches d ON d.id=dl.dispatch_id WHERE a.ready_line_id=source.id AND d.is_active),0) INTO used;
  IF TG_TABLE_NAME='ready_to_ship_releases' THEN
   IF NEW.released_qty>source.staged_qty-used THEN RAISE EXCEPTION 'Cannot release dispatched or already released staging' USING ERRCODE='23514'; END IF;
  ELSE
   SELECT dl.*,d.is_active,d.transport_mode,p.supplier_id INTO actual FROM purchase_order_dispatch_lines dl JOIN purchase_order_dispatches d ON d.id=dl.dispatch_id JOIN purchase_orders p ON p.id=dl.purchase_order_id WHERE dl.id=NEW.dispatch_line_id FOR UPDATE OF dl;
   SELECT * INTO batch FROM ready_dispatch_batches WHERE id=NEW.batch_id;
   IF actual.id IS NULL OR NOT actual.is_active OR batch.id IS NULL OR actual.purchase_order_id<>source.purchase_order_id OR actual.purchase_order_line_id<>source.purchase_order_line_id OR actual.item_id<>source.item_id OR actual.supplier_id<>source.supplier_id OR batch.supplier_id<>source.supplier_id OR (batch.workflow='LOCAL')<>(actual.transport_mode='LOCAL') THEN
    RAISE EXCEPTION 'Ready Dispatch allocation has incompatible canonical lineage' USING ERRCODE='23514'; END IF;
   IF NEW.quantity>source.staged_qty-used OR NEW.quantity+COALESCE((SELECT SUM(a.quantity) FROM ready_dispatch_allocations a WHERE a.dispatch_line_id=NEW.dispatch_line_id),0)>actual.dispatched_qty THEN
    RAISE EXCEPTION 'Ready Dispatch allocation exceeds the source or canonical Dispatch quantity' USING ERRCODE='23514'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END
"""
IMMUTABLE_FUNCTION = """
BEGIN
 RAISE EXCEPTION 'Ready staging and allocation history is append-only; release undispatched staging through the reviewed workflow' USING ERRCODE='23514';
END
"""


def _trigger_problems(connection):
    problems=[]
    for name,body in (('ready_lineage_0126',LINEAGE_FUNCTION),('ready_immutable_0126',IMMUTABLE_FUNCTION)):
        actual=connection.execute(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"),{'name':name}).scalar_one_or_none()
        if actual is None or actual.strip()!=body.strip(): problems.append('126 Ready integrity function missing/wrong: '+name)
    for table in NEW_TABLES:
        expected={'trg_'+table+'_immutable':'ready_immutable_0126'}
        if table!='ready_dispatch_batches': expected['trg_'+table+'_lineage']='ready_lineage_0126'
        actual={row.tgname:(row.proname,int(row.tgtype)) for row in connection.execute(sa.text("SELECT t.tgname,p.proname,t.tgtype FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid WHERE n.nspname='public' AND c.relname=:table AND NOT t.tgisinternal AND t.tgenabled='O'"),{'table':table})}
        for key,value in expected.items():
            expected_type=27 if value=='ready_immutable_0126' else 7
            if actual.get(key)!=(value,expected_type): problems.append('126 Ready integrity trigger missing/wrong: '+key)
    return problems


def _type(kind):
    if kind=='BIGINT': return sa.BigInteger()
    if kind=='TEXT': return sa.Text()
    if kind=='TIMESTAMP WITH TIME ZONE': return sa.DateTime(timezone=True)
    return sa.String(int(re.fullmatch(r'VARCHAR\((\d+)\)',kind).group(1)))


def upgrade():
    connection=op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems=precheck(connection)
    if problems: raise RuntimeError('126 migration blocked: '+' '.join(problems))
    for table,spec in NEW_TABLE_CONTRACT.items():
        columns=[]
        for name,(kind,nullable) in spec['columns'].items():
            args=[sa.Identity()] if name=='id' else []
            kwargs={'primary_key':True} if name=='id' else {'nullable':nullable}
            if kind=='TIMESTAMP WITH TIME ZONE': kwargs['server_default']=sa.func.now()
            columns.append(sa.Column(name,_type(kind),*args,**kwargs))
        constraints=[sa.ForeignKeyConstraint(fields,[target+'.'+column for column in target_fields],ondelete=ondelete) for fields,target,target_fields,ondelete in spec['foreign_keys']]
        constraints += [sa.UniqueConstraint(*fields,name=name) for name,fields in spec['unique'].items()]
        constraints += [sa.CheckConstraint(expression,name=name) for name,expression in spec['checks'].items()]
        op.create_table(table,*columns,*constraints)
        for name,(fields,is_unique,predicate) in spec['indexes'].items(): op.create_index(name,table,list(fields),unique=is_unique)
    connection.execute(sa.text('CREATE FUNCTION ready_lineage_0126() RETURNS trigger LANGUAGE plpgsql AS $ready$'+LINEAGE_FUNCTION+'$ready$'))
    connection.execute(sa.text('CREATE FUNCTION ready_immutable_0126() RETURNS trigger LANGUAGE plpgsql AS $ready$'+IMMUTABLE_FUNCTION+'$ready$'))
    for table in NEW_TABLES:
        connection.execute(sa.text('CREATE TRIGGER trg_'+table+'_immutable BEFORE UPDATE OR DELETE ON '+table+' FOR EACH ROW EXECUTE FUNCTION ready_immutable_0126()'))
        if table!='ready_dispatch_batches': connection.execute(sa.text('CREATE TRIGGER trg_'+table+'_lineage BEFORE INSERT ON '+table+' FOR EACH ROW EXECUTE FUNCTION ready_lineage_0126()'))
    connection.execute(sa.text("""INSERT INTO ready_to_ship(ready_ref,purchase_order_id,supplier_id,created_by_user_id,request_key,payload_sha256,remarks,legacy_purchase_order_id,created_at)
      SELECT 'RTS-LEGACY-'||s.po_id::TEXT,s.po_id,s.supplier_id,s.actor_id,'legacy-ready-0126-'||s.po_id::TEXT,
      repeat('0',64),'Outstanding pre-126 Ready balance; original event history retained.',s.po_id,s.cutover_at
      FROM (SELECT DISTINCT ON (po_id) * FROM ("""+LEGACY_SELECT+""") sources ORDER BY po_id,source_event_id) s"""))
    connection.execute(sa.text("""INSERT INTO ready_to_ship_lines(ready_id,purchase_order_line_id,item_id,staged_qty,legacy_ready_event_id,created_at)
      SELECT h.id,s.line_id,s.item_id,s.outstanding,s.source_event_id,s.cutover_at FROM ("""+LEGACY_SELECT+""") s
      JOIN ready_to_ship h ON h.legacy_purchase_order_id=s.po_id ORDER BY s.po_id,s.line_id"""))
    connection.execute(sa.text('INSERT INTO user_module_permissions(user_id,permission_key,can_view,can_edit,created_at,updated_at) SELECT user_id,permission_key,can_view,can_edit,now(),now() FROM ('+PERMISSION_SELECT+') expected'))
    problems=precheck(connection,applied=True,verify_backfill=True)
    if problems: raise RuntimeError('126 migration verification failed: '+' '.join(problems))


def downgrade():
    raise RuntimeError('Ready staging and Dispatch lineage are retained. Destructive downgrade is not supported.')
