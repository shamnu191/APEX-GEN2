"""Add the first Delivery Request approval gate without rewriting active history.

Historical DRQs are explicitly exempt. New inserts require approval by default.
Approval decisions/events use canonical BIGINT relations and centralized audit.
"""
from alembic import op
import re
import sqlalchemy as sa

revision = '20261104_0132_drq_approval'
down_revision = '20261103_0131_designer'
branch_labels = None
depends_on = None

ADDITIONS = {'delivery_requests': {'approval_required': ('BOOLEAN', False, 'true')}}
APPROVED_CHANGED_COLUMNS = {}
NEW_TABLE_CONTRACT = {'delivery_request_approvals': {'columns': {'id': ('BIGINT', False),
                                            'delivery_request_id': ('BIGINT', False),
                                            'status': ('VARCHAR(16)', False),
                                            'version': ('BIGINT', False),
                                            'request_fingerprint': ('VARCHAR(64)', False),
                                            'submitted_by_user_id': ('BIGINT', False),
                                            'submitted_at': ('TIMESTAMP WITH TIME ZONE', False),
                                            'reviewed_by_user_id': ('BIGINT', True),
                                            'reviewed_at': ('TIMESTAMP WITH TIME ZONE', True),
                                            'remarks': ('TEXT', True),
                                            'created_at': ('TIMESTAMP WITH TIME ZONE', False),
                                            'updated_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                'foreign_keys': [(('delivery_request_id',),
                                                  'delivery_requests',
                                                  ('id',),
                                                  'RESTRICT'),
                                                 (('reviewed_by_user_id',), 'users', ('id',), 'RESTRICT'),
                                                 (('submitted_by_user_id',), 'users', ('id',), 'RESTRICT')],
                                'unique': {'uq_delivery_request_approvals_request': ('delivery_request_id',)},
                                'checks': {'ck_drq_approval_version': 'version >= 1',
                                           'ck_drq_approval_decision': "(status = 'PENDING' AND "
                                                                       'reviewed_by_user_id IS NULL AND '
                                                                       'reviewed_at IS NULL) OR (status <> '
                                                                       "'PENDING' AND reviewed_by_user_id IS "
                                                                       'NOT NULL AND reviewed_at IS NOT NULL)',
                                           'ck_drq_approval_fingerprint': 'length(request_fingerprint) = 64',
                                           'ck_drq_approval_status': 'status IN '
                                                                     "('PENDING','APPROVED','REJECTED','RETURNED')",
                                           'ck_drq_approval_reason': "status NOT IN ('REJECTED','RETURNED') OR "
                                                                     '(remarks IS NOT NULL AND '
                                                                     'length(btrim(remarks)) > 0)'},
                                'indexes': {'ix_drq_approval_status_submitted': (('status',
                                                                                  'submitted_at',
                                                                                  'id'),
                                                                                 False,
                                                                                 None),
                                            'ix_drq_approval_submitter': (('submitted_by_user_id', 'id'),
                                                                          False,
                                                                          None),
                                            'ix_drq_approval_reviewer': (('reviewed_by_user_id', 'id'),
                                                                         False,
                                                                         None)}},
 'delivery_request_approval_events': {'columns': {'id': ('BIGINT', False),
                                                  'approval_id': ('BIGINT', False),
                                                  'version': ('BIGINT', False),
                                                  'action': ('VARCHAR(16)', False),
                                                  'from_status': ('VARCHAR(16)', True),
                                                  'to_status': ('VARCHAR(16)', False),
                                                  'actor_id': ('BIGINT', False),
                                                  'audit_event_id': ('BIGINT', False),
                                                  'remarks': ('TEXT', True),
                                                  'summary': ('TEXT', False),
                                                  'created_at': ('TIMESTAMP WITH TIME ZONE', False)},
                                      'foreign_keys': [(('actor_id',), 'users', ('id',), 'RESTRICT'),
                                                       (('approval_id',),
                                                        'delivery_request_approvals',
                                                        ('id',),
                                                        'RESTRICT'),
                                                       (('audit_event_id',),
                                                        'audit_events',
                                                        ('id',),
                                                        'RESTRICT')],
                                      'unique': {'uq_drq_approval_event_version': ('approval_id', 'version'),
                                                 'uq_drq_approval_event_audit': ('audit_event_id',)},
                                      'checks': {'ck_drq_approval_event_to': 'to_status IN '
                                                                             "('PENDING','APPROVED','REJECTED','RETURNED')",
                                                 'ck_drq_approval_event_from': 'from_status IS NULL OR '
                                                                               'from_status IN '
                                                                               "('PENDING','APPROVED','REJECTED','RETURNED')",
                                                 'ck_drq_approval_event_version': 'version >= 1',
                                                 'ck_drq_approval_event_action': 'action IN '
                                                                                 "('SUBMITTED','APPROVED','REJECTED','RETURNED','EDITED','RESUBMITTED')"},
                                      'indexes': {'ix_drq_approval_event_actor': (('actor_id',
                                                                                   'created_at',
                                                                                   'id'),
                                                                                  False,
                                                                                  None)}}}
NEW_TABLES = frozenset(NEW_TABLE_CONTRACT)


def _normalized_check(expression):
    value = str(expression).lower().replace('"', '')
    value = re.sub(r'::(?:character varying|text|bigint|integer|boolean)(?:\[\])?', '', value)
    value = re.sub(r'=\s*any\s*\(\s*array\s*\[([^]]+)\]\s*\)', r' in (\1)', value)
    # PostgreSQL renders NOT IN as <> ALL for the same fixed set.
    value = re.sub(r'<>\s*all\s*\(\s*array\s*\[([^]]+)\]\s*\)', r' not in (\1)', value)
    return re.sub(r'[\s()]', '', value)


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['132 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'users', 'delivery_requests', 'delivery_request_lines', 'audit_events'}
    if not required.issubset(tables):
        return ['132 canonical Delivery Requests, Users and Audit tables are required.']
    problems = []
    for table in required:
        fields = {row['name']: row for row in inspector.get_columns(table, schema='public')}
        if not isinstance(fields.get('id', {}).get('type'), sa.BigInteger):
            problems.append('132 canonical BIGINT identity missing: ' + table)
    columns = {row['name']: row for row in inspector.get_columns('delivery_requests', schema='public')}
    flag = columns.get('approval_required')
    if not applied:
        if flag is not None:
            problems.append('Future132 approval requirement exists under an earlier revision.')
    elif (flag is None or not isinstance(flag['type'], sa.Boolean) or flag['nullable']
          or str(flag.get('default', '')).strip('()').lower() not in ('true', 'true::boolean')):
        problems.append('132 new-DRQ approval default is missing or incorrect.')
    for table, spec in NEW_TABLE_CONTRACT.items():
        if not applied:
            if table in tables:
                problems.append('Future132 approval table exists under an earlier revision: ' + table)
            continue
        if table not in tables:
            problems.append('132 normalized approval table missing: ' + table)
            continue
        fields = {row['name']: row for row in inspector.get_columns(table, schema='public')}
        for name, (kind, nullable) in spec['columns'].items():
            field = fields.get(name)
            matches = bool(field is not None and (isinstance(field['type'], sa.DateTime) and field['type'].timezone
                if kind == 'TIMESTAMP WITH TIME ZONE' else field is not None and str(field['type']).upper() == kind))
            if field is None or not matches or bool(field['nullable']) != nullable:
                problems.append('132 field missing/wrong: ' + table + '.' + name)
        if inspector.get_pk_constraint(table, schema='public').get('constrained_columns') != ['id'] or not fields.get('id', {}).get('identity'):
            problems.append('132 BIGINT identity primary key missing: ' + table)
        foreign_keys = inspector.get_foreign_keys(table, schema='public')
        for local, target, remote, ondelete in spec['foreign_keys']:
            if not any(tuple(row['constrained_columns']) == local and row['referred_table'] == target
                       and tuple(row['referred_columns']) == remote and row.get('options', {}).get('ondelete') == ondelete
                       and row.get('referred_schema') in (None, 'public') for row in foreign_keys):
                problems.append('132 canonical relationship missing/wrong: ' + table + '.' + ','.join(local))
        unique = {row['name']: tuple(row['column_names']) for row in inspector.get_unique_constraints(table, schema='public')}
        for name, fields_ in spec['unique'].items():
            if unique.get(name) != fields_:
                problems.append('132 unique constraint missing/wrong: ' + table + '.' + name)
        checks = {row['name']: row['sqltext'] for row in inspector.get_check_constraints(table, schema='public')}
        for name, expression in spec['checks'].items():
            if _normalized_check(checks.get(name, '')) != _normalized_check(expression):
                problems.append('132 check missing/wrong: ' + table + '.' + name)
        indexes = {row['name']: row for row in inspector.get_indexes(table, schema='public')}
        for name, (fields_, unique_index, _predicate) in spec['indexes'].items():
            actual = indexes.get(name)
            if actual is None or tuple(actual['column_names']) != fields_ or bool(actual['unique']) != unique_index:
                problems.append('132 index missing/wrong: ' + table + '.' + name)
        if verify_empty and connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM public.' + table + ')')).scalar_one():
            problems.append('132 migration must not manufacture historical approvals: ' + table)
    if applied and NEW_TABLES.issubset(tables):
        invalid = connection.execute(sa.text("""
            SELECT EXISTS(SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
              JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND r.relname IN :names
              AND (NOT c.convalidated OR NOT COALESCE((to_jsonb(c)->>'conenforced')::boolean, TRUE)))
        """).bindparams(sa.bindparam('names', expanding=True)), {'names': tuple(NEW_TABLES)}).scalar_one()
        if invalid:
            problems.append('132 approval constraints must be validated and enforced.')
    if applied and verify_empty and flag is not None and connection.execute(sa.text(
            'SELECT EXISTS(SELECT 1 FROM public.delivery_requests WHERE approval_required)')).scalar_one():
        problems.append('132 historical DRQs must retain their existing active workflow.')
    return problems


def _column_type(kind):
    if kind == 'BIGINT':
        return sa.BigInteger()
    if kind == 'TEXT':
        return sa.Text()
    if kind == 'TIMESTAMP WITH TIME ZONE':
        return sa.DateTime(timezone=True)
    match = re.fullmatch(r'VARCHAR\((\d+)\)', kind)
    if match:
        return sa.String(int(match.group(1)))
    raise RuntimeError('Unreviewed132 column type.')


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    connection.execute(sa.text('LOCK TABLE public.delivery_requests IN ACCESS EXCLUSIVE MODE'))
    problems = precheck(connection)
    if problems:
        raise RuntimeError('132 migration blocked: ' + ' '.join(problems))
    # Additive migration boundary: existing rows receive False, future inserts
    # receive True. No existing status, request line, actor or business value changes.
    op.add_column('delivery_requests', sa.Column('approval_required', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column('delivery_requests', 'approval_required', server_default=sa.true())
    for table, spec in NEW_TABLE_CONTRACT.items():
        columns = []
        for name, (kind, nullable) in spec['columns'].items():
            extra = [sa.Identity()] if name == 'id' else []
            columns.append(sa.Column(name, _column_type(kind), *extra, nullable=nullable, primary_key=name == 'id'))
        columns.extend(sa.ForeignKeyConstraint(local, [target + '.' + name for name in remote], ondelete=ondelete)
                       for local, target, remote, ondelete in spec['foreign_keys'])
        columns.extend(sa.UniqueConstraint(*fields, name=name) for name, fields in spec['unique'].items())
        columns.extend(sa.CheckConstraint(expression, name=name) for name, expression in spec['checks'].items())
        op.create_table(table, *columns)
        for name, (fields, unique, _predicate) in spec['indexes'].items():
            op.create_index(name, table, list(fields), unique=unique)
    problems = precheck(connection, applied=True, verify_empty=True)
    if problems:
        raise RuntimeError('132 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Delivery Request approvals and history are preserved. Destructive downgrade is not supported.')
