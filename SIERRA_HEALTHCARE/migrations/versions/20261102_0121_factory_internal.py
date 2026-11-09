"""Internal Factory review/documents and canonical local Dispatch lineage.

Adds normalized lifecycle/document/idempotency records; ordered/confirmed/stock
values and every historical operational row remain untouched. Historical placed
Sierra POs retain their existing receiving authorization. New Factory requests
require a real local Dispatch before receipt.
"""
from __future__ import annotations
import re
import sqlalchemy as sa
from alembic import op

revision = "20261102_0121_factory"
down_revision = "20261102_0120_sierra"
branch_labels = None
depends_on = None

ADDITIONS = {"warehouse_receipts": {"dispatch_line_id": ("BIGINT", True, None)}}
PERMISSION_EXTENSION = "factory_confirmed_orders"
APPROVED_CHANGED_COLUMNS = {}

NEW_TABLE_CONTRACT = {'factory_dispatch_submissions': {'checks': {'ck_factory_dispatch_request_key': 'length(request_key) >= 16 '
                                                                                'AND length(request_key) <= '
                                                                                '80'},
                                  'columns': {'actor_id': ('BIGINT', False),
                                              'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                              'dispatch_id': ('BIGINT', False),
                                              'id': ('BIGINT', False),
                                              'payload_sha256': ('VARCHAR(64)', False),
                                              'purchase_order_id': ('BIGINT', False),
                                              'remarks': ('TEXT', True),
                                              'request_key': ('VARCHAR(80)', False)},
                                  'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                                   (('dispatch_id',),
                                                    'purchase_order_dispatches',
                                                    ('id',),
                                                    'RESTRICT'),
                                                   (('purchase_order_id',),
                                                    'purchase_orders',
                                                    ('id',),
                                                    'RESTRICT')],
                                  'indexes': {'ix_factory_dispatch_actor': (('actor_id',), False),
                                              'ix_factory_dispatch_po_created': (('purchase_order_id',
                                                                                  'created_at',
                                                                                  'id'),
                                                                                 False)},
                                  'unique': {'uq_factory_dispatch_canonical_dispatch': ('dispatch_id',),
                                             'uq_factory_dispatch_po_request': ('purchase_order_id',
                                                                                'request_key')}},
 'factory_internal_sends': {'checks': {},
                            'columns': {'actor_id': ('BIGINT', False),
                                        'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                        'document_id': ('BIGINT', False),
                                        'id': ('BIGINT', False),
                                        'payload_sha256': ('VARCHAR(64)', False),
                                        'purchase_order_id': ('BIGINT', False),
                                        'request_key': ('VARCHAR(80)', False)},
                            'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                             (('document_id', 'purchase_order_id'),
                                              'factory_purchase_order_documents',
                                              ('id', 'purchase_order_id'),
                                              'RESTRICT'),
                                             (('purchase_order_id',),
                                              'purchase_orders',
                                              ('id',),
                                              'RESTRICT')],
                            'indexes': {'ix_factory_internal_send_po_created': (('purchase_order_id',
                                                                                 'created_at'),
                                                                                False)},
                            'unique': {'uq_factory_internal_send_key': ('purchase_order_id', 'request_key')}},
 'factory_order_actions': {'checks': {'ck_factory_order_action_kind': 'action IN '
                                                                      "('ACCEPT','REJECT','SEND_FOR_EDIT','INTERNAL_ISSUE')",
                                      'ck_factory_order_action_reason': 'action NOT IN '
                                                                        "('REJECT','SEND_FOR_EDIT') OR "
                                                                        "LENGTH(BTRIM(COALESCE(remarks,''))) "
                                                                        '> 0',
                                      'ck_factory_order_action_version': 'document_version >= 1'},
                           'columns': {'action': ('VARCHAR(24)', False),
                                       'actor_id': ('BIGINT', True),
                                       'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                       'current_status': ('VARCHAR(24)', False),
                                       'document_version': ('BIGINT', False),
                                       'factory_order_request_id': ('BIGINT', False),
                                       'id': ('BIGINT', False),
                                       'payload_sha256': ('VARCHAR(64)', False),
                                       'previous_status': ('VARCHAR(24)', False),
                                       'remarks': ('TEXT', True),
                                       'request_key': ('VARCHAR(80)', False)},
                           'foreign_keys': [(('actor_id',), 'users', ('id',), 'SET NULL'),
                                            (('factory_order_request_id',),
                                             'factory_order_requests',
                                             ('id',),
                                             'RESTRICT')],
                           'indexes': {'ix_factory_order_action_request_created': (('factory_order_request_id',
                                                                                    'created_at',
                                                                                    'id'),
                                                                                   False),
                                       'ix_factory_order_actions_actor_id': (('actor_id',), False)},
                           'unique': {'uq_factory_order_action_request_key': ('factory_order_request_id',
                                                                              'request_key')}},
 'factory_order_requests': {'checks': {'ck_factory_order_request_review': 'review_status IN '
                                                                          "('NEW','ACCEPTED','REJECTED','EDIT_REQUESTED','RECONFIRMATION')",
                                       'ck_factory_order_request_version': 'document_version >= 1'},
                            'columns': {'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                        'document_version': ('BIGINT', False),
                                        'id': ('BIGINT', False),
                                        'purchase_order_id': ('BIGINT', False),
                                        'requires_dispatch': ('BOOLEAN', False),
                                        'review_status': ('VARCHAR(24)', False),
                                        'updated_at': ('TIMESTAMP WITH TIME ZONE', False),
                                        'updated_by': ('BIGINT', True)},
                            'foreign_keys': [(('purchase_order_id',), 'purchase_orders', ('id',), 'RESTRICT'),
                                             (('updated_by',), 'users', ('id',), 'SET NULL')],
                            'indexes': {'ix_factory_order_request_review_updated': (('review_status',
                                                                                     'updated_at',
                                                                                     'id'),
                                                                                    False)},
                            'unique': {'uq_factory_order_request_po': ('purchase_order_id',),
                                       'uq_factory_request_id_po': ('id', 'purchase_order_id')}},
 'factory_purchase_order_documents': {'checks': {'ck_factory_document_content_present': 'octet_length(pdf_content) '
                                                                                        '> 0',
                                                 'ck_factory_document_version_positive': 'document_version '
                                                                                         '>= 1'},
                                      'columns': {'document_version': ('BIGINT', False),
                                                  'filename': ('VARCHAR(255)', False),
                                                  'generated_at': ('TIMESTAMP WITH TIME ZONE', False),
                                                  'generated_by': ('BIGINT', True),
                                                  'generation_reason': ('VARCHAR(40)', False),
                                                  'id': ('BIGINT', False),
                                                  'pdf_content': ('BYTEA', False),
                                                  'pdf_sha256': ('VARCHAR(64)', False),
                                                  'purchase_order_id': ('BIGINT', False),
                                                  'request_id': ('BIGINT', False),
                                                  'source_sha256': ('VARCHAR(64)', False)},
                                      'foreign_keys': [(('generated_by',), 'users', ('id',), 'SET NULL'),
                                                       (('purchase_order_id',),
                                                        'purchase_orders',
                                                        ('id',),
                                                        'RESTRICT'),
                                                       (('request_id', 'purchase_order_id'),
                                                        'factory_order_requests',
                                                        ('id', 'purchase_order_id'),
                                                        'RESTRICT')],
                                      'indexes': {'ix_factory_po_documents_request_version': (('request_id',
                                                                                               'document_version'),
                                                                                              False)},
                                      'unique': {'uq_factory_document_id_po': ('id', 'purchase_order_id'),
                                                 'uq_factory_po_document_version': ('purchase_order_id',
                                                                                    'document_version')}}}
NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)
NEW_DDL = ('CREATE TABLE factory_order_requests (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 "\treview_status VARCHAR(24) DEFAULT 'NEW' NOT NULL, \n"
 "\trequires_dispatch BOOLEAN DEFAULT 'true' NOT NULL, \n"
 '\tupdated_by BIGINT, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_order_request_po UNIQUE (purchase_order_id), \n'
 '\tCONSTRAINT uq_factory_request_id_po UNIQUE (id, purchase_order_id), \n'
 '\tCONSTRAINT ck_factory_order_request_version CHECK (document_version >= 1), \n'
 '\tCONSTRAINT ck_factory_order_request_review CHECK (review_status IN '
 "('NEW','ACCEPTED','REJECTED','EDIT_REQUESTED','RECONFIRMATION')), \n"
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(updated_by) REFERENCES users (id) ON DELETE SET NULL\n'
 ')',
 'CREATE INDEX ix_factory_order_request_review_updated ON factory_order_requests (review_status, updated_at, '
 'id)',
 'CREATE TABLE factory_order_actions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tfactory_order_request_id BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 '\taction VARCHAR(24) NOT NULL, \n'
 '\tprevious_status VARCHAR(24) NOT NULL, \n'
 '\tcurrent_status VARCHAR(24) NOT NULL, \n'
 '\tremarks TEXT, \n'
 '\tactor_id BIGINT, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_order_action_request_key UNIQUE (factory_order_request_id, request_key), \n'
 '\tCONSTRAINT ck_factory_order_action_version CHECK (document_version >= 1), \n'
 '\tCONSTRAINT ck_factory_order_action_kind CHECK (action IN '
 "('ACCEPT','REJECT','SEND_FOR_EDIT','INTERNAL_ISSUE')), \n"
 "\tCONSTRAINT ck_factory_order_action_reason CHECK (action NOT IN ('REJECT','SEND_FOR_EDIT') OR "
 "LENGTH(BTRIM(COALESCE(remarks,''))) > 0), \n"
 '\tFOREIGN KEY(factory_order_request_id) REFERENCES factory_order_requests (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL\n'
 ')',
 'CREATE INDEX ix_factory_order_action_request_created ON factory_order_actions (factory_order_request_id, '
 'created_at, id)',
 'CREATE INDEX ix_factory_order_actions_actor_id ON factory_order_actions (actor_id)',
 'CREATE TABLE factory_purchase_order_documents (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\trequest_id BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 '\tsource_sha256 VARCHAR(64) NOT NULL, \n'
 '\tpdf_sha256 VARCHAR(64) NOT NULL, \n'
 '\tfilename VARCHAR(255) NOT NULL, \n'
 '\tpdf_content BYTEA NOT NULL, \n'
 '\tgeneration_reason VARCHAR(40) NOT NULL, \n'
 '\tgenerated_by BIGINT, \n'
 '\tgenerated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_po_document_version UNIQUE (purchase_order_id, document_version), \n'
 '\tCONSTRAINT uq_factory_document_id_po UNIQUE (id, purchase_order_id), \n'
 '\tCONSTRAINT fk_factory_document_request_po FOREIGN KEY(request_id, purchase_order_id) REFERENCES '
 'factory_order_requests (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tCONSTRAINT ck_factory_document_version_positive CHECK (document_version >= 1), \n'
 '\tCONSTRAINT ck_factory_document_content_present CHECK (octet_length(pdf_content) > 0), \n'
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(generated_by) REFERENCES users (id) ON DELETE SET NULL\n'
 ')',
 'CREATE INDEX ix_factory_po_documents_request_version ON factory_purchase_order_documents (request_id, '
 'document_version)',
 'CREATE TABLE factory_internal_sends (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tdocument_id BIGINT NOT NULL, \n'
 '\tactor_id BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_internal_send_key UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT fk_factory_send_document_po FOREIGN KEY(document_id, purchase_order_id) REFERENCES '
 'factory_purchase_order_documents (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_factory_internal_send_po_created ON factory_internal_sends (purchase_order_id, created_at)',
 'CREATE TABLE factory_dispatch_submissions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tdispatch_id BIGINT NOT NULL, \n'
 '\tactor_id BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tremarks TEXT, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_dispatch_po_request UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT uq_factory_dispatch_canonical_dispatch UNIQUE (dispatch_id), \n'
 '\tCONSTRAINT ck_factory_dispatch_request_key CHECK (length(request_key) >= 16 AND length(request_key) <= '
 '80), \n'
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(dispatch_id) REFERENCES purchase_order_dispatches (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_factory_dispatch_actor ON factory_dispatch_submissions (actor_id)',
 'CREATE INDEX ix_factory_dispatch_po_created ON factory_dispatch_submissions (purchase_order_id, '
 'created_at, id)')
CHECKS = {'purchase_order_dispatches': {'ck_purchase_order_dispatches_dates': "(transport_mode = 'LOCAL' AND "
                                                                     'expected_arrival_date IS NULL) OR '
                                                                     '(expected_arrival_date IS NOT NULL AND '
                                                                     'expected_arrival_date >= '
                                                                     'dispatch_date)',
                               'ck_purchase_order_dispatches_mode': 'transport_mode IN '
                                                                    "('AIR','SEA','LOCAL')"},
 'warehouse_receipts': {'ck_warehouse_receipts_canonical_source': '(shipment_id IS NOT NULL AND dispatch_id '
                                                                  'IS NOT NULL AND dispatch_line_id IS NULL) '
                                                                  'OR (shipment_id IS NULL AND dispatch_id '
                                                                  'IS NULL AND dispatch_line_id IS NULL AND '
                                                                  'shipment_line_id IS NULL AND '
                                                                  'shipment_line_batch_id IS NULL AND '
                                                                  'purchase_order_line_id IS NOT NULL) OR '
                                                                  '(shipment_id IS NULL AND shipment_line_id '
                                                                  'IS NULL AND shipment_line_batch_id IS '
                                                                  'NULL AND dispatch_id IS NOT NULL AND '
                                                                  'dispatch_line_id IS NOT NULL AND '
                                                                  'purchase_order_line_id IS NOT NULL)'}}
PREVIOUS_CHECKS = {'purchase_order_dispatches': {'ck_purchase_order_dispatches_dates': 'expected_arrival_date >= dispatch_date',
                               'ck_purchase_order_dispatches_mode': "transport_mode IN ('AIR','SEA')"},
 'warehouse_receipts': {'ck_warehouse_receipts_canonical_source': '(shipment_id IS NOT NULL AND dispatch_id '
                                                                  'IS NOT NULL) OR (shipment_id IS NULL AND '
                                                                  'dispatch_id IS NULL AND shipment_line_id '
                                                                  'IS NULL AND shipment_line_batch_id IS '
                                                                  'NULL AND purchase_order_line_id IS NOT '
                                                                  'NULL)'}}

def _normalized_check(expression):
    value = str(expression).lower()
    value = re.sub(r"::(?:character varying|text|bigint|integer|boolean)(?:\[\])?", "", value)
    value = re.sub(r"=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)", r" in (\1)", value)
    value = re.sub(r"<>\s*all\s*\(\s*array\s*\[([^]]+)\]\s*\)", r" not in (\1)", value)
    return re.sub(r"[\s()]", "", value)


def _matches_type(actual, expected):
    if expected == "TIMESTAMP WITH TIME ZONE":
        return isinstance(actual, sa.DateTime) and bool(actual.timezone)
    return str(actual).upper() == expected.upper()


def permission_backfill_problems(connection):
    mismatched = connection.execute(sa.text("""SELECT EXISTS (
        SELECT 1 FROM user_module_permissions old
        FULL JOIN user_module_permissions added
          ON added.user_id=old.user_id AND added.permission_key='factory_confirmed_orders'
          AND old.permission_key='factory_order_requests'
        WHERE (old.permission_key='factory_order_requests' OR added.permission_key='factory_confirmed_orders')
          AND (old.permission_key IS DISTINCT FROM 'factory_order_requests'
            OR added.permission_key IS DISTINCT FROM 'factory_confirmed_orders'
            OR old.can_view IS DISTINCT FROM added.can_view OR old.can_edit IS DISTINCT FROM added.can_edit)
    )""")).scalar_one()
    return ["121 Confirmed Orders permissions do not exactly preserve prior Factory View/Edit access."] if mismatched else []


def precheck(connection, *, applied=False, verify_backfill=False):
    if connection.dialect.name != "postgresql":
        return ["121 requires the centralized PostgreSQL database."]
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"users","user_module_permissions","suppliers","purchase_orders","purchase_order_lines",
                "purchase_order_dispatches","purchase_order_dispatch_lines","warehouse_receipts","supplier_responses","supplier_response_lines"}
    if required - tables:
        return ["121 canonical prerequisites missing: " + ", ".join(sorted(required-tables))]
    problems = []
    for table in sorted(required):
        columns = {c['name']:c for c in inspector.get_columns(table,schema='public')}
        if not isinstance(columns.get('id',{}).get('type'),sa.BigInteger):
            problems.append('121 canonical BIGINT identity missing: '+table)
    receipt_columns = {c['name']:c for c in inspector.get_columns('warehouse_receipts',schema='public')}
    added = receipt_columns.get('dispatch_line_id')
    if not applied and added is not None:
        problems.append('Future121 receipt Dispatch-line field exists under an earlier revision.')
    if applied and (added is None or not isinstance(added['type'],sa.BigInteger) or not added['nullable']):
        problems.append('121 Warehouse Receipt Dispatch-line BIGINT field missing/wrong.')
    dispatch_columns = {c['name']:c for c in inspector.get_columns('purchase_order_dispatches',schema='public')}
    if bool(dispatch_columns['expected_arrival_date']['nullable']) != applied:
        problems.append('121 local/international Dispatch date nullability differs from the reviewed schema.')
    for table, constraints in (CHECKS if applied else PREVIOUS_CHECKS).items():
        actual={c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
        for name, expression in constraints.items():
            if _normalized_check(actual.get(name,'')) != _normalized_check(expression):
                problems.append('121 Dispatch/Receipt constraint missing/wrong: '+table+'.'+name)
    for table, spec in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables: problems.append('Future121 table exists: '+table)
            continue
        if table not in tables:
            problems.append('121 normalized table missing: '+table)
            continue
        columns={c['name']:c for c in inspector.get_columns(table,schema='public')}
        for name,(kind,nullable) in spec['columns'].items():
            actual=columns.get(name)
            if actual is None or not _matches_type(actual['type'],kind) or bool(actual['nullable']) != nullable:
                problems.append('121 normalized field missing/wrong: '+table+'.'+name)
        if inspector.get_pk_constraint(table,schema='public').get('constrained_columns') != ['id'] or not columns.get('id',{}).get('identity'):
            problems.append('121 BIGINT identity primary key missing: '+table)
        fks=inspector.get_foreign_keys(table,schema='public')
        for fields,target,target_fields,ondelete in spec['foreign_keys']:
            if not any(tuple(f['constrained_columns'])==fields and f['referred_table']==target and tuple(f['referred_columns'])==target_fields and f.get('options',{}).get('ondelete')==ondelete for f in fks):
                problems.append('121 canonical FK missing/wrong: '+table+'.'+','.join(fields))
        actual={c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
        for name,expression in spec['checks'].items():
            if _normalized_check(actual.get(name,'')) != _normalized_check(expression):
                problems.append('121 normalized check missing/wrong: '+table+'.'+name)
        unique={c['name']:tuple(c['column_names']) for c in inspector.get_unique_constraints(table,schema='public')}
        for name,fields in spec['unique'].items():
            if unique.get(name)!=fields:problems.append('121 unique identity missing/wrong: '+table+'.'+name)
        indexes={c['name']:c for c in inspector.get_indexes(table,schema='public')}
        for name,(fields,is_unique) in spec['indexes'].items():
            actual=indexes.get(name)
            if actual is None or tuple(actual['column_names'])!=fields or bool(actual['unique'])!=is_unique:
                problems.append('121 required index missing/wrong: '+table+'.'+name)
    if not applied:
        if connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM user_module_permissions WHERE permission_key='factory_confirmed_orders')")).scalar_one():
            problems.append('Future121 permission already exists; a reviewed reconciliation is required.')
        return problems
    links=inspector.get_foreign_keys('warehouse_receipts',schema='public')
    if not any(f['constrained_columns']==['dispatch_line_id'] and f['referred_table']=='purchase_order_dispatch_lines' and f['referred_columns']==['id'] and f.get('options',{}).get('ondelete')=='RESTRICT' for f in links):
        problems.append('121 Warehouse Receipt canonical Dispatch-line FK missing.')
    indexes=inspector.get_indexes('warehouse_receipts',schema='public')
    if not any(i['name']=='ix_warehouse_receipts_dispatch_line_created' and i['column_names']==['dispatch_line_id','created_at'] for i in indexes):
        problems.append('121 Warehouse Receipt Dispatch-line index missing.')
    if verify_backfill and not problems:
        problems.extend(permission_backfill_problems(connection))
        invalid=connection.execute(sa.text("""SELECT EXISTS (
            SELECT 1 FROM purchase_orders po JOIN suppliers s ON s.id=po.supplier_id
            LEFT JOIN factory_order_requests request ON request.purchase_order_id=po.id
            WHERE s.name ILIKE '%sierra%' AND po.issued_version>0
              AND (request.id IS NULL OR request.requires_dispatch IS TRUE
                OR request.document_version<>po.issued_version OR request.updated_by IS NOT NULL)
        )""")).scalar_one()
        if invalid:problems.append('121 historical Factory request initialization differs from canonical placement.')
        for table in NEW_TABLES-{'factory_order_requests'}:
            if connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM '+table+')')).scalar_one():
                problems.append('121 unexpected historical document/action/dispatch fabrication: '+table)
    return problems


def upgrade():
    connection=op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems=precheck(connection)
    if problems:raise RuntimeError('121 migration blocked: '+' '.join(problems))
    connection.execute(sa.text('LOCK TABLE purchase_orders, purchase_order_lines, purchase_order_dispatches, warehouse_receipts, user_module_permissions IN SHARE ROW EXCLUSIVE MODE'))
    op.add_column('warehouse_receipts',sa.Column('dispatch_line_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_121_receipt_dispatch_line','warehouse_receipts','purchase_order_dispatch_lines',['dispatch_line_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_warehouse_receipts_dispatch_line_created','warehouse_receipts',['dispatch_line_id','created_at'])
    op.alter_column('purchase_order_dispatches','expected_arrival_date',existing_type=sa.Date(),nullable=True)
    for table, constraints in CHECKS.items():
        for name,expression in constraints.items():
            op.drop_constraint(name,table,type_='check')
            op.create_check_constraint(name,table,expression)
    for statement in NEW_DDL:op.execute(sa.text(statement))
    # Initialize only review metadata. The original POs, confirmations, stock,
    # placement actors and dates are neither rewritten nor inferred as actions.
    connection.execute(sa.text("""INSERT INTO factory_order_requests
        (purchase_order_id,document_version,review_status,requires_dispatch,updated_by,created_at,updated_at)
        SELECT po.id,po.issued_version,
            CASE WHEN EXISTS(SELECT 1 FROM supplier_responses response
                JOIN supplier_response_lines answer ON answer.supplier_response_id=response.id
                WHERE response.purchase_order_id=po.id AND answer.response_recorded IS TRUE)
              THEN 'ACCEPTED' ELSE 'NEW' END,
            false,NULL,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP
        FROM purchase_orders po JOIN suppliers s ON s.id=po.supplier_id
        WHERE s.name ILIKE '%sierra%' AND po.issued_version>0
    """))
    connection.execute(sa.text("""INSERT INTO user_module_permissions
        (user_id,permission_key,can_view,can_edit,created_at,updated_at)
        SELECT user_id,'factory_confirmed_orders',can_view,can_edit,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP
        FROM user_module_permissions WHERE permission_key='factory_order_requests'
    """))
    problems=precheck(connection,applied=True,verify_backfill=True)
    if problems:raise RuntimeError('121 migration verification failed: '+' '.join(problems))


def downgrade():
    raise RuntimeError('121 retains Factory decisions, issued documents and Dispatch/Receipt history. Restore a verified backup with its matching source; automatic deletion of operational history is not supported.')
