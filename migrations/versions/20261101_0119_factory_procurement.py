"""Sierra Factory, canonical PO amendments, optional email and local receiving.

Revision119 is additive and transaction-safe. Original rows, BIGINT identities,
quantities, response history, shipments and stock movements are retained. Old
PO lines stay INTERNATIONAL; Supplier Master requires explicit authorization.
The SQL below is frozen from reviewed119 definitions, never runtime app models.
"""
from alembic import op
import re
import sqlalchemy as sa

revision = "20261101_0119_factory"
down_revision = "20261101_0118_delivery_location"
branch_labels = None
depends_on = None

ADDITIONS = {
    "suppliers": {"is_sierra_factory": ("BOOLEAN", False, "false")},
    "purchase_orders": {
        "document_version": ("BIGINT", False, "1"), "issued_version": ("BIGINT", False, "0"),
        "placed_at": ("TIMESTAMP WITH TIME ZONE", True, None), "line_sequence": ("BIGINT", False, "0"),
    },
    "purchase_order_lines": {
        "line_number": ("VARCHAR(32)", False, None), "added_version": ("BIGINT", False, "1"),
        "procurement_route": ("VARCHAR(20)", False, "INTERNATIONAL"),
    },
    "supplier_response_lines": {"eta": ("DATE", True, None), "remarks": ("TEXT", True, None)},
    "supplier_confirmation_event_lines": {
        "previous_eta": ("DATE", True, None), "current_eta": ("DATE", True, None),
        "previous_remarks": ("TEXT", True, None), "current_remarks": ("TEXT", True, None),
    },
    "warehouse_receipts": {"purchase_order_line_id": ("BIGINT", True, None)},
    "inbound_receipt_lines": {"purchase_order_line_id": ("BIGINT", True, None)},
    "inventory_receipts": {"purchase_order_line_id": ("BIGINT", True, None)},
    "purchase_order_email_attempts": {
        "request_key": ("VARCHAR(80)", True, None), "source_state_token": ("VARCHAR(64)", True, None),
        "payload_sha256": ("VARCHAR(64)", True, None), "body_text": ("TEXT", True, None), "cc_text": ("TEXT", True, None),
        "document_version": ("BIGINT", True, None), "prepared_at": ("TIMESTAMP WITH TIME ZONE", True, None),
        "confirmed_at": ("TIMESTAMP WITH TIME ZONE", True, None), "confirmed_by": ("BIGINT", True, None),
        "pdf_sha256": ("VARCHAR(64)", True, None), "pdf_content": ("BYTEA", True, None),
        "pdf_filename": ("VARCHAR(255)", True, None),
    },
}
ALTERED_NULLABLE = {"supplier_responses": ("etd",), "supplier_confirmation_events": ("etd",),
                    "warehouse_receipts": ("shipment_id", "dispatch_id")}
CHECKS = {
    "purchase_orders": {"ck_purchase_orders_document_version": "document_version >= 1 AND issued_version >= 0 AND issued_version <= document_version AND line_sequence >= 0"},
    "purchase_order_lines": {"ck_purchase_order_lines_route_version": "added_version >= 1 AND procurement_route IN ('INTERNATIONAL','LOCAL_FACTORY')"},
    "supplier_confirmation_event_lines": {"ck_supplier_confirmation_increment": "previous_qty >= 0 AND current_qty >= 0 AND current_qty = previous_qty + added_qty"},
    "supplier_confirmation_events": {"ck_supplier_confirmation_response_mode": "response_mode IN ('INCREMENTAL_LEGACY','LINE_RESPONSE','FACTORY_RESPONSE','FACTORY_REVISION')"},
    "warehouse_receipts": {"ck_warehouse_receipts_canonical_source": "(shipment_id IS NOT NULL AND dispatch_id IS NOT NULL) OR (shipment_id IS NULL AND dispatch_id IS NULL AND shipment_line_id IS NULL AND shipment_line_batch_id IS NULL AND purchase_order_line_id IS NOT NULL)"},
    "purchase_order_email_attempts": {
        "ck_purchase_order_email_attempts_status": "status IN ('PENDING','SENT','FAILED','PREPARED','EXTERNAL_SENT')",
        "ck_purchase_order_email_attempts_delivery_mode": "delivery_mode IN ('SIMULATED','SMTP','USER_OAUTH','ERP_SERVICE','EXTERNAL')",
    },
}
REPLACED_CHECKS = frozenset({"ck_supplier_confirmation_increment", "ck_purchase_order_email_attempts_status", "ck_purchase_order_email_attempts_delivery_mode"})
NEW_INDEXES = {
    "purchase_order_lines": {"ix_purchase_order_lines_route_issued": (("procurement_route", "purchase_order_id", "added_version"), False)},
    "warehouse_receipts": {"ix_warehouse_receipts_purchase_order_line_id": (("purchase_order_line_id",), False)},
    "inbound_receipt_lines": {"ix_inbound_receipt_lines_purchase_order_line_id": (("purchase_order_line_id",), False)},
    "inventory_receipts": {"ix_inventory_receipts_purchase_order_line_id": (("purchase_order_line_id",), False)},
}
NEW_UNIQUES = {
    "purchase_order_lines": {"uq_purchase_order_lines_po_number": ("purchase_order_id", "line_number")},
    "purchase_order_email_attempts": {"uq_po_email_attempt_request": ("purchase_order_id", "request_key")},
}
NEW_FOREIGN_KEYS = {
    "warehouse_receipts": (("purchase_order_line_id", "purchase_order_lines", "RESTRICT"),),
    "inbound_receipt_lines": (("purchase_order_line_id", "purchase_order_lines", "RESTRICT"),),
    "inventory_receipts": (("purchase_order_line_id", "purchase_order_lines", "RESTRICT"),),
    "purchase_order_email_attempts": (("confirmed_by", "users", "SET NULL"),),
}

NEW_TABLE_CONTRACT = {'factory_supplier_access': {'columns': {'id': ('BIGINT', False),
                                         'user_id': ('BIGINT', False),
                                         'supplier_id': ('BIGINT', False),
                                         'is_active': ('BOOLEAN', False),
                                         'created_by': ('BIGINT', True),
                                         'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                         'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
                             'foreign_keys': [(('created_by',), 'users', ('id',), 'SET NULL'),
                                              (('supplier_id',), 'suppliers', ('id',), 'RESTRICT'),
                                              (('user_id',), 'users', ('id',), 'RESTRICT')],
                             'checks': {},
                             'unique': {'uq_factory_supplier_access_user_supplier': ('user_id', 'supplier_id')},
                             'indexes': {'ix_factory_supplier_access_supplier_id': (('supplier_id',), False),
                                         'ix_factory_supplier_access_user_id': (('user_id',), False),
                                         'ix_factory_supplier_access_supplier_active': (('supplier_id',
                                                                                         'is_active',
                                                                                         'user_id'),
                                                                                        False)}},
 'factory_response_draft_lines': {'columns': {'id': ('BIGINT', False),
                                              'user_id': ('BIGINT', False),
                                              'purchase_order_line_id': ('BIGINT', False),
                                              'draft_qty': ('BIGINT', True),
                                              'eta': ('DATE', True),
                                              'remarks': ('TEXT', True),
                                              'expected_ordered_qty': ('BIGINT', False),
                                              'expected_confirmed_qty': ('BIGINT', False),
                                              'expected_response_recorded': ('BOOLEAN', False),
                                              'expected_response_updated_at': ('TIMESTAMP WITH TIME ZONE', True),
                                              'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                              'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                  'foreign_keys': [(('purchase_order_line_id',),
                                                    'purchase_order_lines',
                                                    ('id',),
                                                    'RESTRICT'),
                                                   (('user_id',), 'users', ('id',), 'RESTRICT')],
                                  'checks': {'ck_factory_draft_qty_nonnegative': 'draft_qty IS NULL OR draft_qty >= 0',
                                             'ck_factory_draft_expected_nonnegative': 'expected_ordered_qty >= 0 AND '
                                                                                      'expected_confirmed_qty >= 0'},
                                  'unique': {'uq_factory_draft_user_po_line': ('user_id', 'purchase_order_line_id')},
                                  'indexes': {'ix_factory_response_draft_lines_user_id': (('user_id',), False),
                                              'ix_factory_draft_line_user': (('purchase_order_line_id', 'user_id'),
                                                                             False)}},
 'local_factory_receipt_submissions': {'columns': {'id': ('BIGINT', False),
                                                   'purchase_order_id': ('BIGINT', False),
                                                   'inbound_receipt_id': ('BIGINT', False),
                                                   'actor_id': ('BIGINT', False),
                                                   'request_key': ('VARCHAR(80)', False),
                                                   'payload_sha256': ('VARCHAR(64)', False),
                                                   'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                       'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                                        (('inbound_receipt_id',),
                                                         'inbound_receipts',
                                                         ('id',),
                                                         'RESTRICT'),
                                                        (('purchase_order_id',),
                                                         'purchase_orders',
                                                         ('id',),
                                                         'RESTRICT')],
                                       'checks': {},
                                       'unique': {'uq_local_receipt_po_request': ('purchase_order_id', 'request_key'),
                                                  'uq_local_receipt_inbound': ('inbound_receipt_id',)},
                                       'indexes': {'ix_local_receipt_po_created': (('purchase_order_id', 'created_at'),
                                                                                   False),
                                                   'ix_local_factory_receipt_submissions_actor_id': (('actor_id',),
                                                                                                     False)}},
 'purchase_order_amendments': {'columns': {'id': ('BIGINT', False),
                                           'amendment_ref': ('VARCHAR(32)', False),
                                           'purchase_order_id': ('BIGINT', False),
                                           'document_version': ('BIGINT', False),
                                           'request_key': ('VARCHAR(80)', False),
                                           'payload_sha256': ('VARCHAR(64)', False),
                                           'reason': ('TEXT', False),
                                           'status': ('VARCHAR(20)', False),
                                           'created_by': ('BIGINT', True),
                                           'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                           'issued_by': ('BIGINT', True),
                                           'issued_at': ('TIMESTAMP WITH TIME ZONE', True)},
                               'foreign_keys': [(('created_by',), 'users', ('id',), 'SET NULL'),
                                                (('issued_by',), 'users', ('id',), 'SET NULL'),
                                                (('purchase_order_id',), 'purchase_orders', ('id',), 'RESTRICT')],
                               'checks': {'ck_po_amendment_status': "status IN ('PREPARED','ISSUED')",
                                          'ck_po_amendment_version': 'document_version >= 2'},
                               'unique': {'uq_po_amendment_request': ('purchase_order_id', 'request_key'),
                                          'uq_po_amendment_version': ('purchase_order_id', 'document_version'),
                                          'uq_po_amendment_ref': ('amendment_ref',)},
                               'indexes': {'ix_po_amendment_po_created': (('purchase_order_id', 'created_at', 'id'),
                                                                          False)}},
 'purchase_order_amendment_lines': {'columns': {'id': ('BIGINT', False),
                                                'amendment_id': ('BIGINT', False),
                                                'purchase_order_line_id': ('BIGINT', False),
                                                'item_id': ('BIGINT', False),
                                                'ordered_qty': ('BIGINT', False)},
                                    'foreign_keys': [(('amendment_id',),
                                                      'purchase_order_amendments',
                                                      ('id',),
                                                      'RESTRICT'),
                                                     (('item_id',), 'items', ('id',), 'RESTRICT'),
                                                     (('purchase_order_line_id',),
                                                      'purchase_order_lines',
                                                      ('id',),
                                                      'RESTRICT')],
                                    'checks': {'ck_po_amendment_line_qty': 'ordered_qty > 0'},
                                    'unique': {'uq_po_amendment_added_line': ('purchase_order_line_id',)},
                                    'indexes': {'ix_po_amendment_line_amendment': (('amendment_id',), False),
                                                'ix_purchase_order_amendment_lines_item_id': (('item_id',), False)}}}
NEW_DDL = ('CREATE TABLE factory_supplier_access (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tuser_id BIGINT NOT NULL, \n'
 '\tsupplier_id BIGINT NOT NULL, \n'
 "\tis_active BOOLEAN DEFAULT 'true' NOT NULL, \n"
 '\tcreated_by BIGINT, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_supplier_access_user_supplier UNIQUE (user_id, supplier_id), \n'
 '\tFOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(supplier_id) REFERENCES suppliers (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL\n'
 ')',
 'CREATE INDEX ix_factory_supplier_access_supplier_active ON factory_supplier_access (supplier_id, is_active, user_id)',
 'CREATE INDEX ix_factory_supplier_access_supplier_id ON factory_supplier_access (supplier_id)',
 'CREATE INDEX ix_factory_supplier_access_user_id ON factory_supplier_access (user_id)',
 'CREATE TABLE factory_response_draft_lines (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tuser_id BIGINT NOT NULL, \n'
 '\tpurchase_order_line_id BIGINT NOT NULL, \n'
 '\tdraft_qty BIGINT, \n'
 '\teta DATE, \n'
 '\tremarks TEXT, \n'
 '\texpected_ordered_qty BIGINT NOT NULL, \n'
 '\texpected_confirmed_qty BIGINT NOT NULL, \n'
 '\texpected_response_recorded BOOLEAN NOT NULL, \n'
 '\texpected_response_updated_at TIMESTAMP WITH TIME ZONE, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_draft_user_po_line UNIQUE (user_id, purchase_order_line_id), \n'
 '\tCONSTRAINT ck_factory_draft_qty_nonnegative CHECK (draft_qty IS NULL OR draft_qty >= 0), \n'
 '\tCONSTRAINT ck_factory_draft_expected_nonnegative CHECK (expected_ordered_qty >= 0 AND expected_confirmed_qty >= '
 '0), \n'
 '\tFOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(purchase_order_line_id) REFERENCES purchase_order_lines (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_factory_draft_line_user ON factory_response_draft_lines (purchase_order_line_id, user_id)',
 'CREATE INDEX ix_factory_response_draft_lines_user_id ON factory_response_draft_lines (user_id)',
 'CREATE TABLE local_factory_receipt_submissions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tinbound_receipt_id BIGINT NOT NULL, \n'
 '\tactor_id BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_local_receipt_po_request UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT uq_local_receipt_inbound UNIQUE (inbound_receipt_id), \n'
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(inbound_receipt_id) REFERENCES inbound_receipts (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_local_factory_receipt_submissions_actor_id ON local_factory_receipt_submissions (actor_id)',
 'CREATE INDEX ix_local_receipt_po_created ON local_factory_receipt_submissions (purchase_order_id, created_at)',
 'CREATE TABLE purchase_order_amendments (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tamendment_ref VARCHAR(32) NOT NULL, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\treason TEXT NOT NULL, \n'
 "\tstatus VARCHAR(20) DEFAULT 'PREPARED' NOT NULL, \n"
 '\tcreated_by BIGINT, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tissued_by BIGINT, \n'
 '\tissued_at TIMESTAMP WITH TIME ZONE, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_po_amendment_ref UNIQUE (amendment_ref), \n'
 '\tCONSTRAINT uq_po_amendment_version UNIQUE (purchase_order_id, document_version), \n'
 '\tCONSTRAINT uq_po_amendment_request UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT ck_po_amendment_version CHECK (document_version >= 2), \n'
 "\tCONSTRAINT ck_po_amendment_status CHECK (status IN ('PREPARED','ISSUED')), \n"
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL, \n'
 '\tFOREIGN KEY(issued_by) REFERENCES users (id) ON DELETE SET NULL\n'
 ')',
 'CREATE INDEX ix_po_amendment_po_created ON purchase_order_amendments (purchase_order_id, created_at, id)',
 'CREATE TABLE purchase_order_amendment_lines (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tamendment_id BIGINT NOT NULL, \n'
 '\tpurchase_order_line_id BIGINT NOT NULL, \n'
 '\titem_id BIGINT NOT NULL, \n'
 '\tordered_qty BIGINT NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_po_amendment_added_line UNIQUE (purchase_order_line_id), \n'
 '\tCONSTRAINT ck_po_amendment_line_qty CHECK (ordered_qty > 0), \n'
 '\tFOREIGN KEY(amendment_id) REFERENCES purchase_order_amendments (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(purchase_order_line_id) REFERENCES purchase_order_lines (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(item_id) REFERENCES items (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_po_amendment_line_amendment ON purchase_order_amendment_lines (amendment_id)',
 'CREATE INDEX ix_purchase_order_amendment_lines_item_id ON purchase_order_amendment_lines (item_id)')


NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)
NEW_COLUMNS = {table: {name: details[0] for name, details in contract["columns"].items()}
               for table, contract in NEW_TABLE_CONTRACT.items()}


def _kind(value):
    if value == "TIMESTAMP WITH TIME ZONE": return sa.DateTime(timezone=True)
    if value == "BIGINT": return sa.BigInteger()
    if value == "BOOLEAN": return sa.Boolean()
    if value == "DATE": return sa.Date()
    if value == "TEXT": return sa.Text()
    if value == "BYTEA": return sa.LargeBinary()
    match = re.fullmatch(r"VARCHAR\((\d+)\)", value)
    if match: return sa.String(int(match.group(1)))
    raise RuntimeError("Unreviewed119 column type: " + value)


def _matches_type(actual, expected):
    if expected == "TIMESTAMP WITH TIME ZONE":
        return isinstance(actual, sa.DateTime) and bool(actual.timezone)
    return str(actual).upper() == expected.upper()


def _normalized_check(expression):
    # PostgreSQL reflects IN as = ANY(ARRAY...) and adds casts/parentheses.
    value = str(expression).lower()
    value = re.sub(r"::(?:character varying|text|bigint|integer|boolean)(?:\[\])?", "", value)
    value = re.sub(r"=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)", r" in (\1)", value)
    return re.sub(r"[\s()]", "", value)


def precheck(connection, *, applied=False, verify_backfill=False):
    if connection.dialect.name != "postgresql": return ["119 requires the centralized PostgreSQL database."]
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = set(ADDITIONS) | set(ALTERED_NULLABLE) | {"users", "items", "inbound_receipts", "erp_email_messages"}
    missing = required - tables
    if missing: return ["119 prerequisite canonical tables missing: " + ", ".join(sorted(missing))]
    problems = []
    for table in sorted(required):
        columns = {col["name"]: col for col in inspector.get_columns(table, schema="public")}
        identity = columns.get("id", {})
        if not isinstance(identity.get("type"), sa.BigInteger) or identity.get("nullable", True):
            problems.append("Canonical BIGINT identity missing/wrong: " + table)
        if inspector.get_pk_constraint(table, schema="public").get("constrained_columns") != ["id"]:
            problems.append("Canonical primary key missing: " + table)
    for table, fields in ADDITIONS.items():
        columns = {col["name"]: col for col in inspector.get_columns(table, schema="public")}
        for name, (kind, nullable, default) in fields.items():
            column = columns.get(name)
            if not applied:
                if column is not None: problems.append("Future119 column already exists: " + table + "." + name)
            elif column is None or not _matches_type(column["type"], kind) or bool(column["nullable"]) != nullable or column.get("computed") is not None:
                problems.append("Missing/wrong119 column: " + table + "." + name)
            elif default is None and column.get("default") is not None:
                problems.append("Unexpected119 column default: " + table + "." + name)
    for table, fields in ALTERED_NULLABLE.items():
        columns = {col["name"]: col for col in inspector.get_columns(table, schema="public")}
        for name in fields:
            if name not in columns or bool(columns[name]["nullable"]) != applied:
                problems.append("119 canonical source nullability mismatch: " + table + "." + name)
    for table, contract in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables: problems.append("Future119 table already exists: " + table)
            continue
        if table not in tables:
            problems.append("Missing119 relational table: " + table)
            continue
        columns = {col["name"]: col for col in inspector.get_columns(table, schema="public")}
        for name, (kind, nullable) in contract["columns"].items():
            column = columns.get(name)
            if column is None or not _matches_type(column["type"], kind) or bool(column["nullable"]) != nullable:
                problems.append("Missing/wrong119 relational column: " + table + "." + name)
        if inspector.get_pk_constraint(table, schema="public").get("constrained_columns") != ["id"] or not columns.get("id", {}).get("identity"):
            problems.append("119 BIGINT identity generator/primary key missing: " + table)
        fks = inspector.get_foreign_keys(table, schema="public")
        for source, target, target_columns, ondelete in contract["foreign_keys"]:
            if not any(tuple(f["constrained_columns"]) == source and f["referred_table"] == target
                       and tuple(f["referred_columns"]) == target_columns and f.get("options", {}).get("ondelete") == ondelete for f in fks):
                problems.append("119 canonical FK missing/wrong: " + table + "." + ",".join(source))
    if not applied: return problems
    for table, constraints in {**{t: c["checks"] for t, c in NEW_TABLE_CONTRACT.items()}, **CHECKS}.items():
        if table not in tables: continue
        actual = {c["name"]: c["sqltext"] for c in inspector.get_check_constraints(table, schema="public")}
        for name, expression in constraints.items():
            if name not in actual or _normalized_check(actual[name]) != _normalized_check(expression):
                problems.append("119 required check missing/wrong: " + table + "." + name)
    for table, constraints in {**{t: c["unique"] for t, c in NEW_TABLE_CONTRACT.items()}, **NEW_UNIQUES}.items():
        if table not in tables: continue
        actual = {c["name"]: tuple(c["column_names"]) for c in inspector.get_unique_constraints(table, schema="public")}
        for name, fields in constraints.items():
            if actual.get(name) != fields: problems.append("119 unique identity missing/wrong: " + table + "." + name)
    for table, indexes in {**{t: c["indexes"] for t, c in NEW_TABLE_CONTRACT.items()}, **NEW_INDEXES}.items():
        if table not in tables: continue
        actual = {i["name"]: i for i in inspector.get_indexes(table, schema="public")}
        for name, (fields, unique) in indexes.items():
            index = actual.get(name)
            if index is None or tuple(index["column_names"]) != fields or bool(index["unique"]) != unique or index.get("dialect_options", {}).get("postgresql_where"):
                problems.append("119 relational index missing/wrong: " + table + "." + name)
    for table, links in NEW_FOREIGN_KEYS.items():
        actual = inspector.get_foreign_keys(table, schema="public")
        for name, target, ondelete in links:
            if not any(f["constrained_columns"] == [name] and f["referred_table"] == target and f["referred_columns"] == ["id"]
                       and f.get("options", {}).get("ondelete") == ondelete for f in actual):
                problems.append("119 receipt/email BIGINT relationship missing/wrong: " + table + "." + name)
    index = next((i for i in inspector.get_indexes("erp_email_messages", schema="public") if i["name"] == "uq_erp_email_active_po"), None)
    predicate = "" if index is None else str(index.get("dialect_options", {}).get("postgresql_where", ""))
    if index is None or not index["unique"] or index["column_names"] != ["purchase_order_id"] or set(re.findall(r"'([^']+)'", predicate)) != {"PENDING", "SENDING", "UNKNOWN"}:
        problems.append("119 active PO send uniqueness predicate missing/wrong.")
    if not problems and connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_confirmation_events WHERE response_mode NOT IN ('INCREMENTAL_LEGACY','LINE_RESPONSE','FACTORY_RESPONSE','FACTORY_REVISION'))")).scalar_one():
        problems.append("Unrecognized119 confirmation history mode.")
    if verify_backfill and not problems:
        for table in NEW_TABLES:
            if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM " + table + ")")).scalar_one():
                problems.append("119 new relational table was unexpectedly prepopulated: " + table)
        checks = {
            "suppliers": "is_sierra_factory IS TRUE",
            "purchase_orders": "document_version <> 1 OR placed_at IS NOT NULL OR issued_version <> CASE WHEN email_status='SENT' THEN 1 ELSE 0 END",
            "purchase_order_lines": "added_version <> 1 OR procurement_route <> 'INTERNATIONAL'",
            "supplier_response_lines": "eta IS NOT NULL OR remarks IS NOT NULL",
            "supplier_confirmation_event_lines": "previous_eta IS NOT NULL OR current_eta IS NOT NULL OR previous_remarks IS NOT NULL OR current_remarks IS NOT NULL",
            "warehouse_receipts": "purchase_order_line_id IS NOT NULL",
            "inbound_receipt_lines": "purchase_order_line_id IS NOT NULL",
            "inventory_receipts": "purchase_order_line_id IS NOT NULL",
            "purchase_order_email_attempts": " OR ".join(name + " IS NOT NULL" for name in ADDITIONS["purchase_order_email_attempts"]),
        }
        for table, predicate in checks.items():
            if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM " + table + " WHERE " + predicate + ")")).scalar_one():
                problems.append("119 historical backfill contract failed: " + table)
        if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM purchase_orders po WHERE po.line_sequence <> COALESCE((SELECT count(*) * 10 FROM purchase_order_lines line WHERE line.purchase_order_id=po.id),0))")).scalar_one():
            problems.append("119 historical PO line counter does not match deterministic initialization.")
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    connection.execute(sa.text("SELECT pg_advisory_xact_lock(7041101,119)"))
    problems = precheck(connection)
    if problems: raise RuntimeError("119 migration stopped: " + " ".join(problems))
    # Block concurrent PO writers during deterministic historical numbering.
    connection.execute(sa.text("LOCK TABLE purchase_orders, purchase_order_lines IN SHARE ROW EXCLUSIVE MODE"))
    for table, fields in ADDITIONS.items():
        for name, (kind, nullable, default) in fields.items():
            initial_nullable = True if table == "purchase_order_lines" and name == "line_number" else nullable
            op.add_column(table, sa.Column(name, _kind(kind), nullable=initial_nullable, server_default=default))
    connection.execute(sa.text("""WITH ranked AS (
        SELECT id, (row_number() OVER (PARTITION BY purchase_order_id ORDER BY id) * 10)::bigint AS number
        FROM purchase_order_lines
    ) UPDATE purchase_order_lines AS line
      SET line_number=CASE WHEN ranked.number < 100000 THEN lpad(ranked.number::text,5,'0') ELSE ranked.number::text END
      FROM ranked WHERE line.id=ranked.id"""))
    # This is one-time initialization of the new counter, not reference allocation.
    # Future allocations use the locked canonical parent UPDATE ... RETURNING.
    connection.execute(sa.text("""UPDATE purchase_orders AS po SET
        line_sequence=COALESCE((SELECT count(*) * 10 FROM purchase_order_lines line WHERE line.purchase_order_id=po.id),0),
        issued_version=CASE WHEN email_status='SENT' THEN 1 ELSE 0 END"""))
    op.alter_column("purchase_order_lines", "line_number", existing_type=sa.String(32), nullable=False)
    for table, fields in ALTERED_NULLABLE.items():
        for name in fields: op.alter_column(table, name, nullable=True)
    for table, links in NEW_FOREIGN_KEYS.items():
        for name, target, ondelete in links:
            op.create_foreign_key("fk_119_" + table + "_" + name, table, target, [name], ["id"], ondelete=ondelete)
    for table, constraints in CHECKS.items():
        for name, expression in constraints.items():
            if name in REPLACED_CHECKS: op.drop_constraint(name, table, type_="check")
            op.create_check_constraint(name, table, expression)
    for table, constraints in NEW_UNIQUES.items():
        for name, fields in constraints.items(): op.create_unique_constraint(name, table, fields)
    for table, indexes in NEW_INDEXES.items():
        for name, (fields, unique) in indexes.items(): op.create_index(name, table, fields, unique=unique)
    op.drop_index("uq_erp_email_active_po", table_name="erp_email_messages")
    op.create_index("uq_erp_email_active_po", "erp_email_messages", ["purchase_order_id"], unique=True,
        postgresql_where=sa.text("purchase_order_id IS NOT NULL AND status IN ('PENDING','SENDING','UNKNOWN')"))
    for statement in NEW_DDL: op.execute(sa.text(statement))
    problems = precheck(connection, applied=True, verify_backfill=True)
    if problems: raise RuntimeError("119 migration verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("119 history-preserving downgrade is not automatic. Restore a verified pre-upgrade backup with its matching source; no PO amendment, Factory response, email, or receipt history was deleted.")
