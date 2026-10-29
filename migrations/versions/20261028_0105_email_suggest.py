"""Central service-mail outbox and uncommitted replacement suggestions.

Revision: 20261028_0105_email_suggest. Parent: 20261027_0104_flow.
Additive normalized BIGINT/FK tables only. No existing business values are
rewritten, no credentials or invented sender are seeded, no stock is allocated.
Existing migration files are unchanged. PostgreSQL restore-rehearsal required.
"""
from alembic import op
import sqlalchemy as sa
revision='20261028_0105_email_suggest'
down_revision='20261027_0104_flow'
branch_labels=None
depends_on=None

NEW_COLUMNS = {'delivery_offer_suggestions': {'created_at': 'other',
                                'created_by_user_id': 'bigint',
                                'id': 'bigint',
                                'offer_id': 'bigint',
                                'original_item_id': 'bigint',
                                'remarks': 'other',
                                'replacement_item_id': 'bigint',
                                'request_line_id': 'bigint',
                                'revision_id': 'bigint',
                                'status': 'other',
                                'suggested_qty': 'bigint',
                                'uncovered_qty_snapshot': 'bigint'},
 'erp_email_attachments': {'byte_count': 'bigint',
                           'content': 'other',
                           'filename': 'other',
                           'id': 'bigint',
                           'message_id': 'bigint',
                           'mimetype': 'other',
                           'sha256': 'other'},
 'erp_email_messages': {'attempt_count': 'other',
                        'created_at': 'other',
                        'html_body': 'other',
                        'id': 'bigint',
                        'idempotency_key': 'other',
                        'initiated_by_user_id': 'bigint',
                        'last_attempt_at': 'other',
                        'last_error': 'other',
                        'notification_delivery_id': 'bigint',
                        'payload_hash': 'other',
                        'purchase_order_id': 'bigint',
                        'purpose': 'other',
                        'sender_config_id': 'bigint',
                        'sender_email': 'other',
                        'sender_name': 'other',
                        'source_state_token': 'other',
                        'status': 'other',
                        'subject': 'other',
                        'submitted_at': 'other',
                        'text_body': 'other'},
 'erp_email_recipients': {'email': 'other', 'id': 'bigint', 'message_id': 'bigint', 'recipient_type': 'other'},
 'erp_email_sender': {'display_name': 'other',
                      'enabled': 'other',
                      'id': 'bigint',
                      'provider': 'other',
                      'sender_email': 'other',
                      'updated_at': 'other',
                      'updated_by_user_id': 'bigint',
                      'verification_note': 'other',
                      'verified_at': 'other'},
 'erp_email_submissions': {'attempt_number': 'other',
                           'completed_at': 'other',
                           'error_summary': 'other',
                           'id': 'bigint',
                           'message_id': 'bigint',
                           'provider': 'other',
                           'sender_config_id': 'bigint',
                           'sender_email': 'other',
                           'sender_name': 'other',
                           'started_at': 'other',
                           'status': 'other'}}
FK_EXPECTATIONS = [('erp_email_sender', ['id'], ['updated_by_user_id'], 'users'), ('erp_email_messages', ['id'], ['initiated_by_user_id'], 'users'), ('erp_email_messages', ['id'], ['sender_config_id'], 'erp_email_sender'), ('erp_email_messages', ['id'], ['notification_delivery_id'], 'notification_email_deliveries'), ('erp_email_messages', ['id'], ['purchase_order_id'], 'purchase_orders'), ('delivery_offer_suggestions', ['id'], ['original_item_id'], 'items'), ('delivery_offer_suggestions', ['id'], ['revision_id'], 'delivery_offer_revisions'), ('delivery_offer_suggestions', ['id'], ['replacement_item_id'], 'items'), ('delivery_offer_suggestions', ['id'], ['request_line_id'], 'delivery_request_lines'), ('delivery_offer_suggestions', ['id'], ['offer_id'], 'delivery_request_offers'), ('delivery_offer_suggestions', ['id'], ['created_by_user_id'], 'users'), ('erp_email_attachments', ['id'], ['message_id'], 'erp_email_messages'), ('erp_email_recipients', ['id'], ['message_id'], 'erp_email_messages'), ('erp_email_submissions', ['id'], ['sender_config_id'], 'erp_email_sender'), ('erp_email_submissions', ['id'], ['message_id'], 'erp_email_messages')]
TABLE_CHECKS = {'erp_email_sender': ['ck_erp_email_sender_singleton', 'ck_erp_email_sender_provider'], 'erp_email_messages': ['ck_erp_email_message_status', 'uq_erp_email_message_idempotency', 'ck_erp_email_message_purpose', 'ck_erp_email_message_source', 'uq_erp_email_notification_delivery'], 'delivery_offer_suggestions': ['uq_dr_suggestion_revision_line_item', 'ck_dr_suggestion_different_item', 'ck_dr_suggestion_positive', 'ck_dr_suggestion_status'], 'erp_email_attachments': ['ck_erp_email_attachment_size'], 'erp_email_recipients': ['ck_erp_email_recipient_type', 'uq_erp_email_recipient'], 'erp_email_submissions': ['ck_erp_email_submission_status', 'uq_erp_email_submission_number']}
NEW_DDL = ['CREATE TABLE erp_email_sender (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 "\tenabled BOOLEAN DEFAULT 'false' NOT NULL, \n"
 '\tprovider VARCHAR(24) NOT NULL, \n'
 '\tsender_email VARCHAR(320) NOT NULL, \n'
 '\tdisplay_name VARCHAR(120) NOT NULL, \n'
 '\tupdated_by_user_id BIGINT NOT NULL, \n'
 '\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tverified_at TIMESTAMP WITH TIME ZONE, \n'
 '\tverification_note VARCHAR(500), \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT ck_erp_email_sender_singleton CHECK (id = 1), \n'
 "\tCONSTRAINT ck_erp_email_sender_provider CHECK (provider IN ('MICROSOFT_APP','SMTP')), \n"
 '\tFOREIGN KEY(updated_by_user_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE erp_email_messages (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tidempotency_key VARCHAR(180) NOT NULL, \n'
 '\tpayload_hash VARCHAR(64) NOT NULL, \n'
 '\tpurpose VARCHAR(24) NOT NULL, \n'
 '\tinitiated_by_user_id BIGINT, \n'
 '\tpurchase_order_id BIGINT, \n'
 '\tnotification_delivery_id BIGINT, \n'
 '\tsource_state_token VARCHAR(128), \n'
 '\tsubject VARCHAR(255) NOT NULL, \n'
 '\ttext_body TEXT NOT NULL, \n'
 '\thtml_body TEXT, \n'
 "\tstatus VARCHAR(24) DEFAULT 'PENDING' NOT NULL, \n"
 "\tattempt_count INTEGER DEFAULT '0' NOT NULL, \n"
 '\tlast_error VARCHAR(1000), \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tlast_attempt_at TIMESTAMP WITH TIME ZONE, \n'
 '\tsubmitted_at TIMESTAMP WITH TIME ZONE, \n'
 '\tsender_config_id BIGINT, \n'
 '\tsender_email VARCHAR(320), \n'
 '\tsender_name VARCHAR(120), \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_erp_email_message_idempotency UNIQUE (idempotency_key), \n'
 '\tCONSTRAINT uq_erp_email_notification_delivery UNIQUE (notification_delivery_id), \n'
 '\tCONSTRAINT ck_erp_email_message_status CHECK (status IN '
 "('PENDING','SENDING','SUBMITTED','FAILED','UNKNOWN')), \n"
 "\tCONSTRAINT ck_erp_email_message_purpose CHECK (purpose IN ('PURCHASE_ORDER','NOTIFICATION','SYSTEM')), \n"
 "\tCONSTRAINT ck_erp_email_message_source CHECK ((purpose = 'PURCHASE_ORDER' AND purchase_order_id IS NOT NULL "
 "AND notification_delivery_id IS NULL) OR (purpose = 'NOTIFICATION' AND notification_delivery_id IS NOT NULL AND "
 "purchase_order_id IS NULL) OR (purpose = 'SYSTEM' AND purchase_order_id IS NULL AND notification_delivery_id IS "
 'NULL)), \n'
 '\tFOREIGN KEY(initiated_by_user_id) REFERENCES users (id) ON DELETE SET NULL, \n'
 '\tFOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(notification_delivery_id) REFERENCES notification_email_deliveries (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(sender_config_id) REFERENCES erp_email_sender (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE delivery_offer_suggestions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\toffer_id BIGINT NOT NULL, \n'
 '\trevision_id BIGINT NOT NULL, \n'
 '\trequest_line_id BIGINT NOT NULL, \n'
 '\toriginal_item_id BIGINT NOT NULL, \n'
 '\treplacement_item_id BIGINT NOT NULL, \n'
 '\tsuggested_qty BIGINT NOT NULL, \n'
 '\tuncovered_qty_snapshot BIGINT NOT NULL, \n'
 '\tremarks TEXT, \n'
 "\tstatus VARCHAR(24) DEFAULT 'PROPOSED' NOT NULL, \n"
 '\tcreated_by_user_id BIGINT NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_dr_suggestion_revision_line_item UNIQUE (revision_id, request_line_id, replacement_item_id), \n'
 '\tCONSTRAINT ck_dr_suggestion_positive CHECK (suggested_qty > 0 AND uncovered_qty_snapshot > 0), \n'
 '\tCONSTRAINT ck_dr_suggestion_different_item CHECK (original_item_id <> replacement_item_id), \n'
 "\tCONSTRAINT ck_dr_suggestion_status CHECK (status = 'PROPOSED'), \n"
 '\tFOREIGN KEY(offer_id) REFERENCES delivery_request_offers (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(revision_id) REFERENCES delivery_offer_revisions (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(request_line_id) REFERENCES delivery_request_lines (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(original_item_id) REFERENCES items (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(replacement_item_id) REFERENCES items (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(created_by_user_id) REFERENCES users (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE erp_email_attachments (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tmessage_id BIGINT NOT NULL, \n'
 '\tfilename VARCHAR(255) NOT NULL, \n'
 '\tmimetype VARCHAR(120) NOT NULL, \n'
 '\tbyte_count BIGINT NOT NULL, \n'
 '\tsha256 VARCHAR(64) NOT NULL, \n'
 '\tcontent BYTEA NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT ck_erp_email_attachment_size CHECK (byte_count > 0 AND byte_count <= 10485760), \n'
 '\tFOREIGN KEY(message_id) REFERENCES erp_email_messages (id) ON DELETE CASCADE\n'
 ')',
 'CREATE TABLE erp_email_recipients (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tmessage_id BIGINT NOT NULL, \n'
 '\trecipient_type VARCHAR(2) NOT NULL, \n'
 '\temail VARCHAR(320) NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_erp_email_recipient UNIQUE (message_id, email), \n'
 "\tCONSTRAINT ck_erp_email_recipient_type CHECK (recipient_type IN ('TO','CC')), \n"
 '\tFOREIGN KEY(message_id) REFERENCES erp_email_messages (id) ON DELETE CASCADE\n'
 ')',
 'CREATE TABLE erp_email_submissions (\n'
 '\tid BIGINT GENERATED BY DEFAULT AS IDENTITY, \n'
 '\tmessage_id BIGINT NOT NULL, \n'
 '\tattempt_number INTEGER NOT NULL, \n'
 '\tsender_config_id BIGINT, \n'
 '\tsender_email VARCHAR(320), \n'
 '\tsender_name VARCHAR(120), \n'
 '\tprovider VARCHAR(24), \n'
 '\tstatus VARCHAR(24) NOT NULL, \n'
 '\terror_summary VARCHAR(1000), \n'
 '\tstarted_at TIMESTAMP WITH TIME ZONE NOT NULL, \n'
 '\tcompleted_at TIMESTAMP WITH TIME ZONE, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_erp_email_submission_number UNIQUE (message_id, attempt_number), \n'
 "\tCONSTRAINT ck_erp_email_submission_status CHECK (status IN ('SENDING','SUBMITTED','FAILED','UNKNOWN')), \n"
 '\tFOREIGN KEY(message_id) REFERENCES erp_email_messages (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(sender_config_id) REFERENCES erp_email_sender (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE INDEX ix_erp_email_sender_updated_by_user_id ON erp_email_sender (updated_by_user_id)',
 'CREATE INDEX ix_erp_email_message_status_created ON erp_email_messages (status, created_at, id)',
 'CREATE INDEX ix_erp_email_messages_initiated_by_user_id ON erp_email_messages (initiated_by_user_id)',
 'CREATE INDEX ix_erp_email_messages_notification_delivery_id ON erp_email_messages (notification_delivery_id)',
 'CREATE INDEX ix_erp_email_messages_purchase_order_id ON erp_email_messages (purchase_order_id)',
 'CREATE INDEX ix_erp_email_messages_sender_config_id ON erp_email_messages (sender_config_id)',
 'CREATE UNIQUE INDEX uq_erp_email_active_po ON erp_email_messages (purchase_order_id) WHERE purchase_order_id IS '
 "NOT NULL AND status IN ('PENDING','SENDING','SUBMITTED','UNKNOWN')",
 'CREATE INDEX ix_delivery_offer_suggestions_created_by_user_id ON delivery_offer_suggestions '
 '(created_by_user_id)',
 'CREATE INDEX ix_delivery_offer_suggestions_offer_id ON delivery_offer_suggestions (offer_id)',
 'CREATE INDEX ix_delivery_offer_suggestions_original_item_id ON delivery_offer_suggestions (original_item_id)',
 'CREATE INDEX ix_delivery_offer_suggestions_replacement_item_id ON delivery_offer_suggestions '
 '(replacement_item_id)',
 'CREATE INDEX ix_delivery_offer_suggestions_request_line_id ON delivery_offer_suggestions (request_line_id)',
 'CREATE INDEX ix_delivery_offer_suggestions_revision_id ON delivery_offer_suggestions (revision_id)',
 'CREATE INDEX ix_dr_suggestion_offer_revision ON delivery_offer_suggestions (offer_id, revision_id)',
 'CREATE INDEX ix_erp_email_attachments_message_id ON erp_email_attachments (message_id)',
 'CREATE INDEX ix_erp_email_recipients_message_id ON erp_email_recipients (message_id)',
 'CREATE INDEX ix_erp_email_submissions_message_id ON erp_email_submissions (message_id)',
 'CREATE INDEX ix_erp_email_submissions_sender_config_id ON erp_email_submissions (sender_config_id)']
OFFER_VALUES_CHECK = "(disposition = 'STOCK_PROPOSED' AND original_qty_consumed > 0 AND ((fulfillment_owner_line_id IS NULL AND actual_fulfillment_qty > 0) OR (fulfillment_owner_line_id IS NOT NULL AND actual_fulfillment_qty = 0 AND actual_item_id IS NULL)) AND unable_remark IS NULL) OR (disposition = 'UNABLE_TO_SUPPLY' AND fulfillment_owner_line_id IS NULL AND actual_item_id IS NULL AND proposed_qty = 0 AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 AND unable_remark IS NOT NULL AND length(trim(unable_remark)) > 0) OR (disposition = 'SUGGESTED' AND fulfillment_owner_line_id IS NULL AND replacement_group_id IS NULL AND actual_item_id IS NULL AND proposed_qty = 0 AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 AND unable_remark IS NULL)"

def precheck(connection, *, applied=False):
    if connection.dialect.name != 'postgresql':
        return ['This revision requires PostgreSQL.']
    inspector=sa.inspect(connection); tables=set(inspector.get_table_names()); problems=[]
    required={'users','items','purchase_orders','purchase_order_email_attempts','notification_email_deliveries',
              'delivery_request_lines','delivery_request_offers','delivery_request_offer_lines','delivery_offer_revisions'}
    if required-tables:
        return ['Required canonical tables are missing: '+', '.join(sorted(required-tables))]
    if not {'replacement_group_id','fulfillment_owner_line_id'} <= {c['name'] for c in inspector.get_columns('delivery_request_offer_lines')}:
        problems.append('The original 0104_flow schema is missing. Restore its authentic migration history first.')
    for table,columns in NEW_COLUMNS.items():
        if applied:
            if table not in tables:
                problems.append('Missing '+table);continue
            actual={c['name']:c for c in inspector.get_columns(table)}
            for name,kind in columns.items():
                if name not in actual or (kind=='bigint' and not isinstance(actual[name]['type'],sa.BigInteger)):
                    problems.append(f'Missing/wrong type: {table}.{name}')
            known={c['name'] for c in inspector.get_check_constraints(table)}|{u['name'] for u in inspector.get_unique_constraints(table)}
            if set(TABLE_CHECKS[table])-known:problems.append('Required constraints missing on '+table)
        elif table in tables:
            problems.append(table+' already exists under the parent revision. Stop and audit; do not stamp.')
    po_columns={c['name']:c for c in inspector.get_columns('purchase_order_email_attempts')}
    if applied:
        if 'erp_email_message_id' not in po_columns or not isinstance(po_columns['erp_email_message_id']['type'],sa.BigInteger):
            problems.append('Purchase Order email outbox link missing or not BIGINT.')
        for table,target_cols,source_cols,target in FK_EXPECTATIONS:
            if table not in tables:continue
            if not any(f['constrained_columns']==source_cols and f['referred_columns']==target_cols and f['referred_table']==target for f in inspector.get_foreign_keys(table)):
                problems.append('Canonical FK missing on '+table+'.'+','.join(source_cols))
        if not any(f['constrained_columns']==['erp_email_message_id'] and f['referred_table']=='erp_email_messages' for f in inspector.get_foreign_keys('purchase_order_email_attempts')):
            problems.append('PO attempt canonical email FK is missing.')
        for table,name,needle in [('delivery_request_offer_lines','ck_dr_offer_lines_disposition','SUGGESTED'),
            ('delivery_request_offer_lines','ck_dr_offer_lines_disposition_values','SUGGESTED'),
            ('purchase_order_email_attempts','ck_purchase_order_email_attempts_delivery_mode','ERP_SERVICE')]:
            check=next((c for c in inspector.get_check_constraints(table) if c['name']==name),None)
            if check is None or needle not in check['sqltext']:problems.append('Required check missing/old: '+name)
        indexes={i['name'] for i in inspector.get_indexes('erp_email_messages') } if 'erp_email_messages' in tables else set()
        if 'uq_erp_email_active_po' not in indexes:problems.append('Duplicate-send prevention index missing.')
    elif 'erp_email_message_id' in po_columns:
        problems.append('Outbox link already exists under parent revision. Do not stamp.')
    return problems


def upgrade():
    connection=op.get_bind()
    if not op.get_context().as_sql:
        connection.execute(sa.text("SET LOCAL lock_timeout = '15s'"))
        connection.execute(sa.text("SET LOCAL statement_timeout = '120s'"))
        connection.execute(sa.text('SELECT pg_advisory_xact_lock(7041028,105)'))
        problems=precheck(connection)
        if problems:raise RuntimeError('0105 precheck failed: '+' '.join(problems))
    for ddl in NEW_DDL:
        op.execute(sa.text(ddl))
    op.add_column('purchase_order_email_attempts',sa.Column('erp_email_message_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_po_email_attempt_erp_message','purchase_order_email_attempts','erp_email_messages',['erp_email_message_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_purchase_order_email_attempts_erp_email_message_id','purchase_order_email_attempts',['erp_email_message_id'],unique=True)
    op.drop_constraint('ck_purchase_order_email_attempts_delivery_mode','purchase_order_email_attempts',type_='check')
    op.create_check_constraint('ck_purchase_order_email_attempts_delivery_mode','purchase_order_email_attempts',"delivery_mode IN ('SIMULATED','SMTP','USER_OAUTH','ERP_SERVICE')")
    op.drop_constraint('ck_dr_offer_lines_disposition','delivery_request_offer_lines',type_='check')
    op.create_check_constraint('ck_dr_offer_lines_disposition','delivery_request_offer_lines',"disposition IN ('STOCK_PROPOSED','UNABLE_TO_SUPPLY','SUGGESTED')")
    op.drop_constraint('ck_dr_offer_lines_disposition_values','delivery_request_offer_lines',type_='check')
    op.create_check_constraint('ck_dr_offer_lines_disposition_values','delivery_request_offer_lines',OFFER_VALUES_CHECK)
    if not op.get_context().as_sql:
        problems=precheck(connection,applied=True)
        if problems:raise RuntimeError('0105 postcheck failed: '+' '.join(problems))


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled: restore a verified full backup with its matching application version. No email or proposal history was deleted.')
