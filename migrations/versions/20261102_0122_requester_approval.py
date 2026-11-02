"""Requester decisions, returned PO corrections and safe cancellation retries.

Additive only: no existing business row, quantity, identity, response, document,
permission, movement or audit value is rewritten. Historical confirmations stay
accepted; new Factory quantity differences use explicit requester decisions.
"""
from __future__ import annotations
import re
import sqlalchemy as sa
from alembic import op

revision = "20261102_0122_requester"
down_revision = "20261102_0121_factory"
branch_labels = None
depends_on = None

ADDITIONS = {
    "purchase_orders": {"remarks": ("TEXT", True, None)},
    "purchase_order_cancellation_requests": {
        "request_key": ("VARCHAR(80)", True, None), "payload_sha256": ("VARCHAR(64)", True, None)},
}
APPROVED_CHANGED_COLUMNS = {}
EXISTING_UNIQUE = {
    "purchase_order_lines": {"uq_purchase_order_lines_id_po": ("id", "purchase_order_id")},
    "purchase_order_cancellation_requests": {
        "uq_po_cancellation_requests_po_key": ("purchase_order_id", "request_key")},
}
EXISTING_CHECKS = {"purchase_order_cancellation_requests": {
    "ck_po_cancellation_requests_retry_pair": "(request_key IS NULL AND payload_sha256 IS NULL) OR (request_key IS NOT NULL AND payload_sha256 IS NOT NULL)"}}

PREVIOUS_CHECKS = {'notifications': {'ck_notifications_source_type': 'source_type IN '
                                                   "('TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM','INVENTORY','BOOKING','TRANSFER','WAREHOUSE_RECEIPT','SALES_ORDER_REQUEST')"}}
REPLACED_CHECKS = {'notifications': {'ck_notifications_source_type': 'source_type IN '
                                                   "('FACTORY_QUANTITY_PROPOSAL','TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM','INVENTORY','BOOKING','TRANSFER','WAREHOUSE_RECEIPT','SALES_ORDER_REQUEST')"}}

NEW_TABLE_CONTRACT = {'factory_quantity_decisions': {'checks': {'ck_factory_quantity_decision_event': "(decision = 'APPROVE' AND "
                                                                                 'confirmation_event_id IS '
                                                                                 'NOT NULL) OR (decision <> '
                                                                                 "'APPROVE' AND "
                                                                                 'confirmation_event_id IS '
                                                                                 'NULL)',
                                           'ck_factory_quantity_decision_kind': 'decision IN '
                                                                                "('APPROVE','REJECT','REQUEST_CHANGES')",
                                           'ck_factory_quantity_decision_reason': "decision = 'APPROVE' OR "
                                                                                  "LENGTH(BTRIM(COALESCE(remarks,''))) "
                                                                                  '> 0'},
                                'columns': {'actor_id': ('BIGINT', False),
                                            'confirmation_event_id': ('BIGINT', True),
                                            'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                            'decision': ('VARCHAR(24)', False),
                                            'id': ('BIGINT', False),
                                            'payload_sha256': ('VARCHAR(64)', False),
                                            'proposal_id': ('BIGINT', False),
                                            'remarks': ('TEXT', True),
                                            'request_key': ('VARCHAR(80)', False)},
                                'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                                 (('confirmation_event_id',),
                                                  'supplier_confirmation_events',
                                                  ('id',),
                                                  'RESTRICT'),
                                                 (('proposal_id',),
                                                  'factory_quantity_proposals',
                                                  ('id',),
                                                  'RESTRICT')],
                                'indexes': {'ix_factory_quantity_decision_actor': (('actor_id',),
                                                                                   False,
                                                                                   None),
                                            'ix_factory_quantity_decision_event': (('confirmation_event_id',),
                                                                                   False,
                                                                                   None)},
                                'unique': {'uq_factory_quantity_decision_proposal': ('proposal_id',)}},
 'factory_quantity_proposal_lines': {'checks': {'ck_factory_quantity_proposal_line_deviation': 'proposed_qty '
                                                                                               '<> '
                                                                                               'active_ordered_qty',
                                                'ck_factory_quantity_proposal_line_eta': 'proposed_qty = 0 '
                                                                                         'OR proposed_eta IS '
                                                                                         'NOT NULL',
                                                'ck_factory_quantity_proposal_line_qty': 'active_ordered_qty '
                                                                                         '> 0 AND '
                                                                                         'proposed_qty >= 0 '
                                                                                         'AND '
                                                                                         'previous_confirmed_qty '
                                                                                         '>= 0'},
                                     'columns': {'active_ordered_qty': ('BIGINT', False),
                                                 'id': ('BIGINT', False),
                                                 'is_current': ('BOOLEAN', False),
                                                 'previous_confirmed_qty': ('BIGINT', False),
                                                 'previous_response_recorded': ('BOOLEAN', False),
                                                 'previous_response_updated_at': ('TIMESTAMP WITH TIME ZONE',
                                                                                  True),
                                                 'proposal_id': ('BIGINT', False),
                                                 'proposed_eta': ('DATE', True),
                                                 'proposed_qty': ('BIGINT', False),
                                                 'proposed_remarks': ('TEXT', True),
                                                 'purchase_order_id': ('BIGINT', False),
                                                 'purchase_order_line_id': ('BIGINT', False)},
                                     'foreign_keys': [(('proposal_id', 'purchase_order_id'),
                                                       'factory_quantity_proposals',
                                                       ('id', 'purchase_order_id'),
                                                       'RESTRICT'),
                                                      (('purchase_order_line_id', 'purchase_order_id'),
                                                       'purchase_order_lines',
                                                       ('id', 'purchase_order_id'),
                                                       'RESTRICT')],
                                     'indexes': {'ix_factory_quantity_proposal_line_po_line': (('purchase_order_line_id',
                                                                                                'id'),
                                                                                               False,
                                                                                               None),
                                                 'ix_factory_quantity_proposal_line_proposal': (('proposal_id',),
                                                                                                False,
                                                                                                None),
                                                 'uq_factory_quantity_proposal_current_line': (('purchase_order_line_id',),
                                                                                               True,
                                                                                               'is_current')},
                                     'unique': {'uq_factory_quantity_proposal_line': ('proposal_id',
                                                                                      'purchase_order_line_id')}},
 'factory_quantity_proposals': {'checks': {'ck_factory_quantity_proposal_status': 'status IN '
                                                                                  "('PENDING','APPROVED','REJECTED','CHANGES_REQUESTED','SUPERSEDED')",
                                           'ck_factory_quantity_proposal_version': 'document_version >= 1'},
                                'columns': {'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                            'document_version': ('BIGINT', False),
                                            'factory_order_request_id': ('BIGINT', False),
                                            'id': ('BIGINT', False),
                                            'payload_sha256': ('VARCHAR(64)', False),
                                            'purchase_order_id': ('BIGINT', False),
                                            'remarks': ('TEXT', True),
                                            'request_key': ('VARCHAR(80)', False),
                                            'status': ('VARCHAR(24)', False),
                                            'submitted_by': ('BIGINT', False),
                                            'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                'foreign_keys': [(('factory_order_request_id', 'purchase_order_id'),
                                                  'factory_order_requests',
                                                  ('id', 'purchase_order_id'),
                                                  'RESTRICT'),
                                                 (('purchase_order_id',),
                                                  'purchase_orders',
                                                  ('id',),
                                                  'RESTRICT'),
                                                 (('submitted_by',), 'users', ('id',), 'RESTRICT')],
                                'indexes': {'ix_factory_quantity_proposal_actor': (('submitted_by',),
                                                                                   False,
                                                                                   None),
                                            'ix_factory_quantity_proposal_po_status': (('purchase_order_id',
                                                                                        'status',
                                                                                        'id'),
                                                                                       False,
                                                                                       None),
                                            'ix_factory_quantity_proposal_request': (('factory_order_request_id',),
                                                                                     False,
                                                                                     None)},
                                'unique': {'uq_factory_quantity_proposal_id_po': ('id', 'purchase_order_id'),
                                           'uq_factory_quantity_proposal_po_key': ('purchase_order_id',
                                                                                   'request_key')}},
 'purchase_order_correction_lines': {'checks': {'ck_po_correction_line_action': 'action IN '
                                                                                "('ADD','UPDATE','REMOVE')",
                                                'ck_po_correction_line_change': "(action = 'ADD' AND "
                                                                                'previous_active_qty = 0 AND '
                                                                                'active_qty > 0 AND '
                                                                                'cancellation_action_id IS '
                                                                                "NULL) OR (action = 'UPDATE' "
                                                                                'AND previous_active_qty > 0 '
                                                                                'AND active_qty > 0 AND '
                                                                                'cancellation_action_id IS '
                                                                                "NULL) OR (action = 'REMOVE' "
                                                                                'AND previous_active_qty > 0 '
                                                                                'AND active_qty = 0 AND '
                                                                                'cancellation_action_id IS '
                                                                                'NOT NULL)',
                                                'ck_po_correction_line_qty': 'previous_active_qty >= 0 AND '
                                                                             'active_qty >= 0'},
                                     'columns': {'action': ('VARCHAR(12)', False),
                                                 'active_qty': ('BIGINT', False),
                                                 'cancellation_action_id': ('BIGINT', True),
                                                 'correction_id': ('BIGINT', False),
                                                 'id': ('BIGINT', False),
                                                 'item_id': ('BIGINT', False),
                                                 'previous_active_qty': ('BIGINT', False),
                                                 'purchase_order_id': ('BIGINT', False),
                                                 'purchase_order_line_id': ('BIGINT', False)},
                                     'foreign_keys': [(('cancellation_action_id',),
                                                       'purchase_order_cancellation_actions',
                                                       ('id',),
                                                       'RESTRICT'),
                                                      (('correction_id', 'purchase_order_id'),
                                                       'purchase_order_corrections',
                                                       ('id', 'purchase_order_id'),
                                                       'RESTRICT'),
                                                      (('item_id',), 'items', ('id',), 'RESTRICT'),
                                                      (('purchase_order_line_id', 'purchase_order_id'),
                                                       'purchase_order_lines',
                                                       ('id', 'purchase_order_id'),
                                                       'RESTRICT')],
                                     'indexes': {'ix_po_correction_lines_cancellation': (('cancellation_action_id',),
                                                                                         False,
                                                                                         None),
                                                 'ix_po_correction_lines_item': (('item_id',), False, None),
                                                 'ix_po_correction_lines_line_created': (('purchase_order_line_id',
                                                                                          'correction_id'),
                                                                                         False,
                                                                                         None),
                                                 'ix_po_correction_lines_po': (('purchase_order_id',),
                                                                               False,
                                                                               None)},
                                     'unique': {'uq_po_correction_line': ('correction_id',
                                                                          'purchase_order_line_id')}},
 'purchase_order_corrections': {'checks': {'ck_po_correction_action': "action IN ('DRAFT','RESUBMIT')",
                                           'ck_po_correction_reason': "btrim(correction_reason) <> ''",
                                           'ck_po_correction_version': 'previous_document_version >= 1 AND '
                                                                       'document_version >= '
                                                                       'previous_document_version'},
                                'columns': {'action': ('VARCHAR(12)', False),
                                            'actor_id': ('BIGINT', False),
                                            'correction_reason': ('TEXT', False),
                                            'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                            'document_version': ('BIGINT', False),
                                            'factory_order_request_id': ('BIGINT', False),
                                            'id': ('BIGINT', False),
                                            'payload_sha256': ('VARCHAR(64)', False),
                                            'planned_etd': ('DATE', True),
                                            'previous_document_version': ('BIGINT', False),
                                            'previous_planned_etd': ('DATE', True),
                                            'previous_remarks': ('TEXT', True),
                                            'purchase_order_id': ('BIGINT', False),
                                            'remarks': ('TEXT', True),
                                            'request_key': ('VARCHAR(80)', False)},
                                'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                                 (('factory_order_request_id', 'purchase_order_id'),
                                                  'factory_order_requests',
                                                  ('id', 'purchase_order_id'),
                                                  'RESTRICT'),
                                                 (('purchase_order_id',),
                                                  'purchase_orders',
                                                  ('id',),
                                                  'RESTRICT')],
                                'indexes': {'ix_po_corrections_actor': (('actor_id',), False, None),
                                            'ix_po_corrections_po_created': (('purchase_order_id',
                                                                              'created_at'),
                                                                             False,
                                                                             None),
                                            'ix_po_corrections_request_created': (('factory_order_request_id',
                                                                                   'created_at'),
                                                                                  False,
                                                                                  None)},
                                'unique': {'uq_po_correction_id_po': ('id', 'purchase_order_id'),
                                           'uq_po_correction_key': ('purchase_order_id', 'request_key')}}}
NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)
NEW_DDL = ('CREATE TABLE factory_quantity_proposals (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tfactory_order_request_id BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 "\tstatus VARCHAR(24) DEFAULT 'PENDING' NOT NULL, \n"
 '\tsubmitted_by BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tremarks TEXT, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT fk_factory_quantity_proposal_request_po FOREIGN KEY(factory_order_request_id, '
 'purchase_order_id) REFERENCES factory_order_requests (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tCONSTRAINT uq_factory_quantity_proposal_po_key UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT uq_factory_quantity_proposal_id_po UNIQUE (id, purchase_order_id), \n'
 '\tCONSTRAINT ck_factory_quantity_proposal_version CHECK (document_version >= 1), \n'
 '\tCONSTRAINT ck_factory_quantity_proposal_status CHECK (status IN '
 "('PENDING','APPROVED','REJECTED','CHANGES_REQUESTED','SUPERSEDED')), \n"
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(submitted_by) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_factory_quantity_proposal_actor ON factory_quantity_proposals (submitted_by)',
 'CREATE INDEX ix_factory_quantity_proposal_po_status ON factory_quantity_proposals (purchase_order_id, '
 'status, id)',
 'CREATE INDEX ix_factory_quantity_proposal_request ON factory_quantity_proposals (factory_order_request_id)',
 'CREATE TABLE purchase_order_corrections (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tfactory_order_request_id BIGINT NOT NULL, \n'
 '\tactor_id BIGINT NOT NULL, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\taction VARCHAR(12) NOT NULL, \n'
 '\tprevious_document_version BIGINT NOT NULL, \n'
 '\tdocument_version BIGINT NOT NULL, \n'
 '\tprevious_planned_etd DATE, \n'
 '\tplanned_etd DATE, \n'
 '\tprevious_remarks TEXT, \n'
 '\tremarks TEXT, \n'
 '\tcorrection_reason TEXT NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_po_correction_key UNIQUE (purchase_order_id, request_key), \n'
 '\tCONSTRAINT uq_po_correction_id_po UNIQUE (id, purchase_order_id), \n'
 '\tCONSTRAINT fk_po_correction_factory_request_po FOREIGN KEY(factory_order_request_id, purchase_order_id) '
 'REFERENCES factory_order_requests (id, purchase_order_id) ON DELETE RESTRICT, \n'
 "\tCONSTRAINT ck_po_correction_action CHECK (action IN ('DRAFT','RESUBMIT')), \n"
 '\tCONSTRAINT ck_po_correction_version CHECK (previous_document_version >= 1 AND document_version >= '
 'previous_document_version), \n'
 "\tCONSTRAINT ck_po_correction_reason CHECK (btrim(correction_reason) <> ''), \n"
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_po_corrections_actor ON purchase_order_corrections (actor_id)',
 'CREATE INDEX ix_po_corrections_po_created ON purchase_order_corrections (purchase_order_id, created_at)',
 'CREATE INDEX ix_po_corrections_request_created ON purchase_order_corrections (factory_order_request_id, '
 'created_at)',
 'CREATE TABLE factory_quantity_decisions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tproposal_id BIGINT NOT NULL, \n'
 '\tactor_id BIGINT NOT NULL, \n'
 '\tdecision VARCHAR(24) NOT NULL, \n'
 '\tremarks TEXT, \n'
 '\tconfirmation_event_id BIGINT, \n'
 '\trequest_key VARCHAR(80) NOT NULL, \n'
 '\tpayload_sha256 VARCHAR(64) NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_factory_quantity_decision_proposal UNIQUE (proposal_id), \n'
 '\tCONSTRAINT ck_factory_quantity_decision_kind CHECK (decision IN '
 "('APPROVE','REJECT','REQUEST_CHANGES')), \n"
 "\tCONSTRAINT ck_factory_quantity_decision_reason CHECK (decision = 'APPROVE' OR "
 "LENGTH(BTRIM(COALESCE(remarks,''))) > 0), \n"
 "\tCONSTRAINT ck_factory_quantity_decision_event CHECK ((decision = 'APPROVE' AND confirmation_event_id IS "
 "NOT NULL) OR (decision <> 'APPROVE' AND confirmation_event_id IS NULL)), \n"
 '\tFOREIGN KEY(proposal_id) REFERENCES factory_quantity_proposals (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(confirmation_event_id) REFERENCES supplier_confirmation_events (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_factory_quantity_decision_actor ON factory_quantity_decisions (actor_id)',
 'CREATE INDEX ix_factory_quantity_decision_event ON factory_quantity_decisions (confirmation_event_id)',
 'CREATE TABLE factory_quantity_proposal_lines (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tproposal_id BIGINT NOT NULL, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tpurchase_order_line_id BIGINT NOT NULL, \n'
 '\tactive_ordered_qty BIGINT NOT NULL, \n'
 '\tproposed_qty BIGINT NOT NULL, \n'
 '\tproposed_eta DATE, \n'
 '\tproposed_remarks TEXT, \n'
 '\tprevious_confirmed_qty BIGINT NOT NULL, \n'
 '\tprevious_response_recorded BOOLEAN NOT NULL, \n'
 '\tprevious_response_updated_at TIMESTAMP WITH TIME ZONE, \n'
 "\tis_current BOOLEAN DEFAULT 'true' NOT NULL, \n"
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT fk_factory_quantity_line_proposal_po FOREIGN KEY(proposal_id, purchase_order_id) REFERENCES '
 'factory_quantity_proposals (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tCONSTRAINT fk_factory_quantity_line_canonical_po FOREIGN KEY(purchase_order_line_id, purchase_order_id) '
 'REFERENCES purchase_order_lines (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tCONSTRAINT uq_factory_quantity_proposal_line UNIQUE (proposal_id, purchase_order_line_id), \n'
 '\tCONSTRAINT ck_factory_quantity_proposal_line_qty CHECK (active_ordered_qty > 0 AND proposed_qty >= 0 AND '
 'previous_confirmed_qty >= 0), \n'
 '\tCONSTRAINT ck_factory_quantity_proposal_line_deviation CHECK (proposed_qty <> active_ordered_qty), \n'
 '\tCONSTRAINT ck_factory_quantity_proposal_line_eta CHECK (proposed_qty = 0 OR proposed_eta IS NOT NULL)\n'
 ')',
 'CREATE INDEX ix_factory_quantity_proposal_line_po_line ON factory_quantity_proposal_lines '
 '(purchase_order_line_id, id)',
 'CREATE INDEX ix_factory_quantity_proposal_line_proposal ON factory_quantity_proposal_lines (proposal_id)',
 'CREATE UNIQUE INDEX uq_factory_quantity_proposal_current_line ON factory_quantity_proposal_lines '
 '(purchase_order_line_id) WHERE is_current',
 'CREATE TABLE purchase_order_correction_lines (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tpurchase_order_id BIGINT NOT NULL, \n'
 '\tcorrection_id BIGINT NOT NULL, \n'
 '\tpurchase_order_line_id BIGINT NOT NULL, \n'
 '\titem_id BIGINT NOT NULL, \n'
 '\taction VARCHAR(12) NOT NULL, \n'
 '\tprevious_active_qty BIGINT NOT NULL, \n'
 '\tactive_qty BIGINT NOT NULL, \n'
 '\tcancellation_action_id BIGINT, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_po_correction_line UNIQUE (correction_id, purchase_order_line_id), \n'
 '\tCONSTRAINT fk_po_correction_line_parent_po FOREIGN KEY(correction_id, purchase_order_id) REFERENCES '
 'purchase_order_corrections (id, purchase_order_id) ON DELETE RESTRICT, \n'
 '\tCONSTRAINT fk_po_correction_line_canonical_po FOREIGN KEY(purchase_order_line_id, purchase_order_id) '
 'REFERENCES purchase_order_lines (id, purchase_order_id) ON DELETE RESTRICT, \n'
 "\tCONSTRAINT ck_po_correction_line_action CHECK (action IN ('ADD','UPDATE','REMOVE')), \n"
 '\tCONSTRAINT ck_po_correction_line_qty CHECK (previous_active_qty >= 0 AND active_qty >= 0), \n'
 "\tCONSTRAINT ck_po_correction_line_change CHECK ((action = 'ADD' AND previous_active_qty = 0 AND "
 "active_qty > 0 AND cancellation_action_id IS NULL) OR (action = 'UPDATE' AND previous_active_qty > 0 AND "
 "active_qty > 0 AND cancellation_action_id IS NULL) OR (action = 'REMOVE' AND previous_active_qty > 0 AND "
 'active_qty = 0 AND cancellation_action_id IS NOT NULL)), \n'
 '\tFOREIGN KEY(item_id) REFERENCES items (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(cancellation_action_id) REFERENCES purchase_order_cancellation_actions (id) ON DELETE '
 'RESTRICT\n'
 ')',
 'CREATE INDEX ix_po_correction_lines_cancellation ON purchase_order_correction_lines '
 '(cancellation_action_id)',
 'CREATE INDEX ix_po_correction_lines_item ON purchase_order_correction_lines (item_id)',
 'CREATE INDEX ix_po_correction_lines_line_created ON purchase_order_correction_lines '
 '(purchase_order_line_id, correction_id)',
 'CREATE INDEX ix_po_correction_lines_po ON purchase_order_correction_lines (purchase_order_id)')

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


def catalog_problems(connection):
    """Physical constraints/indexes, including the current-proposal partial index."""
    problems = []
    tables = sorted(NEW_TABLES | set(EXISTING_UNIQUE) | set(EXISTING_CHECKS) | set(REPLACED_CHECKS))
    for table in tables:
        constraints = connection.execute(sa.text("""SELECT con.conname, con.contype, con.convalidated,
                con.condeferrable, COALESCE(to_jsonb(con)->>'conenforced','true')::boolean AS enforced,
                foreign_namespace.nspname AS target_schema
            FROM pg_constraint con JOIN pg_class relation ON relation.oid=con.conrelid
            JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
            LEFT JOIN pg_class foreign_relation ON foreign_relation.oid=con.confrelid
            LEFT JOIN pg_namespace foreign_namespace ON foreign_namespace.oid=foreign_relation.relnamespace
            WHERE namespace.nspname='public' AND relation.relname=:table
        """), {"table": table}).mappings().all()
        for constraint in constraints:
            if (not constraint['convalidated'] or not constraint['enforced'] or constraint['condeferrable']
                    or (constraint['contype'] == 'f' and constraint['target_schema'] != 'public')):
                problems.append('122 constraint is not immediately enforced: ' + table + '.' + constraint['conname'])
        indexes = connection.execute(sa.text("""SELECT idx.relname AS name, index.indisvalid,
                index.indisready, index.indislive, pg_get_expr(index.indpred,index.indrelid) AS predicate,
                index.indexprs IS NOT NULL AS expression
            FROM pg_index index JOIN pg_class relation ON relation.oid=index.indrelid
            JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
            JOIN pg_class idx ON idx.oid=index.indexrelid
            WHERE namespace.nspname='public' AND relation.relname=:table
        """), {"table": table}).mappings().all()
        required = set(NEW_TABLE_CONTRACT.get(table, {}).get('indexes', {}))
        required.update(NEW_TABLE_CONTRACT.get(table, {}).get('unique', {}))
        required.update(EXISTING_UNIQUE.get(table, {}))
        required.update(c['conname'] for c in constraints if table in NEW_TABLES and c['contype'] in ('p','u'))
        by_name = {i['name']: i for i in indexes}
        for name in required:
            value = by_name.get(name)
            expected = NEW_TABLE_CONTRACT.get(table, {}).get('indexes', {}).get(name, (None,None,None))[2]
            if (not value or not all(value[k] for k in ('indisvalid','indisready','indislive'))
                    or value['expression'] or _normalized_check(value['predicate'] or '') != _normalized_check(expected or '')):
                problems.append('122 index missing/invalid or wrong predicate: ' + table + '.' + name)
    return problems


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['122 requires the centralized PostgreSQL database.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'users','purchase_orders','purchase_order_lines','factory_order_requests',
        'supplier_confirmation_events','purchase_order_cancellation_requests','purchase_order_cancellation_actions','notifications'}
    if required - tables:
        return ['122 canonical prerequisites missing: ' + ', '.join(sorted(required-tables))]
    problems = []
    for table in required:
        columns = {c['name']:c for c in inspector.get_columns(table,schema='public')}
        if not isinstance(columns.get('id', {}).get('type'), sa.BigInteger):
            problems.append('122 canonical BIGINT identity missing: ' + table)
    for table, fields in ADDITIONS.items():
        columns = {c['name']:c for c in inspector.get_columns(table,schema='public')}
        for name, (kind, nullable, _default) in fields.items():
            value = columns.get(name)
            if not applied and value is not None:
                problems.append('Future122 field exists under an earlier revision: ' + table + '.' + name)
            elif applied and (value is None or not _matches_type(value['type'],kind) or bool(value['nullable']) != nullable):
                problems.append('122 field missing/wrong: ' + table + '.' + name)
    for table, expected in EXISTING_UNIQUE.items():
        actual = {c['name']:tuple(c['column_names']) for c in inspector.get_unique_constraints(table,schema='public')}
        for name, fields in expected.items():
            if (applied and actual.get(name) != fields) or (not applied and name in actual):
                problems.append('122 canonical uniqueness state differs: ' + table + '.' + name)
    for table, expected in EXISTING_CHECKS.items():
        actual = {c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
        for name, expression in expected.items():
            if (applied and _normalized_check(actual.get(name,'')) != _normalized_check(expression)) or (not applied and name in actual):
                problems.append('122 cancellation retry check differs: ' + table + '.' + name)
    for table, constraints in (REPLACED_CHECKS if applied else PREVIOUS_CHECKS).items():
        actual = {c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
        for name, expression in constraints.items():
            if _normalized_check(actual.get(name,'')) != _normalized_check(expression):
                problems.append('122 notification source constraint missing/wrong: ' + table + '.' + name)
    for table, spec in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables: problems.append('Future122 table exists: ' + table)
            continue
        if table not in tables:
            problems.append('122 normalized table missing: ' + table)
            continue
        columns = {c['name']:c for c in inspector.get_columns(table,schema='public')}
        for name, (kind, nullable) in spec['columns'].items():
            actual = columns.get(name)
            if actual is None or not _matches_type(actual['type'],kind) or bool(actual['nullable']) != nullable:
                problems.append('122 normalized field missing/wrong: ' + table + '.' + name)
        if inspector.get_pk_constraint(table,schema='public').get('constrained_columns') != ['id'] or not columns.get('id',{}).get('identity'):
            problems.append('122 BIGINT identity primary key missing: ' + table)
        fks = inspector.get_foreign_keys(table,schema='public')
        for fields, target, target_fields, ondelete in spec['foreign_keys']:
            if not any(tuple(f['constrained_columns']) == fields and f['referred_table'] == target
                and tuple(f['referred_columns']) == target_fields and f.get('options',{}).get('ondelete') == ondelete for f in fks):
                problems.append('122 canonical FK missing/wrong: ' + table + '.' + ','.join(fields))
        actual = {c['name']:c['sqltext'] for c in inspector.get_check_constraints(table,schema='public')}
        for name, expression in spec['checks'].items():
            if _normalized_check(actual.get(name,'')) != _normalized_check(expression):
                problems.append('122 normalized check missing/wrong: ' + table + '.' + name)
        unique = {c['name']:tuple(c['column_names']) for c in inspector.get_unique_constraints(table,schema='public')}
        for name, fields in spec['unique'].items():
            if unique.get(name) != fields:
                problems.append('122 unique identity missing/wrong: ' + table + '.' + name)
        indexes = {c['name']:c for c in inspector.get_indexes(table,schema='public')}
        for name, (fields, is_unique, predicate) in spec['indexes'].items():
            value = indexes.get(name)
            actual_predicate = value.get('dialect_options',{}).get('postgresql_where') if value else None
            if (value is None or tuple(value['column_names']) != fields or bool(value['unique']) != is_unique
                    or _normalized_check(actual_predicate or '') != _normalized_check(predicate or '')):
                problems.append('122 required index missing/wrong: ' + table + '.' + name)
    if applied and not problems:
        problems.extend(catalog_problems(connection))
        if verify_empty:
            for table in NEW_TABLES:
                if connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM '+table+')')).scalar_one():
                    problems.append('122 invented historical proposal/correction records: ' + table)
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems = precheck(connection)
    if problems: raise RuntimeError('122 migration blocked: ' + ' '.join(problems))
    connection.execute(sa.text('LOCK TABLE purchase_orders, purchase_order_lines, purchase_order_cancellation_requests, notifications IN SHARE ROW EXCLUSIVE MODE'))
    op.add_column('purchase_orders',sa.Column('remarks',sa.Text(),nullable=True))
    op.add_column('purchase_order_cancellation_requests',sa.Column('request_key',sa.String(80),nullable=True))
    op.add_column('purchase_order_cancellation_requests',sa.Column('payload_sha256',sa.String(64),nullable=True))
    for table, constraints in EXISTING_UNIQUE.items():
        for name, fields in constraints.items(): op.create_unique_constraint(name,table,list(fields))
    for table, constraints in EXISTING_CHECKS.items():
        for name, expression in constraints.items(): op.create_check_constraint(name,table,expression)
    for table, constraints in REPLACED_CHECKS.items():
        for name, expression in constraints.items():
            op.drop_constraint(name,table,type_='check')
            op.create_check_constraint(name,table,expression)
    for statement in NEW_DDL: op.execute(sa.text(statement))
    problems = precheck(connection,applied=True,verify_empty=True)
    if problems: raise RuntimeError('122 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('122 retains requester decisions, original PO corrections and cancellation history. Restore a verified backup with matching source; destructive automatic downgrade is not supported.')
